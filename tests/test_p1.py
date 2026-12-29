"""限时保留策略的小规模状态、调度和指标验证。"""

import pytest

from seat_sim.analysis.collector import SimulationDataCollector
from seat_sim.analysis.metrics import RunStatus, compute_metrics
from seat_sim.simulation.model import Arrival, StudyRoomModel
from seat_sim.simulation.room import Room
from seat_sim.simulation.seat import SeatState
from seat_sim.simulation.student import StudentState, WaitOutcome
from seat_sim.strategies.policy import resolve_policy


@pytest.mark.parametrize("limit", [None, -1, 1.5, True])
def test_limit_required(limit):
    with pytest.raises(ValueError):
        resolve_policy("P1", limit)


def test_hold_policy_boundaries():
    assert resolve_policy("P0").holding_deadline(3) is None
    p = resolve_policy("P1", 2)
    assert p.holding_deadline(3) == 5 and not p.should_release_hold(3, 4)
    assert p.should_release_hold(3, 5) and p.should_release_hold(3, 6)
    p.check_away(3, 5, False)
    with pytest.raises(RuntimeError):
        p.check_away(3, 5, True)
    with pytest.raises(ValueError):
        resolve_policy("P0", 0)
    with pytest.raises(ValueError):
        resolve_policy("P2")


def test_expire_hold_checks_state_and_ownership():
    room = Room(1, 2)
    room.assign(0, "a")
    with pytest.raises(ValueError):
        room.expire_hold(0, "a")
    room.hold(0, "a")
    with pytest.raises(ValueError):
        room.expire_hold(0, "b")
    with pytest.raises(ValueError):
        room.release(0, "a")
    assert room.expire_hold(0, "a").is_available
    room.assign(1, "a")
    room.check_consistency()


def model_for(arrivals, *, limit, T=6, L=5, returns=None):
    returns = returns or {}
    return StudyRoomModel(
        scenario_id="p1", seed=17, rows=1, columns=1, T=T, L=L, arrivals=arrivals,
        policy=resolve_policy("P1", limit),
        departure_policy=lambda t, s, rng: returns.get((s.student_id, t)),
    )


def finish(model):
    if not model.initialized:
        model.initialize()
    while model.running:
        model.advance_one_minute()
    data = SimulationDataCollector("test").finalize(model)
    return data, compute_metrics(data)


def values(phase):
    return {m.name: m.value for m in phase.metrics}


@pytest.mark.parametrize("limit,held,episodes", [(3, 2, 1), (2, 2, 2), (1, 1, 2), (0, 0, 2)])
def test_return_before_at_after_deadline(limit, held, episodes):
    model = model_for([Arrival("a", 0, 2, 4)], limit=limit, T=4, returns={("a", 1): 3})
    data, metrics = finish(model)
    assert metrics.status is RunStatus.SUCCESS
    student = data.exits[0].student
    assert len(student.wait_history) == episodes
    assert student.remaining_study_time == 0 and data.exits[0].minute == 4
    assert sum(e.kind == "arrived" for e in data.events) == 1
    assert sum(e.kind == "hold_expired" for e in data.events) == episodes - 1
    assert sum(r.snapshot.away_without_seat_count for r in data.intervals) == 2 - held
    m = values(metrics.main)
    assert m["held_seat_minutes"] == held
    assert m["utilization_rate"] == 0.5 and m["occupancy_rate"] == (2 + held) / 4
    if episodes == 2:
        assert student.wait_history[-1].duration == 0
        assert [e.kind for e in data.events if e.minute == 3][-3:] == [
            "returned_without_seat", "requeued", "seated",
        ]


def test_lost_seat_waits_for_return_and_restarts_patience():
    model = model_for([Arrival("a", 0, 3, 2), Arrival("b", 1, 5, 4)],
                      limit=1, T=7, returns={("a", 1): 3})
    model.initialize()
    original = model.students["a"]
    model.advance_one_minute()
    model.advance_one_minute()
    assert original.state is StudentState.AWAY and original.seat_id is None
    assert original.remaining_study_time == 2 and not model.queue.contains("a")
    assert model.room.get_seat(0).student_id == "b"
    with pytest.raises(ValueError):
        original.return_from_away(3)
    model.advance_one_minute()
    assert model.students["a"] is original
    entry = model.queue.get_entry("a")
    assert (entry.enqueue_time, entry.deadline) == (3, 5)
    data, metrics = finish(model)
    first = data.exits[0]
    assert first.minute == 5 and first.student.student_id == "a"
    assert first.student.wait_history[-1].outcome is WaitOutcome.ABANDONED
    assert first.student.remaining_study_time == 2
    m = values(metrics.main)
    assert m["student_abandonment_rate"] == 1/2
    assert m["wait_segment_abandonment_rate"] == 1/3
    assert m["average_waiting_time"] == 0.5
    assert next(g for g in metrics.main.waiting if g.name == "repeat_abandoned_mean_wait").duration.value == 2


def test_simultaneous_expiry_timeout_old_fifo_and_merged_batch():
    model = model_for([Arrival("a", 0, 2, 5), Arrival("b", 1, 1, 2),
                       Arrival("c", 2, 2, 5), Arrival("d", 3, 1, 5)],
                      limit=2, returns={("a", 1): 3})
    data, _ = finish(model)
    at_three = data.intervals[3]
    assert at_three.snapshot.seats[0].student_id == "c"
    assert {q.student_id for q in at_three.snapshot.queue} == {"a", "d"}
    assert [e.kind for e in data.events if e.minute == 3] == [
        "hold_expired", "returned_without_seat", "abandoned", "requeued", "arrived", "seated",
    ]
    assert [a.student_id for a in at_three.selection.intents] == ["c"]


def test_multiple_absences_without_losing_study_progress():
    model = model_for([Arrival("a", 0, 3, 1)], limit=0, returns={("a", 1): 2, ("a", 3): 4})
    data, metrics = finish(model)
    assert [e.minute for e in data.events if e.kind == "hold_expired"] == [1, 3]
    assert values(metrics.main)["hold_expired_students"] == 1
    assert values(metrics.main)["remaining_away_without_seat"] == 0
    assert data.exits[0].minute == 5
    assert [r.start_time for r in data.exits[0].student.wait_history] == [0, 2, 4]


def test_expiry_at_cutoff_and_clearance_return():
    model = model_for([Arrival("a", 0, 2, 3)], limit=1, T=2, L=4, returns={("a", 1): 4})
    data, metrics = finish(model)
    assert data.main_snapshot.seats[0].state is SeatState.HELD
    assert data.intervals[2].snapshot.away_without_seat_count == 1
    assert [(e.minute, e.phase) for e in data.events if e.kind == "hold_expired"] == [(2, "clearance")]
    assert metrics.clearance.evacuation_minutes == 3
    assert values(metrics.main)["held_seat_minutes"] == 1
    assert values(metrics.clearance.phase_metrics)["held_seat_minutes"] == 0
    assert values(metrics.main)["hold_expired_students"] == 0
    assert values(metrics.clearance.phase_metrics)["hold_expired_students"] == 1
    assert data.exits[0].student.wait_history[1].start_time == 4


def test_zero_clearance_limit_preserves_unseated_away():
    data, metrics = finish(model_for([Arrival(1, 0, 3, 2)], T=2, L=0, limit=0, returns={(1, 1): 5}))
    assert metrics.status is RunStatus.INCOMPLETE and not data.exits
    assert values(metrics.main)["remaining_away_without_seat"] == 1
    assert values(metrics.clearance.phase_metrics)["remaining_away_without_seat"] == 1
    assert data.final_snapshot.students[0].remaining_study_time == 2


def test_failed_expiry_minute_is_not_published(monkeypatch):
    model = model_for([Arrival(1, 0, 3, 2)], limit=0, returns={(1, 1): 5})
    model.initialize()
    monkeypatch.setattr(model, "check_consistency", lambda: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        model.advance_one_minute()
    data = SimulationDataCollector("fail").finalize(model)
    assert compute_metrics(data).status is RunStatus.FAILED
    assert len(data.intervals) == 1 and all(e.minute == 0 for e in data.events)


def test_clearance_return_exactly_at_cap_stays_waiting():
    model = model_for([Arrival("a", 0, 4, 2)], limit=2, T=2, L=2, returns={("a", 1): 4})
    data, metrics = finish(model)
    assert data.minute == 4 and len(data.intervals) == 4
    assert [e.minute for e in data.events if e.kind == "hold_expired"] == [3]
    assert metrics.status is RunStatus.INCOMPLETE and data.final_snapshot.seats[0].is_available
    assert data.final_snapshot.queue[0].deadline == 6
    assert data.final_snapshot.students[0].remaining_study_time == 3
    assert all(r.selection is None for r in data.intervals[1:])


def test_repeat_timeout_after_completion_before_arrival():
    model = model_for([Arrival("a", 0, 2, 2), Arrival("b", 1, 3, 3), Arrival("c", 4, 1, 2)],
                      limit=0, T=5, returns={("a", 1): 2})
    data, metrics = finish(model)
    assert [e.kind for e in data.events if e.minute == 4] == [
        "released", "completed", "abandoned", "arrived", "seated",
    ]
    assert data.intervals[4].snapshot.seats[0].student_id == "c"
    assert values(metrics.main)["student_abandonment_rate"] == 1/3
    assert values(metrics.main)["wait_segment_abandonment_rate"] == 1/4
