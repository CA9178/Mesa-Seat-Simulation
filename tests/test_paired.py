from dataclasses import FrozenInstanceError, replace
from itertools import combinations
from math import sqrt
import sys

import pytest

from seat_sim.analysis import paired
from seat_sim.analysis.descriptive import ExclusionReason, MetricKey
from seat_sim.analysis.metrics import (
    ClearanceMetrics, MetricsResult, MetricValue, PhaseMetrics, RunStatus, TimingMetrics,
)
from seat_sim.analysis.statistics import (
    ExperimentPlan, ExperimentRecord, ExpectedSlot, PairKey, PlanValidationError, RunIdentity,
)
from seat_sim.config import AbsenceSpec, DemandSpec, ExperimentConfig, ReservationDemandSpec, ScenarioConfig
from seat_sim.experiments.persistence import ExperimentStore
from seat_sim.experiments.runner import summarize_batch
from seat_sim.simulation.model import Arrival
from seat_sim.simulation.reservation import ReservationRules


KEY = MetricKey("completed_students", "main", "students", "V1.2")


def inputs(left, right, metric=KEY):
    slots, records = [], []
    for side, values in (("P0", left), ("P1", right)):
        for i, value in enumerate(values):
            sid = f"{side}-{i}"
            key = PairKey("exp", "comparison", "scenario", i, f"d{i}")
            rid = None if value == "absent" else "run-" + sid
            slots.append(ExpectedSlot(sid, key, "main", side, "common", rid))
            if rid is None:
                continue
            identity = RunIdentity(rid, "exp", "comparison", "main", "scenario", side, i,
                                   key.demand_id, "common")
            item = MetricValue(metric.name, value, None, None, 1, metric.unit)
            result = MetricsResult(
                rid, "V1.2", RunStatus.SUCCESS, PhaseMetrics("main", 1, (item,), ()),
                ClearanceMetrics(None, True, 0, 0, 0, 0, 0, 0, None), (), None,
                TimingMetrics(None, None, None, "model_dispatch", None), 1, 1, 1,
            )
            records.append(ExperimentRecord(sid, identity, result))
    return ExperimentPlan(slots), records


def match(plan, records):
    return paired._match(records, KEY, "P0", "P1", plan)


def test_missing_sides():
    plan, records = inputs(["absent", 2, 3], ["absent", "absent"])
    both, single, missing_slot = next(iter(match(plan, records).values()))
    assert both.baseline.reason == both.candidate.reason == ExclusionReason.NOT_RUN
    assert single.baseline.value == 2 and single.candidate.reason == ExclusionReason.NOT_RUN
    assert missing_slot.candidate is None


@pytest.mark.parametrize("change", [dict(experiment_id="other"), dict(comparison_id="other"),
                                     dict(scenario_id="other"), dict(seed=9), dict(demand_id="other")])
def test_each_key_field_required(change):
    plan, records = inputs([1], [2])
    a, b = plan.slots
    b = replace(b, pair_key=replace(b.pair_key, **change))
    records[1] = replace(records[1], identity=replace(records[1].identity, **change))
    rows = match(ExperimentPlan((a, b)), records)
    assert sum(map(len, rows.values())) == 2
    assert not any(r.complete for group in rows.values() for r in group)


def test_identity_conflicts():
    plan, records = inputs([1], [2])
    a, b = plan.slots
    with pytest.raises(PlanValidationError):
        match(plan, records + records)
    with pytest.raises(PlanValidationError):
        match(ExperimentPlan((a, b, b)), records)
    with pytest.raises(PlanValidationError):
        match(ExperimentPlan((a, replace(b, config_id="other"))), records)
    with pytest.raises(ValueError):
        paired._match(records, KEY, "P0", "P0", plan)


def test_direction_and_percentage_points():
    plan, records = inputs([2, 3], [1, 8])
    rows, = match(plan, records).values()
    assert [r.difference for r in rows] == [-1, 5]
    assert rows[0].percentage_points is None
    metric = MetricKey("utilization_rate", "main", "ratio", "V1.2")
    plan, records = inputs([.50], [.62], metric)
    (row,), = paired._match(records, metric, "P0", "P1", plan).values()
    assert (row.baseline.value, row.candidate.value) == (.50, .62)
    assert row.percentage_points == pytest.approx(12)


def compare(left, right, metric=KEY, level=.95):
    plan, records = inputs(left, right, metric)
    result, = paired.compare_paired(records, metric, baseline="P0", candidate="P1",
                                    plan=plan, confidence_level=level)
    return result


def test_equal_weight_and_relative():
    r = compare([1, 1, 1], [2, 4, 6])
    assert (r.n, r.mean, r.std, r.variance, r.median) == (3, 3, 2, 4, 3)
    r = compare([1, 3], [2, 3, 100])
    assert (r.baseline_mean, r.candidate_mean, r.relative_change) == (2, 2.5, .25)
    assert r.n == 2 and r.mean == r.median == .5 and len(r.unmatched) == 1
    assert compare([0], [1]).relative_change is None
    ratio = compare([.5], [.62], MetricKey("utilization_rate", "main", "ratio", "V1.2"))
    assert ratio.mean_percentage_points == pytest.approx(12)
    assert ratio.relative_change == pytest.approx(.24)


def test_empty_and_single():
    empty = compare(["absent"], ["absent"])
    assert empty.n == 0 and len(empty.unmatched) == 1
    assert empty.mean is empty.std is empty.variance is empty.median is None
    single = compare([3], [2])
    assert single.n == 1 and single.mean == single.median == -1
    assert single.variance is single.std is None


def test_paired_t_hand_calculation():
    scipy = pytest.importorskip("scipy.stats")
    r = compare([1, 1, 1], [2, 4, 6])
    assert r.degrees_of_freedom == 2
    assert r.t_statistic == pytest.approx(3 * sqrt(3) / 2)
    assert r.p_value == pytest.approx(.12169, abs=1e-5)
    assert r.p_value == pytest.approx(scipy.ttest_rel([2, 4, 6], [1, 1, 1]).pvalue)
    half = 4.3026527297 * 2 / sqrt(3)
    assert r.confidence_interval == pytest.approx((3 - half, 3 + half))
    assert r.exploratory and r.adjustment == "none" and r.test_reason is None
    reverse = compare([2, 4, 6], [1, 1, 1], level=.90)
    assert reverse.t_statistic == -r.t_statistic and reverse.p_value == r.p_value
    half = 2.91998558 * 2 / sqrt(3)
    assert reverse.confidence_interval == pytest.approx((-3 - half, -3 + half))


@pytest.mark.parametrize("diff", [0, 3, -1])
def test_constant_difference(diff):
    r = compare([1, 2, 3], [1 + diff, 2 + diff, 3 + diff])
    assert r.variance == r.std == 0 and r.mean == diff
    assert r.confidence_interval == (diff, diff) and r.interval_degenerate
    assert r.test_reason == "ZERO_DIFFERENCE_VARIANCE"
    assert r.t_statistic is r.p_value is None


@pytest.mark.parametrize("values", [["absent"], [0]])
def test_insufficient(values):
    r = compare(values, values)
    assert r.t_statistic is r.p_value is r.confidence_interval is None
    assert r.test_reason == "INSUFFICIENT_SAMPLES"


def test_optional_scipy(monkeypatch):
    monkeypatch.setitem(sys.modules, "scipy.stats", None)
    r = compare([1, 1, 1], [2, 4, 6])
    assert r.mean == 3 and r.std == 2 and r.degrees_of_freedom == 2
    assert r.interval_reason == r.test_reason == "SCIPY_UNAVAILABLE"
    assert r.confidence_interval is r.t_statistic is r.p_value is None


def test_invalid_confidence():
    with pytest.raises(ValueError):
        compare([1], [2], level=1)


def test_exclusions_and_failed_selection():
    plan, records = inputs([0, 1, 2, 3, 4, 5], [0, 2, 3, None, float("inf"), 6])
    retry = replace(records[7], identity=replace(records[7].identity, run_id="retry"),
                    metrics=replace(records[7].metrics, run_id="retry"))
    for i, status in ((7, RunStatus.FAILED), (8, RunStatus.INCOMPLETE)):
        records[i] = replace(records[i], metrics=replace(records[i].metrics, status=status))
    records[-1] = replace(records[-1], metrics=replace(records[-1].metrics, main=None))
    result, = paired.compare_paired([retry, *records], KEY, baseline="P0", candidate="P1", plan=plan)
    assert result.n == 1 and result.mean == 0
    assert [m.candidate.reason for m in result.unmatched] == [
        ExclusionReason.FAILED, ExclusionReason.INCOMPLETE, ExclusionReason.METRIC_UNAVAILABLE,
        ExclusionReason.NON_FINITE, ExclusionReason.METRIC_MISSING,
    ]
    assert result.unmatched[0].history[0].run_id == "retry"


def test_real_four_strategies_restored(tmp_path):
    strategies = ("P0", "P1", "P2", "P3")
    scenes = tuple(ScenarioConfig(
        "room", s, 1, 1, 5, 8, DemandSpec(arrivals=[Arrival(1, 1, 3, 5)]),
        AbsenceSpec(.5, [(2, 1)]), "fixture", "test", "v1",
        holding_limit_minutes=1 if s in ("P1", "P3") else None,
        reservation_demand=ReservationDemandSpec(1, [(1, 1)], 0, 1, [(1, 1)]),
        reservation=ReservationRules(1, 1) if s in ("P2", "P3") else None,
    ) for s in strategies)
    metric = MetricKey("occupancy_rate", "main", "ratio", "V1.2")
    cfg = ExperimentConfig("exp", "comparison", "test", scenes, (3, 8, 13), (metric,))
    store = ExperimentStore.create(tmp_path, cfg)
    first = store.resume().plan.slots[0]
    new = store.retry(first.slot_id).attempts[-1].run_id
    for selected in (first.selected_run_id, new):
        if selected == new:
            store.select_run(first.slot_id, new, "review")
        batch = ExperimentStore.open(tmp_path).load_batch()
        summaries = {s.group.strategy_id: s for s in summarize_batch(batch)[metric]}
        for base, candidate in combinations(strategies, 2):
            def compare_batch(records, plan):
                return paired.compare_paired(records, metric, baseline=base, candidate=candidate, plan=plan)
            result, = compare_batch(batch.records, batch.plan)
            reverse = replace(batch.plan, slots=tuple(reversed(batch.plan.slots)))
            assert compare_batch(reversed(batch.records), reverse) == (result,)
            assert result.n == 3 and not result.unmatched
            assert result.mean == pytest.approx(summaries[candidate].mean - summaries[base].mean)
            assert result.baseline_mean == summaries[base].mean
            assert result.candidate_mean == summaries[candidate].mean
            for row in result.pairs:
                assert row.key == row.baseline.identity.pair_key == row.candidate.identity.pair_key
            if base == "P0":
                assert result.pairs[0].baseline.identity.run_id == selected
                assert result.pairs[0].history[0].run_id != selected
            with pytest.raises(FrozenInstanceError):
                result.pairs[0].baseline.value = 0
