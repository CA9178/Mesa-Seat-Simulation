"""Statistics A01～A11：真实 Metrics 数据类型的字段契约。"""

import sys
from copy import deepcopy
from dataclasses import FrozenInstanceError, replace
from unittest.mock import patch

import pytest

from seat_sim.analysis.collector import SimulationDataCollector
from seat_sim.analysis.descriptive import (
    DemandReuseError, ExclusionReason, MetricContractError, MetricKey, SamplePoint,
    SummaryCounts, _extract_metric, prepare_samples,
    summarize_runs,
)
from seat_sim.analysis.metrics import (
    ClearanceMetrics, MetricsResult, MetricValue, PhaseMetrics, RunStatus,
    TimingMetrics, WaitGroup, compute_metrics,
)
from seat_sim.analysis.statistics import (
    ExecutionDiagnostic, ExpectedSlot, ExperimentPlan, ExperimentRecord, PairKey,
    PlanValidationError, RunIdentity, resolve_experiment,
)
from seat_sim.simulation.model import Arrival, Failure, StudyRoomModel
from seat_sim.simulation.seat import SeatState
from seat_sim.config import DemandSpec, ExperimentConfig, ScenarioConfig
from seat_sim.experiments.persistence import ExperimentStore
from seat_sim.experiments.runner import summarize_batch


def key(name="utilization_rate", scope="main", unit="ratio", **kwargs):
    return MetricKey(name, scope, unit, "V1.2", **kwargs)


def waiting(kind, outcome, minutes, window="main", origin="all"):
    name = f"{kind}_{outcome}_mean_wait"
    if origin != "all":
        name += "_" + origin
    duration = MetricValue(name, minutes, minutes, 1, 1, "minutes")
    extra = None
    if window == "clearance":
        extra = MetricValue(name + "_clearance_part", 2, 2, 1, 1, "minutes")
    return WaitGroup(name, outcome, kind, window, 1, 1, duration, extra, origin)


@pytest.fixture
def result():
    def completed(n):
        return MetricValue("completed_students", n, n, None, None, "students")

    main = PhaseMetrics("main", 4, (
        MetricValue("utilization_rate", 0.5, 2, 4, 4, "ratio"),
        MetricValue("occupancy_rate", 0.75, 3, 4, 4, "ratio"),
        MetricValue("student_abandonment_rate", 0, 0, 3, 3, "student_ratio"),
        MetricValue("wait_segment_abandonment_rate", 0, 0, 4, 4, "segment_ratio"),
        completed(1),
    ), (waiting("first", "seated", 0), waiting("first", "abandoned", 1),
        waiting("repeat", "seated", 2), waiting("repeat", "censored", 3)))
    phase = PhaseMetrics("clearance", 3, (completed(2),), (
        waiting("first", "seated", 6, "clearance"),
        waiting("first", "seated", 5, "clearance", "cross_boundary"),
    ))
    return MetricsResult(
        "r", "V1.2", RunStatus.SUCCESS, main,
        ClearanceMetrics(phase, True, 3, 3, 2, 0, 0, 0, None),
        (completed(3),), None, TimingMetrics(0.5, 0.5, 0.0, "model_dispatch", None),
        4, 3, 1,
    )


def test_frozen_sample_and_key():
    identity = RunIdentity("r", "e", "c", "main", "room", "P0", 1, "d", "config")
    point = SamplePoint("slot", identity, key(), 0, 0, 4, 4)
    assert point.identity is identity and point.identity.run_id == "r"
    with pytest.raises(FrozenInstanceError):
        point.value = 1
    with pytest.raises(FrozenInstanceError):
        point.metric.scope = "run"
    for bad in (float("nan"), float("inf"), -float("inf"), True, None):
        with pytest.raises(MetricContractError):
            replace(point, value=bad)
    with pytest.raises(MetricContractError):
        replace(point, numerator=[])


def test_utilization_and_occupancy_preserve_evidence(result):
    assert _extract_metric(result, key()) == MetricValue("utilization_rate", .5, 2, 4, 4, "ratio")
    assert _extract_metric(result, key("occupancy_rate")) == MetricValue(
        "occupancy_rate", .75, 3, 4, 4, "ratio"
    )


def test_three_windows_do_not_mix(result):
    assert [_extract_metric(result, key("completed_students", scope, "students")).value
            for scope in ("main", "clearance", "run")] == [1, 2, 3]


def test_abandonment_units(result):
    student = key("student_abandonment_rate", unit="student_ratio")
    segment = key("wait_segment_abandonment_rate", unit="segment_ratio")
    assert _extract_metric(result, student).denominator == 3
    assert _extract_metric(result, segment).denominator == 4
    for original, other in ((student, segment), (segment, student)):
        with pytest.raises(MetricContractError):
            replace(original, unit=other.unit)


def test_wait_outcomes_and_episodes(result):
    for name, expected in (("first_seated_mean_wait", 0), ("first_abandoned_mean_wait", 1),
                           ("repeat_seated_mean_wait", 2), ("repeat_censored_mean_wait", 3)):
        target = key(name, unit="minutes", wait_group=name, wait_dimension="duration")
        assert _extract_metric(result, target).value == expected


def test_clearance_wait_dimensions(result):
    name = "first_seated_mean_wait_cross_boundary"
    full = key(name, "clearance", "minutes", wait_group=name, wait_dimension="duration")
    extra = replace(full, name=name + "_clearance_part", wait_dimension="additional_duration")
    assert _extract_metric(result, full).value == 5
    assert _extract_metric(result, extra).value == 2
    with pytest.raises(MetricContractError):
        replace(extra, scope="main")


def test_scalar_units_and_missing_reasons(result):
    for name, scope, unit, value in (
        ("evacuation_minutes", "clearance", "minutes", 3),
        ("observed_minutes", "clearance", "minutes", 3),
        ("total_seconds", "run", "seconds", .5),
        ("main_seconds", "run", "seconds", .5),
        ("clearance_seconds", "run", "seconds", 0),
    ):
        assert _extract_metric(result, key(name, scope, unit)) == MetricValue(
            name, value, None, None, None, unit
        )
    partial = replace(result, status=RunStatus.INCOMPLETE,
                      timing=replace(result.timing, total_seconds=None, error="clock"),
                      clearance=replace(result.clearance, completed=False,
                                        evacuation_minutes=None, incomplete_reason="limit"))
    for target, reason in ((key("total_seconds", "run", "seconds"), "clock"),
                           (key("evacuation_minutes", "clearance", "minutes"), "limit")):
        metric = _extract_metric(partial, target)
        assert metric.value is None and metric.availability_reason == reason


def test_absent_source_null_and_zero(result):
    target = key("completed_students", unit="students")
    assert _extract_metric(replace(result, main=None), target) is None
    assert _extract_metric(result, key(scope="clearance")) is None
    missing = MetricValue("average_waiting_time", None, 0, 0, 0, "minutes", "no_samples")
    updated = replace(result, main=replace(result.main, metrics=(missing,)))
    assert _extract_metric(updated, key(missing.name, unit="minutes")) is missing
    assert _extract_metric(result, key("student_abandonment_rate", unit="student_ratio")).value == 0


@pytest.mark.parametrize("changes", [
    {"name": "unknown"}, {"scope": "other"}, {"scope": "run"},
    {"definition_version": "V2"}, {"wait_group": "first_seated_mean_wait"},
    {"wait_dimension": "duration"}, {"wait_group": "first_seated_mean_wait",
                                     "wait_dimension": "other"},
    {"wait_group": "first_seated_mean_wait", "wait_dimension": "duration"},
])
def test_invalid_keys(changes):
    with pytest.raises(MetricContractError):
        replace(key(), **changes)


def test_actual_contract_conflicts(result):
    phase = result.main
    metric = phase.metrics[0]
    with pytest.raises(MetricContractError):
        _extract_metric(replace(result, definition_version="V2"), key())
    for invalid in (replace(phase, phase="clearance"),
                    replace(phase, metrics=(metric, metric)),
                    replace(phase, metrics=(replace(metric, unit="students"),))):
        with pytest.raises(MetricContractError):
            _extract_metric(replace(result, main=invalid), key())


def test_actual_wait_conflicts(result):
    group = result.main.waiting[0]
    target = key(group.name, unit="minutes", wait_group=group.name, wait_dimension="duration")
    for groups in ((group, group), (replace(group, window="clearance"),),
                   (replace(group, outcome="abandoned"),),
                   (replace(group, duration=replace(group.duration, name="other")),)):
        with pytest.raises(MetricContractError):
            _extract_metric(replace(result, main=replace(result.main, waiting=groups)), target)


def test_repeat_extraction_preserves_nested_input(result):
    before = deepcopy(result)
    targets = (key(), key("total_seconds", "run", "seconds"),
               key("first_seated_mean_wait", unit="minutes",
                   wait_group="first_seated_mean_wait", wait_dimension="duration"))
    for target in targets:
        assert _extract_metric(result, target) == _extract_metric(result, target)
    assert result == before


def planned(i, *, comparison="c", demand=None, seed=None):
    pair = PairKey("e", comparison, "room", i if seed is None else seed, demand or f"d{i}")
    return ExpectedSlot(f"s{i}", pair, "main", "P0", "cfg", f"r{i}")


def attempt(slot, result, run_id=None):
    pair = slot.pair_key
    identity = RunIdentity(run_id or slot.selected_run_id, pair.experiment_id,
                           pair.comparison_id, slot.purpose, pair.scenario_id,
                           slot.strategy_id, pair.seed, pair.demand_id, slot.config_id)
    if result is None:
        return ExperimentRecord(slot.slot_id, identity, None,
                                ExecutionDiagnostic("setup", "ValueError", "bad input"))
    return ExperimentRecord(slot.slot_id, identity, replace(result, run_id=identity.run_id))


def test_metric_conflict_identifies_selected_attempt(result):
    slot = planned(7)
    records = [attempt(slot, result, "history"),
               attempt(slot, replace(result, definition_version="unknown"))]
    with pytest.raises(MetricContractError) as error:
        prepare_samples(records, key(), plan=ExperimentPlan((slot,)))
    note, = error.value.__notes__
    assert "slot_id=s7" in note and "run_id=r7" in note and repr(key()) in note


def test_group_counts_and_reasons(result):
    slots = [planned(i) for i in range(9)]
    slots.append(replace(planned(9), selected_run_id=None))
    failed = replace(result, status=RunStatus.FAILED, failure=Failure(2, 8, "ValueError", "bad"))
    partial = replace(result, status=RunStatus.INCOMPLETE,
                      clearance=replace(result.clearance, completed=False, incomplete_reason="limit"))
    records = [attempt(slots[0], failed), attempt(slots[1], partial),
               attempt(slots[2], None), attempt(slots[3], replace(result, main=None))]
    for slot, value in zip(slots[4:9], (None, float("nan"), float("inf"), -float("inf"), 0)):
        item = replace(result.main.metrics[0], value=value,
                       availability_reason="no_samples" if value is None else None)
        records.append(attempt(slot, replace(result, main=replace(result.main, metrics=(item,)))))
    (group,) = prepare_samples(records, key(), plan=ExperimentPlan(slots))
    assert group.counts == SummaryCounts(10, 9, 9, 1, 0, 6, 1, 1, 1, 1, 2, 3)
    assert [(s.identity.run_id, s.value) for s in group.samples] == [("r8", 0)]
    assert [e.reason.value for e in group.exclusions] == [
        "failed", "incomplete", "execution_failed", "metric_missing", "metric_unavailable",
        "non_finite", "non_finite", "non_finite", "not_run",
    ]
    assert "stage=8" in group.exclusions[0].detail
    assert group.exclusions[1].detail == "limit"
    assert group.exclusions[2].diagnostic.message == "bad input"
    assert group.exclusions[4].detail == "no_samples"
    assert group.exclusions[-1].run_id is None
    assert (group,) == prepare_samples(reversed(records), key(), plan=ExperimentPlan(reversed(slots)))


def test_selected_attempt_only_and_history_preserved(result):
    slot = planned(1)
    records = [attempt(slot, result), attempt(slot, None, "old")]
    (group,) = prepare_samples(records, key(), plan=ExperimentPlan((slot,)))
    assert group.counts == SummaryCounts(1, 2, 1, 0, 1, 1, 0, 0, 0, 1, 0, 0)
    assert group.samples[0].identity.run_id == "r1"
    assert group.exclusions[0].reason is ExclusionReason.NOT_SELECTED
    assert group.exclusions[0].diagnostic.stage == "setup"
    retry = replace(slot, selected_run_id="old")
    (group,) = prepare_samples(records, key(), plan=ExperimentPlan((retry,)))
    assert not group.samples and group.counts.execution_failed_count == 1
    assert group.exclusions[1].status is RunStatus.SUCCESS
    with pytest.raises(PlanValidationError):
        prepare_samples(records, key(), plan=ExperimentPlan((replace(slot, selected_run_id=None),)))


def test_all_group_dimensions_and_empty_plan_groups(result):
    a = planned(1)
    slots = [a, replace(planned(2), purpose="sensitivity"), replace(planned(3), config_id="other"),
             replace(planned(4), pair_key=replace(a.pair_key, experiment_id="other")),
             replace(planned(5), pair_key=replace(a.pair_key, scenario_id="other")),
             replace(planned(6), pair_key=a.pair_key, strategy_id="P1")]
    records = [attempt(slot, result) for slot in slots]
    groups = prepare_samples(iter(records), key(), plan=ExperimentPlan(slots))
    assert len(groups) == 6 and all(g.counts.valid_count == 1 for g in groups)
    assert groups == prepare_samples(reversed(records), key(), plan=ExperimentPlan(reversed(slots)))
    empty = prepare_samples([], key(), plan=ExperimentPlan(
        replace(s, selected_run_id=None) for s in (a, slots[-1])
    ))
    assert [g.group.strategy_id for g in empty] == ["P0", "P1"]
    assert all(g.counts == SummaryCounts(1, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0) for g in empty)


@pytest.mark.parametrize("seed", [1, 2])
def test_reused_demand_across_comparisons_rejected(result, seed):
    slots = (planned(1), planned(2, comparison="other", demand="d1", seed=seed))
    with pytest.raises(DemandReuseError, match="d1.*s1/r1.*s2/r2"):
        prepare_samples([attempt(s, result) for s in slots], key(), plan=ExperimentPlan(slots))


def test_same_seed_distinct_demands_and_frozen_order(result):
    slots = (planned(1), planned(2, comparison="other", seed=1))
    plan = ExperimentPlan(slots)
    records = [attempt(s, result) for s in slots]
    (group,) = prepare_samples(reversed(records), key(), plan=plan)
    assert [s.identity.run_id for s in group.samples] == ["r1", "r2"]
    assert group.counts.valid_count == 2
    with pytest.raises(PlanValidationError):
        prepare_samples(records + [records[0]], key(), plan=plan)
    with pytest.raises(FrozenInstanceError):
        group.counts.valid_count = 0
    external = list(group.samples)
    copy = replace(group, samples=external, exclusions=[])
    external.clear()
    assert copy == group
    with pytest.raises(TypeError):
        group.samples[0] = group.samples[1]


def test_missing_metric_exclusion_is_local(result):
    slot = planned(1)
    plan = ExperimentPlan((slot,))
    records = [attempt(slot, result)]
    (missing,) = prepare_samples(records, key("congestion_rate"), plan=plan)
    (valid,) = prepare_samples(records, key(), plan=plan)
    assert missing.counts.missing_count == 1 and not missing.samples
    assert valid.samples[0].value == 0.5
    with pytest.raises(ValueError, match="不守恒"):
        replace(valid.counts, success_count=0)


@pytest.mark.parametrize("values, expected", [
    ([1, 2, 3], (2, 1, 1, 2)),
    ([1, 2, 3, 4], (2.5, 5 / 3, 1.2909944487358056, 2.5)),
    ([7], (7, None, None, 7)),
    ([0], (0, None, None, 0)),
    ([0, 0, 0], (0, 0, 0, 0)),
    ([9, 1, 2], (4, 19, 4.358898943540674, 2)),
])
def test_run_statistics_by_hand(result, values, expected):
    slots = [planned(i) for i in range(len(values))]
    records = []
    for slot, value in zip(slots, values):
        count = MetricValue("completed_students", value, value, None, None, "students")
        records.append(attempt(slot, replace(result, run=(count,))))
    target = key("completed_students", "run", "students")
    (summary,) = summarize_runs(records, target, plan=ExperimentPlan(slots))
    assert summary.n == len(values)
    assert (summary.mean, summary.variance, summary.std, summary.median) == pytest.approx(expected)


def test_empty_summary_preserves_exclusions(result):
    slots = (planned(1), replace(planned(2), selected_run_id=None))
    plan = ExperimentPlan(slots)
    records = [attempt(slots[0], result)]
    target = key("congestion_rate")
    (group,) = prepare_samples(records, target, plan=plan)
    (summary,) = summarize_runs(records, target, plan=plan)
    assert summary.n == 0 and summary.samples == ()
    assert (summary.mean, summary.variance, summary.std, summary.median) == (None,) * 4
    assert summary.counts == group.counts and summary.exclusions == group.exclusions
    assert [e.reason for e in summary.exclusions] == [
        ExclusionReason.METRIC_MISSING, ExclusionReason.NOT_RUN,
    ]


def test_unequal_denominators_have_equal_run_weights(result):
    slots = (planned(1), planned(2))
    records = []
    for slot, (num, den) in zip(slots, [(1, 2), (90, 100)]):
        item = MetricValue("utilization_rate", num / den, num, den, den, "ratio")
        records.append(attempt(slot, replace(result, main=replace(result.main, metrics=(item,)))))
    (summary,) = summarize_runs(records, key(), plan=ExperimentPlan(slots))
    assert [p.denominator for p in summary.samples] == [2, 100]
    assert summary.n == 2
    assert summary.mean == pytest.approx(0.7)
    assert summary.median == pytest.approx(0.7)
    assert summary.variance == pytest.approx(0.08)
    assert summary.std == pytest.approx(0.282842712474619)


def test_summary_determinism_isolation_and_frozen_input(result):
    slots = [planned(2), planned(1), replace(planned(3), strategy_id="P1")]
    records = [attempt(slots[0], result), attempt(slots[1], None), attempt(slots[2], None)]
    plan = ExperimentPlan(slots)
    before = deepcopy((records, plan))
    summaries = summarize_runs(records, key(), plan=plan)
    assert summaries == summarize_runs(records, key(), plan=plan)
    assert summaries == summarize_runs(reversed(records), key(), plan=ExperimentPlan(reversed(slots)))
    main, empty = summaries
    assert main.n == 1 and main.mean == 0.5 and main.counts.execution_failed_count == 1
    assert empty.n == 0 and empty.mean is None
    occupied = summarize_runs(records, key("occupancy_rate"), plan=plan)
    assert occupied[0].mean == 0.75
    assert (records, plan) == before
    with pytest.raises(FrozenInstanceError):
        main.mean = 10
    with pytest.raises(TypeError):
        main.samples[0] = main.samples[0]


def interval_inputs(result, values):
    slots = [planned(i) for i in range(len(values))]
    records = []
    for slot, value in zip(slots, values):
        item = MetricValue("completed_students", value, value, None, None, "students")
        records.append(attempt(slot, replace(result, run=(item,))))
    if not slots:
        slots.append(replace(planned(0), selected_run_id=None))
    return records, key("completed_students", "run", "students"), ExperimentPlan(slots)


@pytest.mark.parametrize("values, df, reason", [
    ([], None, "NO_SAMPLES"), ([4], 0, "INSUFFICIENT_SAMPLES"),
])
def test_interval_insufficient_samples(result, values, df, reason):
    records, target, plan = interval_inputs(result, values)
    (summary,) = summarize_runs(records, target, plan=plan)
    assert summary.confidence_interval is None and summary.interval_reason == reason
    assert summary.degrees_of_freedom == df and summary.standard_error is None
    assert not summary.interval_degenerate


@pytest.mark.parametrize("values, critical, half_width", [
    ([1, 3], 12.7062047364, 12.7062047364),
    ([1, 2, 3], 4.3026527297, 2.4841377117),
])
def test_real_student_t_interval(result, values, critical, half_width):
    pytest.importorskip("scipy.stats")
    records, target, plan = interval_inputs(result, values)
    (summary,) = summarize_runs(records, target, plan=plan)
    assert summary.interval_method == "student_t_two_sided"
    assert summary.confidence_level == 0.95 and summary.interval_reason is None
    assert summary.degrees_of_freedom == len(values) - 1
    assert summary.critical_value == pytest.approx(critical)
    assert summary.standard_error == pytest.approx(half_width / critical)
    assert summary.confidence_interval == pytest.approx((2 - half_width, 2 + half_width))
    assert summary.confidence_interval[0] <= summary.confidence_interval[1]
    assert (summary,) == summarize_runs(records, target, plan=plan)
    assert (summary,) == summarize_runs(reversed(records), target,
                                       plan=ExperimentPlan(reversed(plan.slots)))
    with pytest.raises(FrozenInstanceError):
        summary.confidence_level = 0.9
    with pytest.raises(TypeError):
        summary.confidence_interval[0] = 0


def test_custom_confidence_level(result):
    pytest.importorskip("scipy.stats")
    records, target, plan = interval_inputs(result, [1, 3])
    (summary,) = summarize_runs(records, target, plan=plan, confidence_level=0.90)
    assert summary.confidence_level == 0.90
    assert summary.confidence_interval == pytest.approx((-4.313751515, 8.313751515))


@pytest.mark.parametrize("value", [0, 5])
def test_degenerate_interval_without_scipy(result, monkeypatch, value):
    monkeypatch.setitem(sys.modules, "scipy.stats", None)
    records, target, plan = interval_inputs(result, [value, value])
    (summary,) = summarize_runs(records, target, plan=plan)
    assert summary.confidence_interval == (value, value)
    assert summary.interval_degenerate and summary.standard_error == 0
    assert summary.interval_reason is None and summary.critical_value is None


def test_missing_scipy_preserves_statistics(result, monkeypatch):
    monkeypatch.setitem(sys.modules, "scipy.stats", None)
    records, target, plan = interval_inputs(result, [1, 2, 3])
    (summary,) = summarize_runs(records, target, plan=plan)
    assert (summary.n, summary.mean, summary.variance, summary.std, summary.median) == (3, 2, 1, 1, 2)
    assert summary.confidence_interval is None and summary.interval_reason == "SCIPY_UNAVAILABLE"
    assert summary.degrees_of_freedom == 2 and summary.critical_value is None


@pytest.mark.parametrize("level", [0, 1, -0.5, 1.5, True, "0.95", None, float("nan"), float("inf")])
def test_invalid_level_even_with_empty_plan(level):
    with pytest.raises(ValueError, match="confidence_level"):
        summarize_runs([], key(), plan=ExperimentPlan(()), confidence_level=level)


@pytest.mark.parametrize("critical", [-1.0, float("inf")])
def test_invalid_quantile_cannot_produce_reversed_interval(result, monkeypatch, critical):
    scipy_stats = pytest.importorskip("scipy.stats")
    monkeypatch.setattr(scipy_stats.t, "ppf", lambda q, df: critical)
    records, target, plan = interval_inputs(result, [1, 3])
    (summary,) = summarize_runs(records, target, plan=plan)
    assert summary.confidence_interval is None and summary.interval_reason == "NUMERICAL_ERROR"


def real_trial(slot, arrivals, *, policy=None, run_id=None, fail=False):
    """由同一计划身份驱动仿真和归档，直接使用真实计算结果。"""
    pair = slot.pair_key
    rid = run_id or slot.selected_run_id
    model = StudyRoomModel(scenario_id=pair.scenario_id, seed=pair.seed, rows=1, columns=1,
                           T=4, L=2, arrivals=arrivals, departure_policy=policy)
    collector = SimulationDataCollector(rid)
    model.initialize()
    collector.capture(model)
    if fail:
        with patch.object(model, "check_consistency", side_effect=RuntimeError("integration fault")):
            with pytest.raises(RuntimeError, match="integration fault"):
                model.advance_one_minute()
    else:
        while model.running:
            model.advance_one_minute()
    data = collector.finalize(model)
    assert data.intervals == tuple(model.intervals)
    metrics = compute_metrics(data)
    identity = RunIdentity(rid, pair.experiment_id, pair.comparison_id, slot.purpose,
                           pair.scenario_id, slot.strategy_id, pair.seed, pair.demand_id,
                           slot.config_id)
    assert data.run_id == metrics.run_id == identity.run_id == rid
    return model, data, ExperimentRecord(slot.slot_id, identity, metrics)


def test_real_identity_and_frozen_chain():
    slot = planned(1)
    model, data, record = real_trial(slot, [Arrival("A", 0, 2, 4)])
    plan = ExperimentPlan((slot,))
    (row,) = resolve_experiment(plan, [record]).slots
    assert row.selected is record and record.metrics.status is RunStatus.SUCCESS
    assert record.identity.pair_key == PairKey("e", "c", "room", 1, "d1")
    assert _extract_metric(record.metrics, key()).value == 0.5
    (group,) = prepare_samples([record], key(), plan=plan)
    (summary,) = summarize_runs([record], key(), plan=plan)
    assert group.samples == summary.samples and summary.samples[0].identity == record.identity
    assert summary.mean == 0.5 and summary.n == 1
    with pytest.raises(FrozenInstanceError):
        data.intervals[0].snapshot.seats[0].state = SeatState.FREE
    with pytest.raises(FrozenInstanceError):
        record.metrics.main.metrics[0].value = 1
    with pytest.raises(FrozenInstanceError):
        summary.samples[0].value = 1
    assert tuple(model.intervals) == data.intervals


def test_real_outcomes_and_explicit_retry():
    slots = [planned(i) for i in (1, 2, 3)]
    demand = [Arrival("A", 0, 2, 4)]
    _, data, history = real_trial(slots[0], demand, run_id="prior", fail=True)
    assert data.failure.stage == 8 and len(data.intervals) == 1
    _, _, success = real_trial(slots[0], demand)
    _, _, failed = real_trial(slots[1], demand, fail=True)
    _, _, incomplete = real_trial(slots[2], [Arrival("A", 0, 10, 4)])
    assert failed.metrics.status is RunStatus.FAILED
    assert incomplete.metrics.status is RunStatus.INCOMPLETE and incomplete.metrics.main is not None
    records = [history, success, failed, incomplete]
    plan = ExperimentPlan(slots)
    resolution = resolve_experiment(plan, records)
    assert resolution.slots[0].selected is success
    assert all(r.identity.pair_key == s.pair_key
               for s, r in zip(slots, (success, failed, incomplete), strict=True))
    (group,) = prepare_samples(records, key(), plan=plan)
    (summary,) = summarize_runs(records, key(), plan=plan)
    assert group.counts == summary.counts == SummaryCounts(3, 4, 3, 0, 1, 1, 1, 1, 0, 1, 0, 0)
    assert [p.identity.run_id for p in summary.samples] == ["r1"]
    old, fault, limit = summary.exclusions
    assert (old.run_id, old.reason, old.status) == ("prior", ExclusionReason.NOT_SELECTED, RunStatus.FAILED)
    assert "integration fault" in old.detail and "stage=8" in fault.detail
    assert fault.reason is ExclusionReason.FAILED and limit.reason is ExclusionReason.INCOMPLETE
    assert limit.detail == incomplete.metrics.clearance.incomplete_reason
    selected_failure = ExperimentPlan([replace(slots[0], selected_run_id="prior"), *slots[1:]])
    (empty,) = summarize_runs(records, key(), plan=selected_failure)
    assert empty.n == 0 and empty.counts.failed_count == 2 and empty.mean is None


def test_real_two_metrics_from_minute_records():
    # 第一分钟结束时尚未完成的学生暂离，分钟 2 返回。
    def policy(t, student, rng):
        return 2 if t == 1 else None

    slots = [planned(i) for i in (1, 2, 3)]
    plan = ExperimentPlan(slots)
    records = []
    occupied, held, free = SeatState.OCCUPIED, SeatState.HELD, SeatState.FREE
    expected = [(occupied, free, free, free), (occupied, held, occupied, free),
                (occupied, held, occupied, occupied)]
    for minutes, slot in enumerate(slots, 1):
        model, _, record = real_trial(slot, [Arrival("A", 0, minutes, 4)], policy=policy)
        states = tuple(m.snapshot.seats[0].state for m in model.intervals if m.phase == "main")
        assert states == expected[minutes - 1]
        assert record.metrics.status is RunStatus.SUCCESS
        records.append(record)

    # 手算 df=2，t*=4.30265273。原始比例的区间不截断。
    cases = [
        (key(), (1, 2, 3), 0.5, 1/16, 0.25, 0.5, (-0.121034428, 1.121034428)),
        (key("occupancy_rate"), (1, 3, 4), 2/3, 7/48, 0.381881308, 0.75,
         (-0.281979092, 1.615312425)),
    ]
    for target, nums, mean, variance, std, median, bounds in cases:
        (group,) = prepare_samples(records, target, plan=plan)
        assert [(p.numerator, p.denominator, p.value) for p in group.samples] == [
            (num, 4, num / 4) for num in nums
        ]
        (summary,) = summarize_runs(records, target, plan=plan)
        assert summary.samples == group.samples and summary.n == 3
        assert (summary.mean, summary.variance, summary.std, summary.median) == pytest.approx(
            (mean, variance, std, median)
        )
        if summary.interval_reason == "SCIPY_UNAVAILABLE":
            assert summary.confidence_interval is None
        else:
            assert summary.degrees_of_freedom == 2 and summary.confidence_level == 0.95
            assert summary.confidence_interval == pytest.approx(bounds)


def test_real_waiting_equal_weights_zero_and_missing():
    slots = [planned(i) for i in (1, 2, 3)]
    arrivals = [Arrival("A", 0, 2, 4)]
    demands = [arrivals, [*arrivals, Arrival("B", 1, 1, 4)], []]
    records = [real_trial(s, d)[2] for s, d in zip(slots, demands, strict=True)]
    plan = ExperimentPlan(slots)
    (waiting,) = summarize_runs(records, key("average_waiting_time", unit="minutes"), plan=plan)
    assert [(p.value, p.denominator) for p in waiting.samples] == [(0, 1), (0.5, 2)]
    assert waiting.mean == 0.25 and waiting.counts.missing_count == 1
    assert waiting.exclusions[0].run_id == "r3" and waiting.exclusions[0].detail == "no_samples"
    (usage,) = summarize_runs(records, key(), plan=plan)
    assert usage.n == 3 and usage.samples[-1].value == 0


def test_real_nonfinite_fault_is_metric_local():
    slot = planned(1)
    _, _, record = real_trial(slot, [Arrival("A", 0, 1, 4)])
    # 正常 Metrics 不产生 NaN，仅在真实结果的独立副本注入单字段故障。
    main = record.metrics.main
    items = tuple(replace(m, value=float("nan")) if m.name == "utilization_rate" else m
                  for m in main.metrics)
    damaged = replace(record, metrics=replace(record.metrics, main=replace(main, metrics=items)))
    plan = ExperimentPlan((slot,))
    (excluded,) = summarize_runs([damaged], key(), plan=plan)
    assert excluded.n == 0 and excluded.counts.invalid_count == 1
    assert excluded.exclusions[0].reason is ExclusionReason.NON_FINITE
    (valid,) = summarize_runs([damaged], key("occupancy_rate"), plan=plan)
    assert valid.n == 1 and valid.mean == _extract_metric(record.metrics, key()).value == 0.25


def test_real_replay_and_random_stream_isolation():
    slot = planned(17)
    arrivals = [Arrival(i, 0, 2, 6) for i in range(3)]
    model, data, record = real_trial(slot, arrivals)
    streams = (model._demand_rng, model._behavior_rng, model._selection_rng)
    before = tuple(rng.getstate() for rng in streams)
    plan = ExperimentPlan((slot,))
    summary = summarize_runs([record], key(), plan=plan)
    assert tuple(rng.getstate() for rng in streams) == before
    # 队列按分钟派生临时随机流，比较完整队序、分配记录及四个初始种子。
    other, replay, repeated = real_trial(slot, arrivals, run_id="replay")
    assert dict(data.random_seeds) == dict(model.random_seeds) == dict(other.random_seeds)
    assert replace(replay, run_id=data.run_id) == data
    assert replace(repeated.metrics, run_id=data.run_id) == record.metrics
    replay_plan = ExperimentPlan((replace(slot, selected_run_id="replay"),))
    (second,) = summarize_runs([repeated], key(), plan=replay_plan)
    assert second.samples[0].value == summary[0].samples[0].value
    assert summary == summarize_runs([record], key(), plan=plan)


def test_real_p0_restored_selection_and_windows(tmp_path):
    # 主窗学习两分钟，清场继续一分钟。每次重读只汇总当前正式尝试。
    scene = ScenarioConfig("room", "P0", 1, 1, 2, 2,
                           DemandSpec(arrivals=[Arrival("A", 0, 3, 1)]),
                           None, "fixture", "single seat", "v1")
    main = key("completed_students", "main", "students")
    clearance = key("completed_students", "clearance", "students")
    run = key("completed_students", "run", "students")
    config = ExperimentConfig("experiment", "comparison", "test", (scene,), (7, 8),
                              (main, clearance, run))
    store = ExperimentStore.create(tmp_path, config)
    first, other = store.resume().plan.slots
    retry = store.retry(first.slot_id).attempts[-1].run_id
    for selected, excluded in ((first.selected_run_id, retry), (retry, first.selected_run_id)):
        batch = ExperimentStore.open(tmp_path).load_batch()
        before = deepcopy(batch)
        summaries = summarize_batch(batch)
        for metric, expected in ((main, 0), (clearance, 1), (run, 1)):
            summary, = summaries[metric]
            assert summary.n == 2 and summary.counts.attempt_count == 3
            assert {p.identity.run_id for p in summary.samples} == {selected, other.selected_run_id}
            exclusion, = summary.exclusions
            assert exclusion.run_id == excluded and exclusion.reason is ExclusionReason.NOT_SELECTED
            assert summary.mean == summary.median == expected
            assert summary.variance == summary.std == 0
            assert summary.confidence_interval == (expected, expected)
            assert (summary,) == summarize_runs(reversed(batch.records), metric, plan=batch.plan)
        assert batch == before
        if selected != retry:
            store.select_run(first.slot_id, retry, "explicit selection")
