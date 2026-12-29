from dataclasses import replace

import pytest

from seat_sim.analysis.descriptive import MetricKey
from seat_sim.analysis.metrics import RunStatus
from seat_sim.config import AbsenceSpec, DemandSpec, ExperimentConfig, ReservationDemandSpec, ScenarioConfig
from seat_sim.experiments.runner import run_batch, rerun, summarize_batch
from seat_sim.simulation.model import Arrival, StudyRoomModel
from seat_sim.simulation.reservation import ReservationRules
from seat_sim.simulation.seat import SeatState


KEY = MetricKey("reservation_checked_in", "main", "events", "V1.2")
SPEC = ReservationDemandSpec(1, [(1, 1)], 0, 1, [(1, 1)])


def scenario(strategy="P2", spec=SPEC):
    return ScenarioConfig(
        "shared", strategy, 1, 1, 4, 6, DemandSpec(arrivals=[Arrival(1, 1, 2, 3)]),
        None, "fixture", "test", "v1",
        holding_limit_minutes=1 if strategy in ("P1", "P3") else None,
        reservation_demand=spec,
        reservation=ReservationRules(1, 1) if strategy in ("P2", "P3") else None,
    )


def experiment(*scenes):
    return ExperimentConfig("test", "pair", "validation", scenes, (8,), (KEY,))


def values(phase):
    return {m.name: m.value for m in phase.metrics}


def test_real_hand_calculation_and_summary():
    batch = run_batch(experiment(scenario()))
    out = batch.outcomes[0]
    assert not out.diagnostics and out.record.metrics.status is RunStatus.SUCCESS
    states = [r.snapshot.seats[0].state for r in out.data.intervals]
    assert states == [SeatState.RESERVED] * 2 + [SeatState.OCCUPIED] * 2
    m = values(out.record.metrics.main)
    assert m["reserved_seat_minutes"] == 2
    assert m["occupancy_rate"] == 1
    assert m["utilization_rate"] == m["reserved_idle_rate"] == 0.5
    assert m["average_waiting_time"] == 0
    assert m["reservation_checked_in"] == m["reservation_locked"] == 1
    assert sum(m[k + "_seat_minutes"] for k in ("learning", "held", "reserved", "free")) == 4
    assert summarize_batch(batch)[KEY][0].mean == 1
    assert out.record.metrics.clearance.evacuation_minutes == 0


def test_four_strategies_and_replay():
    scenes = [replace(scenario(s), absence=AbsenceSpec(1, [(2, 1)]))
              for s in ("P0", "P1", "P2", "P3")]
    batch = run_batch(experiment(*scenes))
    reverse = run_batch(experiment(*reversed(scenes)))
    first = batch.outcomes[0]
    assert first.willing_count == first.willingness_rate == 1
    for out, other in zip(batch.outcomes, reversed(reverse.outcomes), strict=True):
        assert out.record.metrics.status is RunStatus.SUCCESS
        assert out.reservation_intents is first.reservation_intents
        assert out.arrivals is first.arrivals
        assert out.demand_digest == first.demand_digest == other.demand_digest
        assert out.record.identity.pair_key == first.record.identity.pair_key
        assert replace(out.data, run_id=other.data.run_id) == other.data
        kinds = [e.kind for e in out.data.events]
        s = out.record.identity.strategy_id
        assert ("reservation_checked_in" in kinds) == (s in ("P2", "P3"))
        assert ("hold_expired" in kinds) == (s in ("P1", "P3"))
        assert "held" in kinds
        if s == "P3":
            assert "requeued" in kinds
    retried = rerun(batch, batch.outcomes[-1].record.slot_id)
    assert retried.outcomes[-1].reservation_intents is first.reservation_intents
    assert len(retried.outcomes) == 5
    assert all(g.n == 1 for g in summarize_batch(retried)[KEY])


@pytest.mark.parametrize("grace,expired,cancelled", [(0, 1, 0), (3, 0, 1)])
def test_no_show_and_cancellation_are_disjoint(grace, expired, cancelled):
    spec = replace(SPEC, no_show_probability=1, delay_probability=0)
    scene = replace(scenario(spec=spec), reservation=ReservationRules(1, grace))
    a, b = run_batch(experiment(scenario("P0", spec), scene)).outcomes
    assert a.record.metrics.main_observed_arrivals == 1
    assert b.record.metrics.main_observed_arrivals == 0
    main = values(b.record.metrics.main)
    assert main["reservation_potential_absent"] == 1
    assert main["reservation_expired"] == expired
    assert main["reservation_cancelled_at_t"] == 0
    assert values(b.record.metrics.clearance.phase_metrics)["reservation_cancelled_at_t"] == cancelled


def test_late_and_rejected_no_show():
    late = replace(scenario(), reservation=ReservationRules(1, 0))
    m = values(run_batch(experiment(late)).records[0].metrics.main)
    assert m["reservation_expired"] == m["reservation_late"] == 1
    assert m["reservation_potential_absent"] == 0
    rejected = replace(late, reservation=ReservationRules(0, 0),
                       reservation_demand=replace(SPEC, no_show_probability=1, delay_probability=0))
    result = run_batch(experiment(rejected)).records[0].metrics
    assert result.main_observed_arrivals == 1
    assert values(result.main)["reservation_rejected_capacity"] == 1
    assert values(result.main)["reservation_expired"] == 0


def test_seeded_demand_and_config_identity():
    sc = scenario()
    changed = replace(sc, reservation=ReservationRules(0, 0))
    assert changed.config_id != sc.config_id
    assert changed.demand_id(1) == sc.demand_id(1) != sc.demand_id(2)
    with pytest.raises(ValueError):
        experiment(sc, scenario("P0", replace(SPEC, probability=0)))
    with pytest.raises(ValueError):
        replace(sc, reservation=ReservationRules(2, 0))
    with pytest.raises(ValueError):
        replace(sc, holding_limit_minutes=1)
    with pytest.raises(ValueError):
        replace(sc, reservation_demand=None)


@pytest.mark.parametrize("bad", [dict(probability=-1), dict(no_show_probability=.2),
                                 dict(lead_minutes=[(0, 1)]), dict(delay_minutes=[])])
def test_bad_demand(bad):
    with pytest.raises(ValueError):
        replace(SPEC, **bad)


def test_no_intent_or_empty_demand():
    scene = scenario(spec=replace(SPEC, probability=0))
    out = run_batch(experiment(scene)).outcomes[0]
    assert out.willingness_rate == 0
    assert out.record.metrics.main_observed_arrivals == 1
    empty = run_batch(experiment(replace(scene, demand=DemandSpec(arrivals=[])))).outcomes[0]
    assert empty.willingness_rate is None and empty.willing_count == 0
    assert empty.record.metrics.status is RunStatus.SUCCESS


def test_failed_checkin_isolated_and_retry_not_auto_selected(monkeypatch):
    original = StudyRoomModel._record_minute

    def fail(self):
        if self.policy.strategy_id == "P2" and self.minute == 2:
            raise RuntimeError("commit")
        original(self)

    with monkeypatch.context() as patch:
        patch.setattr(StudyRoomModel, "_record_minute", fail)
        batch = run_batch(experiment(scenario(), scenario("P0")))
    bad, good = batch.outcomes
    assert bad.record.metrics.status is RunStatus.FAILED
    assert good.record.metrics.status is RunStatus.SUCCESS
    assert not any(e.kind == "reservation_checked_in" for e in bad.data.events)
    retry = rerun(batch, bad.record.slot_id)
    assert retry.outcomes[-1].record.metrics.status is RunStatus.SUCCESS
    assert retry.outcomes[-1].reservation_intents is bad.reservation_intents
    assert {s.group.strategy_id: s.n for s in summarize_batch(retry)[KEY]} == {"P0": 1, "P2": 0}
