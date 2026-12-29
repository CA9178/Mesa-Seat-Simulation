"""Runner 小规模真实 P0 集成测试，所有数值仅供测试。"""

from dataclasses import replace
from itertools import count

import pytest

from seat_sim.analysis.descriptive import MetricKey, summarize_runs
from seat_sim.analysis.metrics import RunStatus
from seat_sim.analysis.statistics import PlanValidationError, resolve_experiment
from seat_sim.config import AbsenceSpec, DemandSpec, ExperimentConfig, Period, ScenarioConfig
from seat_sim.experiments import runner
from seat_sim.simulation.model import Arrival, StudyRoomModel


USAGE = MetricKey("utilization_rate", "main", "ratio", "V1.2")


def fixture_config(*, entries=None, seeds=(1, 2, 3), absence=None, limit=2):
    demand = DemandSpec(arrivals=entries) if entries is not None else DemandSpec(
        periods=(Period(0, 1, [(1, 1)]), Period(1, 4, [(0, 1)])),
        study_duration=[(1, 1), (2, 1), (3, 1)], patience_minutes=[(2, 1)],
    )
    scenario = ScenarioConfig("room", "P0", 1, 1, 4, limit, demand, absence, "课程模拟", "测试", "v1")
    return ExperimentConfig("demo", "baseline", "test", (scenario,), seeds, (USAGE,))


def single(config, **kwargs):
    slot = runner.build_plan(config).slots[0]
    return runner.run_one(config.scenarios[0], slot, **kwargs)


def test_single_cutoff_and_dispatch_timer():
    config = fixture_config(entries=[Arrival("A", 0, 5, 2)])
    out = single(config, run_id="first", clock_ns=count(0, 10).__next__)
    assert out.data.run_id == out.record.metrics.run_id == out.record.identity.run_id == "first"
    assert out.record.metrics.status is RunStatus.SUCCESS and not out.diagnostics
    assert out.data.main_snapshot.minute == 4 and out.data.initial_snapshot.minute == 0
    assert [m.phase for m in out.data.intervals] == ["main"] * 4 + ["clearance"]
    assert out.record.metrics.clearance.evacuation_minutes == 1
    assert out.record.metrics.timing.total_seconds == pytest.approx(60e-9)
    assert out.data.random_seeds == out.random_seeds and len(out.random_seeds) == 4


def test_single_incomplete_and_timer_failure():
    out = single(fixture_config(entries=[Arrival("A", 0, 5, 2)], limit=0),
                 clock_ns=lambda: 1 / 0)
    assert out.data.minute == 4 and not out.data.exits
    assert out.record.metrics.status is RunStatus.INCOMPLETE
    assert out.record.metrics.timing.total_seconds is None
    assert "ZeroDivisionError" in out.record.metrics.timing.error
    assert out.record.metrics.clearance.evacuation_minutes is None


def test_model_failure_keeps_only_committed_prefix(monkeypatch):
    original = StudyRoomModel.check_consistency

    def check(model):
        original(model)
        if model.minute == 1:
            raise RuntimeError("minute fault")

    monkeypatch.setattr(StudyRoomModel, "check_consistency", check)
    out = single(fixture_config(entries=[Arrival("A", 0, 1, 2)]))
    assert out.record.metrics.status is RunStatus.FAILED and out.data.failure.stage == 8
    assert len(out.data.intervals) == 1 and not out.data.exits
    assert all(e.minute == 0 for e in out.data.events)
    assert out.record.diagnostic.stage == "advance"

    monkeypatch.setattr(runner, "compute_metrics", lambda *a, **kw: 1 / 0)
    broken = single(fixture_config())
    assert broken.record.metrics is None and broken.data.failure.stage == 8
    assert [d.stage for d in broken.diagnostics] == ["advance", "metrics"]


def test_wrong_config_rejected_before_model():
    config = fixture_config()
    slot = runner.build_plan(config).slots[0]
    with pytest.raises(ValueError):
        runner.run_one(replace(config.scenarios[0], rows=2), slot)


def test_empty_demand_is_not_execution_failure():
    out = single(fixture_config(entries=[]))
    assert out.arrivals == () and out.demand_digest and out.record.metrics.status is RunStatus.SUCCESS
    assert out.record.metrics.main_observed_arrivals == 0


def test_batch_plan_and_partial_execution():
    config = fixture_config()
    plan = runner.build_plan(config)
    assert len(plan.slots) == 3 and all(s.selected_run_id is None for s in plan.slots)
    batch = runner.run_batch(config, slot_ids=[plan.slots[1].slot_id])
    rows = resolve_experiment(batch.plan, batch.records).slots
    assert len(batch.outcomes) == 1 and rows[1].selected == batch.records[0]
    assert rows[0].selected is rows[2].selected is None
    assert rows[1].slot.selected_run_id == batch.records[0].identity.run_id
    with pytest.raises(ValueError):
        runner.run_batch(config, slot_ids=["unknown"])
    with pytest.raises(ValueError):
        runner.run_batch(config, slot_ids=[plan.slots[0].slot_id] * 2)


def test_batch_execution_failure_retry_and_selection(monkeypatch):
    config = fixture_config()
    original = runner.generate_demand
    seen = []

    def first_fails(spec, rng):
        seen.append(rng)
        if len(seen) == 1:
            raise RuntimeError("generation failed")
        return original(spec, rng)

    monkeypatch.setattr(runner, "generate_demand", first_fails)
    batch = runner.run_batch(config)
    assert len(set(seen)) == 3
    first, second, third = batch.outcomes
    assert first.record.metrics is first.arrivals is None
    assert first.record.diagnostic.stage == "demand"
    assert second.record.metrics.status is third.record.metrics.status is RunStatus.SUCCESS
    slot = batch.plan.slots[0]
    retried = runner.rerun(batch, slot.slot_id)
    assert retried.plan == batch.plan and retried.outcomes[:-1] == batch.outcomes
    extra = retried.outcomes[-1]
    assert extra.record.metrics.status is RunStatus.SUCCESS
    assert len({r.identity.run_id for r in retried.records}) == 4
    switched = runner.select_run(retried, slot.slot_id, extra.record.identity.run_id)
    assert switched.plan.slots[0].selected_run_id == extra.record.identity.run_id
    assert switched.outcomes == retried.outcomes and retried.plan == batch.plan
    assert switched.records[0].diagnostic.message == "generation failed"
    with pytest.raises(PlanValidationError):
        runner.select_run(batch, slot.slot_id, second.record.identity.run_id)


def test_rerun_replays_frozen_input_without_regenerating(monkeypatch):
    batch = runner.run_batch(fixture_config(seeds=(7,)))
    monkeypatch.setattr(runner, "generate_demand", lambda *args: 1 / 0)
    first, extra = runner.rerun(batch, batch.plan.slots[0].slot_id).outcomes
    assert first.arrivals == extra.arrivals and first.demand_digest == extra.demand_digest
    assert first.data == replace(extra.data, run_id=first.data.run_id)
    assert first.record.identity.run_id != extra.record.identity.run_id


def test_batch_order_and_behavior_do_not_change_demand():
    config = fixture_config()
    forward = runner.run_batch(config)
    reverse = runner.run_batch(replace(config, seeds=config.seeds[::-1]))
    active = replace(config.scenarios[0], absence=AbsenceSpec(1, [(1, 1)]))
    changed = runner.run_batch(replace(config, scenarios=(active,)))
    for a, b, c in zip(forward.outcomes, reversed(reverse.outcomes), changed.outcomes, strict=True):
        assert a.record.identity.pair_key == b.record.identity.pair_key
        assert a.arrivals == b.arrivals == c.arrivals
        assert a.random_seeds == b.random_seeds == c.random_seeds
        assert a.data == replace(b.data, run_id=a.data.run_id)
        assert a.record.metrics == replace(b.record.metrics, run_id=a.data.run_id,
                                           timing=a.record.metrics.timing)


def test_real_summary_partial_and_multiple_metrics():
    config = fixture_config()
    plan = runner.build_plan(config)
    batch = runner.run_batch(config, slot_ids=[s.slot_id for s in plan.slots[:2]])
    count_key = MetricKey("completed_students", "run", "students", "V1.2")
    reports = runner.summarize_batch(batch, [USAGE, count_key, USAGE])
    assert len(reports) == 2 and reports[count_key][0].mean == 1
    (summary,) = reports[USAGE]
    assert summary.counts.planned_count == 3 and summary.counts.unrun_count == 1
    assert summary.n == 2
    assert reports[USAGE] == summarize_runs(batch.records, USAGE, plan=batch.plan)
    with pytest.raises(TypeError):
        reports[USAGE] = ()


def test_summary_real_hand_calculation():
    batch = runner.run_batch(fixture_config())
    (summary,) = runner.summarize_batch(batch)[USAGE]
    durations = [o.arrivals[0].study_duration for o in batch.outcomes]
    assert summary.n == 3
    assert summary.mean == pytest.approx(sum(durations) / 12)
    assert sorted(p.value for p in summary.samples) == sorted(d / 4 for d in durations)
    assert summary.counts.valid_count == summary.counts.selected_count == 3
    assert not summary.exclusions


def test_mixed_batch_isolates_failures_and_conserves_counts(monkeypatch):
    config = fixture_config(entries=[Arrival("A", 0, 1, 3)], seeds=(8,))
    base = config.scenarios[0]
    config = replace(config, scenarios=(
        replace(base, scenario_id="fault"), replace(base, scenario_id="setup"),
        replace(base, scenario_id="cap", demand=DemandSpec(arrivals=[Arrival("A", 0, 9, 3)])),
        base,
    ))
    original = StudyRoomModel.check_consistency
    failed = False

    def fail_once(model):
        nonlocal failed
        original(model)
        if not failed and model.minute == 1:
            failed = True
            raise RuntimeError("minute 1")

    generate = runner.generate_demand
    calls = count()

    def fail_second(spec, rng):
        if next(calls) == 1:
            raise ValueError("bad demand")
        return generate(spec, rng)

    monkeypatch.setattr(StudyRoomModel, "check_consistency", fail_once)
    monkeypatch.setattr(runner, "generate_demand", fail_second)
    batch = runner.run_batch(config)
    assert [r.metrics.status if r.metrics else None for r in batch.records] == [
        RunStatus.FAILED, None, RunStatus.INCOMPLETE, RunStatus.SUCCESS,
    ]
    assert batch.outcomes[0].data.exits == ()
    assert batch.records[1].diagnostic.message == "bad demand"
    retried = runner.rerun(batch, batch.plan.slots[0].slot_id)
    assert retried.records[-1].metrics.status is RunStatus.SUCCESS
    groups = {s.group.scenario_id: s for s in runner.summarize_batch(retried)[USAGE]}
    assert groups["room"].mean == 0.25 and groups["fault"].n == 0
    assert groups["setup"].counts.execution_failed_count == groups["cap"].counts.incomplete_count == 1
    assert groups["fault"].counts.failed_count == groups["fault"].counts.unselected_attempt_count == 1
    assert sum(g.counts.attempt_count for g in groups.values()) == 5
    assert sum(g.counts.selected_count for g in groups.values()) == 4
    adopted = runner.select_run(retried, batch.plan.slots[0].slot_id, retried.records[-1].identity.run_id)
    after = {s.group.scenario_id: s for s in runner.summarize_batch(adopted)[USAGE]}
    assert after["fault"].n == 1 and after["fault"].mean == 0.25
    assert after["fault"].exclusions[0].status is RunStatus.FAILED
    assert after["fault"].exclusions[0].run_id == batch.records[0].identity.run_id


def test_first_run_ids_assigned_before_dispatch(monkeypatch):
    ids = iter(["first", "second", "third"])
    allocated = []
    original = runner.run_one

    def allocate():
        allocated.append(next(ids))
        return allocated[-1]

    def checked(*args, **kwargs):
        assert allocated == ["first", "second", "third"]
        return original(*args, **kwargs)

    monkeypatch.setattr(runner, "uuid4", allocate)
    monkeypatch.setattr(runner, "run_one", checked)
    batch = runner.run_batch(fixture_config())
    assert [slot.selected_run_id for slot in batch.plan.slots] == allocated


def test_summary_error_keeps_original_records_and_context(monkeypatch):
    batch = runner.run_batch(fixture_config())
    before = batch.records

    def broken(*args, **kwargs):
        raise ValueError("contract")

    monkeypatch.setattr(runner, "summarize_runs", broken)
    with pytest.raises(ValueError, match="contract") as error:
        runner.summarize_batch(batch)
    assert "experiment=demo" in error.value.__notes__[0]
    assert batch.records == before


def test_json_to_batch_and_summary(tmp_path):
    import json
    from dataclasses import asdict
    from seat_sim.config import load_config

    config = fixture_config()
    path = tmp_path / "batch.json"
    path.write_text(json.dumps(asdict(config)), encoding="utf8")
    batch = runner.run_batch(load_config(path))
    assert batch.config == config
    (summary,) = runner.summarize_batch(batch)[USAGE]
    assert summary.n == len(config.seeds)
    assert all(r.identity.config_id == config.scenarios[0].config_id for r in batch.records)


def test_rerun_cannot_change_frozen_config():
    batch = runner.run_batch(fixture_config(seeds=(1,)))
    altered = replace(batch.config, scenarios=(replace(batch.config.scenarios[0], columns=2),))
    with pytest.raises(ValueError, match="槽位"):
        runner.rerun(replace(batch, config=altered), batch.plan.slots[0].slot_id)
