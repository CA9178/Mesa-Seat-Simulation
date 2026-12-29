"""Statistics A01～A11：真实 Metrics 数据类型的字段契约。"""

from copy import deepcopy
from dataclasses import FrozenInstanceError, replace

import pytest

from seat_sim.analysis.descriptive import (
    MetricContractError, MetricKey, SamplePoint, _extract_metric,
)
from seat_sim.analysis.metrics import (
    ClearanceMetrics, MetricsResult, MetricValue, PhaseMetrics, RunStatus,
    TimingMetrics, WaitGroup,
)
from seat_sim.analysis.statistics import RunIdentity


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
