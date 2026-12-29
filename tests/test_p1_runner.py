"""真实 P0 回归、行为随机对齐和多策略运行测试。"""

from dataclasses import asdict, replace
from random import Random

import pytest

from seat_sim.analysis.descriptive import MetricKey
from seat_sim.analysis.metrics import RunStatus
from seat_sim.analysis.statistics import PlanValidationError, resolve_experiment
from seat_sim.config import AbsenceSpec, DemandSpec, ExperimentConfig, Period, ScenarioConfig, fingerprint
from seat_sim.experiments import runner
from seat_sim.experiments.scenarios import make_departure_policy
from seat_sim.simulation.model import Arrival, StudyRoomModel
from seat_sim.strategies.policy import ALIGNED, LEGACY


USAGE = MetricKey("utilization_rate", "main", "ratio", "V1.2")


def legacy():
    return ScenarioConfig(
        "legacy", "P0", 1, 2, 8, 12,
        DemandSpec(periods=[Period(0, 2, [(2, 1), (3, 1)]), Period(2, 8, [(0, 1)])],
                   study_duration=[(3, 1), (4, 1)], patience_minutes=[(4, 1)]),
        AbsenceSpec(.45, [(1, 1), (2, 1)]), "fixture", "test", "v1",
    )


def experiment(*scenes, seeds=(13,)):
    return ExperimentConfig("reg", "check", "test", scenes, seeds, (USAGE,))


def paired(seeds=(13,)):
    a = legacy()
    return experiment(a, replace(a, strategy_id="P1", holding_limit_minutes=1), seeds=seeds)


def test_legacy_p0_exact_run_data_before_policy_extension():
    # 扩展前实测的完整分钟、事件、退出、快照及四流种子摘要。
    sc = legacy()
    slot = runner.build_plan(experiment(sc)).slots[0]
    out = runner.run_one(sc, slot, run_id="gold")
    assert sc.config_id == "606ebcdec8c41b99ddc3cdf824e8badc64cce3f54a1852b583e3af5708ca6e1c"
    assert sc.demand_id(13) == "f0fb81a29d5e03f73d896d667b931d1cecc08ac54d70b6597d07b2824f18f1a8"
    assert out.demand_digest == "2ab37c31de31cc1629083e388019b65ce9dfba9641e3f8dfb4c56dc180f61d9f"
    assert fingerprint(asdict(out.data)) == "e8a0dc445ffe34d80bc2b5e849225d1065ab4eb0efce0b4471ad5b365df30755"
    assert out.record.identity.behavior_version == LEGACY


@pytest.mark.parametrize("change", [
    {"T": 9, "demand": DemandSpec(arrivals=[])}, {"L": 10}, {"columns": 3},
    {"absence": None}, {"generator_version": "changed"},
])
def test_unapproved_differences_rejected(change):
    base, limited = paired().scenarios
    with pytest.raises(ValueError, match="共同条件"):
        experiment(base, replace(limited, **change))


def test_strategy_and_behavior_version_validation():
    base, limited = paired().scenarios
    assert legacy().config_id != base.config_id != limited.config_id
    assert base.demand_id(13) == limited.demand_id(13)
    assert replace(limited, holding_limit_minutes=0).demand_id(13) == limited.demand_id(13)
    assert replace(limited, holding_limit_minutes=0).config_id != limited.config_id
    with pytest.raises(ValueError):
        experiment(replace(base, behavior_version=LEGACY), limited)
    with pytest.raises(ValueError):
        experiment(limited, limited)
    for change in ({"behavior_version": "bad"}, {"strategy_version": "bad"}, {"strategy_id": "P3"}):
        with pytest.raises(ValueError):
            replace(limited, **change)


def test_shared_frozen_demand_and_order_independence(monkeypatch):
    config = paired((13, 21))
    calls = []
    original = runner.generate_demand

    def counted(spec, rng):
        calls.append(spec)
        return original(spec, rng)

    monkeypatch.setattr(runner, "generate_demand", counted)
    batch = runner.run_batch(config)
    assert len(calls) == 2
    assert batch.plan.configuration_approvals[0].allowed_strategy_fields == (
        "strategy_id", "holding_limit_minutes",
    )
    assert len(resolve_experiment(batch.plan, batch.records).slots) == 4
    for a, b in zip(batch.outcomes[:2], batch.outcomes[2:], strict=True):
        assert a.arrivals is b.arrivals and a.demand_digest == b.demand_digest
        assert a.random_seeds == b.random_seeds
        x, y = a.record.identity, b.record.identity
        assert x.pair_key == y.pair_key and x.config_id != y.config_id
        assert x.strategy_id == "P0" and y.strategy_id == "P1"
        assert x.strategy_version == y.strategy_version == "v1"
        assert x.behavior_version == y.behavior_version == ALIGNED
    reverse = runner.run_batch(replace(config, scenarios=config.scenarios[::-1], seeds=(21, 13)))
    for a, b in zip(batch.outcomes, reversed(reverse.outcomes), strict=True):
        assert a.record.slot_id == b.record.slot_id and a.data is not None
        assert a.data == replace(b.data, run_id=a.data.run_id)
    summaries = runner.summarize_batch(batch)[USAGE]
    assert [(s.group.strategy_id, s.n) for s in summaries] == [("P0", 2), ("P1", 2)]


def test_aligned_decisions_ignore_calendar_order_and_stream_cursor():
    a, b = paired().scenarios
    policy_a, policy_b = [
        make_departure_policy(s.absence, behavior_version=s.effective_behavior_version,
                              scenario_id=s.scenario_id, demand_id=s.demand_id(13), seed=13)
        for s in (a, b)
    ]
    snapshot = runner.run_batch(paired()).outcomes[0].data.intervals[0].snapshot.students[0]
    rng = Random(9)
    outcomes = set()
    for progress in range(1, 31):
        student = replace(snapshot, study_duration=40, remaining_study_time=40 - progress)
        first = policy_a(progress, student, rng)
        rng.getrandbits(128)
        policy_b(progress, replace(student, student_id="other"), rng)
        state = rng.getstate()
        second = policy_b(progress + 7, student, rng)
        assert rng.getstate() == state
        assert second == (None if first is None else first + 7)
        outcomes.add(None if first is None else first - progress)
    assert None in outcomes and len(outcomes) >= 2


def test_same_progress_after_real_fifo_delay():
    a = replace(legacy(), columns=1, T=9, demand=DemandSpec(arrivals=(
        Arrival("a", 0, 3, 9), Arrival("b", 1, 3, 9))),
        absence=AbsenceSpec(1, [(1, 1), (2, 1)]))
    batch = runner.run_batch(experiment(a, replace(a, strategy_id="P1", holding_limit_minutes=0)))
    traces = []
    for out in batch.outcomes:
        trace = {}
        for event in out.data.events:
            if event.kind == "held":
                students = out.data.intervals[event.minute].snapshot.students
                student = next(s for s in students if s.student_id == event.student_id)
                progress = student.study_duration - student.remaining_study_time
                trace[student.student_id, progress] = (event.minute, student.return_time - event.minute)
        traces.append(trace)
    left, right = traces
    overlap = left.keys() & right.keys()
    assert any(left[k][0] != right[k][0] for k in overlap)
    assert all(left[k][1] == right[k][1] for k in overlap)


def test_p1_failure_isolated_and_replay_selects_correct_strategy(monkeypatch):
    config = paired()
    original = StudyRoomModel.check_consistency

    def fail_p1(model):
        original(model)
        if model.policy.strategy_id == "P1" and model.minute == 1:
            raise RuntimeError("limited fault")

    with monkeypatch.context() as m:
        m.setattr(StudyRoomModel, "check_consistency", fail_p1)
        failed = runner.run_batch(replace(config, scenarios=config.scenarios[::-1]))
    assert [r.metrics.status for r in failed.records] == [RunStatus.FAILED, RunStatus.SUCCESS]
    slot = failed.plan.slots[0]
    history = runner.rerun(failed, slot.slot_id)
    extra = history.outcomes[-1]
    assert extra.record.identity.strategy_id == "P1" and extra.record.metrics.status is RunStatus.SUCCESS
    assert extra.arrivals is failed.outcomes[0].arrivals
    assert history.plan == failed.plan and history.records[0].diagnostic.message == "limited fault"
    assert runner.summarize_batch(history)[USAGE][1].n == 0
    with pytest.raises(PlanValidationError):
        runner.select_run(history, slot.slot_id, history.records[1].identity.run_id)
    adopted = runner.select_run(history, slot.slot_id, extra.record.identity.run_id)
    assert [s.n for s in runner.summarize_batch(adopted)[USAGE]] == [1, 1]


def test_paired_explicit_demand_loss_metrics_and_clearance():
    a = replace(legacy(), columns=1, T=2, L=3,
                demand=DemandSpec(arrivals=[Arrival(0, 0, 2, 3)]),
                absence=AbsenceSpec(1, [(2, 1)]))
    batch = runner.run_batch(experiment(a, replace(a, strategy_id="P1", holding_limit_minutes=0)))
    first, second = batch.outcomes
    assert first.arrivals is second.arrivals
    assert first.record.metrics.clearance.evacuation_minutes == second.record.metrics.clearance.evacuation_minutes == 2
    keys = [USAGE, MetricKey("occupancy_rate", "main", "ratio", "V1.2"),
            MetricKey("hold_expired_students", "run", "students", "V1.2"),
            MetricKey("remaining_away_without_seat", "main", "students", "V1.2")]
    stats = runner.summarize_batch(batch, keys)
    assert [[s.mean for s in stats[k]] for k in keys] == [[0.5, 0.5], [1, 0.5], [0, 1], [0, 1]]


def test_selection_stream_noise_cannot_change_aligned_behavior(monkeypatch):
    config = paired()
    original = StudyRoomModel.initialize
    baseline = runner.run_batch(config)

    def disturbed(model):
        for _ in range(10):
            model._selection_rng.random()
            model._behavior_rng.random()
        original(model)

    monkeypatch.setattr(StudyRoomModel, "initialize", disturbed)
    altered = runner.run_batch(config)
    for before, after in zip(baseline.outcomes, altered.outcomes, strict=True):
        assert before.arrivals == after.arrivals
        def behaviors(out):
            return [(e.minute, e.student_id, e.kind) for e in out.data.events
                    if e.kind in {"held", "returned", "hold_expired", "returned_without_seat"}]
        assert behaviors(before) and behaviors(before) == behaviors(after)
