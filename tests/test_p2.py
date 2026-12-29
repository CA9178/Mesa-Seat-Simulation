import pytest

from seat_sim.analysis.collector import SimulationDataCollector
from seat_sim.simulation.model import StudyRoomModel, Arrival
from seat_sim.simulation.reservation import ReservationRules, ReservationIntent
from seat_sim.simulation.seat import SeatState
from seat_sim.strategies.policy import resolve_policy


def model(*intents, T=6, L=5, grace=1, limit=1, duration=1, extra=(), **kwargs):
    return StudyRoomModel(
        scenario_id="test", seed=7, rows=1, columns=1, T=T, L=L,
        arrivals=[Arrival(i.student_id, i.planned, duration, 5) for i in intents] + list(extra),
        policy=resolve_policy("P2", reservation=ReservationRules(limit, grace)),
        reservation_intents=intents + tuple(
            ReservationIntent(a.student_id, a.arrival_time, False, 1, 0) for a in extra
        ), **kwargs,
    )


def run(m):
    collector = SimulationDataCollector("test")
    m.initialize()
    while m.running:
        m.advance_one_minute()
    return collector.finalize(m)


def times(data, kind):
    return [(e.minute, e.student_id) for e in data.events if e.kind == kind]


@pytest.mark.parametrize("delay", [0, 1, 2, None])
def test_checkin_deadline(delay):
    data = run(model(ReservationIntent(1, 2, True, 2, delay)))
    assert times(data, "arrived") == ([] if delay is None else [(2 + delay, 1)])
    assert times(data, "seated") == times(data, "arrived")
    if delay in (0, 1):
        assert times(data, "reservation_checked_in") == [(2 + delay, 1)]
        assert not times(data, "reservation_expired")
        assert data.exits[0].student.wait_history[0].duration == 0
    else:
        assert times(data, "reservation_expired") == [(3, 1)]
        assert times(data, "reservation_late") == ([(4, 1)] if delay else [])
        assert times(data, "reservation_potential_absent") == ([(0, 1)] if delay is None else [])


@pytest.mark.parametrize("grace", [1, 2])
def test_cutoff_cancel(grace):
    data = run(model(ReservationIntent(1, 2, True, 2, None), T=3, L=0, grace=grace))
    assert data.main_snapshot.seats[0].state is SeatState.RESERVED
    assert data.main_snapshot.locks[0].deadline == 2 + grace
    assert data.final_snapshot.seats[0].is_available
    assert times(data, "reservation_cancelled_at_t") == [(3, 1)]
    assert not times(data, "reservation_expired")
    assert data.clearance_minutes == 0


def test_fifo_before_new_lock_and_failed_request_keeps_arrival():
    data = run(model(ReservationIntent(3, 4, True, 2, None),
                     extra=(Arrival(1, 0, 2, 5), Arrival(2, 1, 2, 5))))
    assert times(data, "seated") == [(0, 1), (2, 2), (4, 3)]
    assert times(data, "reservation_rejected_no_seat") == [(2, 3)]


def test_late_queues_after_expiry():
    data = run(model(ReservationIntent(1, 2, True, 2, 2), extra=(Arrival(2, 1, 3, 5),)))
    assert times(data, "seated") == [(3, 2), (6, 1)]
    assert data.exits[-1].student.wait_history[0].duration == 2


def test_rejected_and_pre_window_and_disabled_capacity():
    data = run(model(ReservationIntent(1, 1, True, 2, None),
                     ReservationIntent(2, 3, True, 3, None), limit=0))
    assert times(data, "reservation_rejected_capacity") == [(0, 2)]
    assert times(data, "arrived") == [(1, 1), (3, 2)]


def test_conflict_loser_uses_original_arrival():
    data = run(model(*(ReservationIntent(i, 2, True, 2, None) for i in range(2))))
    loser = times(data, "reservation_rejected_conflict")[0][1]
    winner = next(e.record for e in data.events if e.kind == "reservation_locked")
    rejected = next(e.record for e in data.events if e.kind == "reservation_rejected_conflict")
    assert winner.priority < rejected.priority and rejected.reason == "conflict"
    assert times(data, "arrived") == [(2, loser)]
    assert times(data, "seated") == [(3, loser)]


def test_checkin_failure_not_published(monkeypatch):
    m = model(ReservationIntent(1, 1, True, 1, 0))
    m.initialize()
    def fail():
        raise RuntimeError("publish")
    monkeypatch.setattr(m, "_record_minute", fail)
    with pytest.raises(RuntimeError):
        m.advance_one_minute()
    data = SimulationDataCollector("test").finalize(m)
    assert not times(data, "arrived") and not times(data, "reservation_checked_in")
    assert times(data, "reservation_locked") == [(0, 1)]


def test_same_minute_checkin_reopens_capacity_and_old_lock_survives():
    m = StudyRoomModel(
        scenario_id="test", seed=3, rows=1, columns=2, T=5, L=0,
        arrivals=[Arrival(i, t, 1, 2) for i, t in [(1, 2), (2, 3), (3, 4)]],
        policy=resolve_policy("P2", reservation=ReservationRules(1, 0)),
        reservation_intents=[ReservationIntent(i, i + 1, True, 2, 0) for i in (1, 2, 3)],
    )
    data = run(m)
    assert times(data, "reservation_locked") == [(0, 1), (2, 3)]
    assert times(data, "reservation_rejected_capacity") == [(1, 2)]
    assert times(data, "reservation_checked_in") == [(2, 1), (4, 3)]
    assert times(data, "arrived") == [(2, 1), (3, 2), (4, 3)]


def test_clearance_cancellation_serves_waiter_without_new_arrival():
    data = run(model(ReservationIntent(1, 2, True, 2, 1), T=3, extra=(Arrival(2, 1, 1, 5),)))
    assert times(data, "arrived") == [(1, 2)]
    assert times(data, "seated") == [(3, 2)]
    assert data.clearance_minutes == 1
