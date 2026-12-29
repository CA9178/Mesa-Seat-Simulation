"""P0 模型测试，全部输入用于验证调度。"""

from dataclasses import FrozenInstanceError
from random import Random
from unittest.mock import patch

import mesa
import pytest

from seat_sim.simulation.model import Arrival, StudyRoomModel
from seat_sim.simulation import model as scheduler
from seat_sim.simulation.seat import SeatState
from seat_sim.simulation.student import StudentState, ExitReason


def make(arrivals=(), **kwargs):
    config = dict(scenario_id="test", seed=17, rows=1, columns=1, T=3, L=2)
    config.update(kwargs)
    return StudyRoomModel(arrivals=arrivals, **config)


@pytest.mark.parametrize("changes", [
    {"T": 0}, {"L": -1}, {"rows": True}, {"columns": 0}, {"scenario_id": " "},
    {"seed": False}, {"departure_policy": 1},
])
def test_bad_configuration(changes):
    with pytest.raises(ValueError):
        make(**changes)


@pytest.mark.parametrize("arrivals", [
    None,
    [Arrival(0, -1, 1, 1)], [Arrival(0, 3, 1, 1)], [Arrival(0, 0, 0, 1)],
    [Arrival(0, 0, 1, 0)], [Arrival(False, 0, 1, 1)], [object()],
    [Arrival("A", 0, 1, 1), Arrival("A", 2, 1, 1)],
])
def test_bad_demand(arrivals):
    with pytest.raises(ValueError):
        make(arrivals)


def test_demand_factory_uses_recorded_seed():
    from random import Random

    def demand(rng):
        return [Arrival(1, 0, rng.randint(1, 10), 1)]

    model = make(demand)
    assert isinstance(model, mesa.Model)
    assert len(set(model.random_seeds.values())) == 4
    assert model._arrivals[0] == demand(Random(model.random_seeds["demand"]))
    assert not model.agents


def finish(model):
    while model.running:
        model.advance_one_minute()


def test_clock_and_eight_stages(monkeypatch):
    model = make(T=2)
    trace = []
    names = (
        "_settle_learning", "_start_absences", "_return_students", "_reservation_checkin",
        "_reservation_expiry", "_expire_and_admit", "_allocate", "check_consistency",
    )
    for name in names:
        original = getattr(model, name)

        def record(name=name, original=original):
            trace.append((model.minute, name))
            original()

        monkeypatch.setattr(model, name, record)
    with pytest.raises(RuntimeError):
        model.advance_one_minute()
    model.initialize()
    with pytest.raises(RuntimeError):
        model.initialize()
    finish(model)
    assert mesa.__version__ == "3.5.5"
    assert trace == [(t, name) for t in range(3) for name in names]
    assert [(r.start, r.end) for r in model.intervals] == [(0, 1), (1, 2)]
    assert (model.steps, model.time, model.minute, model.clearance_minutes) == (2, 2, 2, 0)
    with pytest.raises(RuntimeError):
        model.step()
    assert model.time == 2


def test_completion_preempts_absence_and_timeout_preempts_seating():
    offered = []

    def absence(t, student, rng):
        offered.append((t, student.student_id))
        return t + 1 if t == 2 else None

    model = make([
        Arrival("holder", 0, 2, 4), Arrival("timeout", 0, 2, 2),
        Arrival("old", 1, 3, 5), Arrival("new", 2, 2, 5),
    ], departure_policy=absence)
    # 0 分钟让 holder 处于队首，随后只在学完的边界检查其是否被提供暂离。
    with patch.object(Random, "shuffle", autospec=True):
        model.initialize()
    model.advance_one_minute()
    model.advance_one_minute()
    assert (2, "holder") not in offered
    assert [e.kind for e in model.events if e.minute == 2] == [
        "released", "completed", "abandoned", "arrived", "seated",
    ]
    assert model.room.get_seat(0).student_id == "old"
    assert model.queue.contains("new")
    assert [e.reason for e in model.exits] == [ExitReason.COMPLETED, ExitReason.ABANDONED]
    assert {a.student_id for a in model.agents} == {"old", "new"}


def test_absence_pauses_learning_and_return_precedes_allocation():
    def departure(t, student, rng):
        return 3 if t == 1 else None

    model = make([Arrival(0, 0, 2, 5), Arrival(1, 1, 1, 9)],
                 T=2, L=4, departure_policy=departure)
    model.initialize()
    finish(model)
    assert [r.snapshot.seats[0].state for r in model.intervals] == [
        SeatState.OCCUPIED, SeatState.HELD, SeatState.HELD,
        SeatState.OCCUPIED, SeatState.OCCUPIED,
    ]
    assert model.main_snapshot.students[0].remaining_study_time == 1
    assert model.main_snapshot.students[0].return_time == 3
    assert [(e.minute, e.student.student_id) for e in model.exits] == [(4, 0), (5, 1)]
    assert len(model.exits[0].student.wait_history) == 1
    assert model.exits[1].student.wait_history[0].duration == 3
    assert not model.agents


def test_expiry_at_T_stays_in_main_snapshot_before_clearance():
    model = make([Arrival("A", 0, 1, 4), Arrival("B", 0, 1, 1)], T=1, L=1)
    with patch.object(Random, "shuffle", autospec=True):
        model.initialize()
    finish(model)
    boundary = model.main_snapshot
    assert boundary.seats[0].is_available
    assert boundary.queue[0].student_id == "B" and boundary.queue[0].deadline == 1
    assert boundary.students[0].wait_history == ()
    assert [e.phase for e in model.exits] == ["main", "clearance"]
    assert model.stop_reason == "cleared" and model.clearance_minutes == 0
    with pytest.raises(FrozenInstanceError):
        boundary.minute = 10


@pytest.mark.parametrize("cap", [0, 2])
def test_clearance_limit_preserves_live_state(cap):
    model = make([Arrival("A", 0, 8, 9), Arrival("B", 0, 2, 9)], T=1, L=cap)
    with patch.object(Random, "shuffle", autospec=True):
        model.initialize()
    finish(model)
    assert model.minute == model.time == 1 + cap
    assert len(model.intervals) == 1 + cap
    assert model.stop_reason == "clearance_limit" and model.clearance_minutes is None
    assert model.final_snapshot.students[0].remaining_study_time == 7 - cap
    assert model.final_snapshot.queue == model.main_snapshot.queue
    assert model.final_snapshot.seats[0].student_id == "A"
    assert not model.exits and len(model.agents) == 2


def test_no_new_allocation_at_cap_even_if_a_seat_is_freed():
    model = make([Arrival("A", 0, 2, 6), Arrival("B", 0, 2, 6)], T=1, L=1)
    with patch.object(Random, "shuffle", autospec=True):
        model.initialize()
    finish(model)
    assert model.exits[0].minute == 2
    assert model.final_snapshot.seats[0].is_available
    assert model.final_snapshot.students[0].state is StudentState.WAITING


def test_competition_commits_in_queue_order_once(monkeypatch):
    model = make([Arrival(i, 0, 1, 5) for i in range(4)], columns=3)
    calls = []
    original = scheduler.select_seats

    def choose(ids, seats, rng):
        calls.append(tuple(ids))
        with patch.object(rng, "choice", side_effect=[1, 1, 1, 0, 2]):
            return original(ids, seats, rng)

    monkeypatch.setattr(scheduler, "select_seats", choose)
    model.initialize()
    result = model.intervals[0].selection
    assert len(calls) == 1 and len(calls[0]) == 3
    assert (result.conflict_events, result.conflict_failures) == (1, 2)
    assert [model.room.get_seat(i).student_id for i in (1, 0, 2)] == list(calls[0])
    assert len(model.queue) == 1
    assert all(model.students[s].wait_history[0].duration == 0 for s in calls[0])


def test_partial_commit_failure_is_not_retried(monkeypatch):
    model = make([Arrival(0, 0, 1, 3)])

    def broken(*args, **kwargs):
        raise OSError("test injection")

    monkeypatch.setattr(model.queue, "confirm_seated", broken)
    with pytest.raises(OSError):
        model.initialize()
    assert model.failure == scheduler.Failure(0, 7, "OSError", "test injection")
    assert not model.running and not model.intervals and not model.exits and not model.events
    assert model.room.get_seat(0).student_id == 0
    for action in (model.initialize, model.advance_one_minute, model.step):
        with pytest.raises(RuntimeError):
            action()
    assert model.time == 0


def test_inconsistent_seat_fails_at_stage_eight(monkeypatch):
    model = make()
    model.initialize()
    allocate = model._allocate

    def corrupt():
        allocate()
        model.room.assign(0, "unregistered")

    monkeypatch.setattr(model, "_allocate", corrupt)
    with pytest.raises(RuntimeError):
        model.advance_one_minute()
    assert model.failure.stage == 8 and model.failure.minute == 1
    assert len(model.intervals) == 1


def test_random_streams_and_full_run_reproducibility():
    def demand(rng):
        return [Arrival(i, i // 3, rng.randint(3, 5), 9) for i in range(6)]

    def behavior(t, student, rng):
        return t + 1 if rng.randrange(2) == 0 else None

    options = dict(arrivals=demand, departure_policy=behavior, columns=4, T=4, L=9)
    first, second, perturbed = (make(**options) for _ in range(3))
    demand_state = first._demand_rng.getstate()
    behavior_state = first._behavior_rng.getstate()
    first.initialize()
    assert first._demand_rng.getstate() == demand_state
    assert first._behavior_rng.getstate() == behavior_state
    for _ in range(11):
        perturbed._selection_rng.random()
    perturbed.initialize()
    assert perturbed._demand_rng.getstate() == demand_state
    assert perturbed._behavior_rng.getstate() == behavior_state
    assert perturbed.intervals[0].selection.intents != first.intervals[0].selection.intents
    assert [a.student_id for a in perturbed.intervals[0].selection.assignments] == [
        a.student_id for a in first.intervals[0].selection.assignments
    ]
    second.initialize()
    while first.running or second.running:
        if first.running:
            first.advance_one_minute()
        if second.running:
            second.advance_one_minute()
    for attr in (
        "random_seeds", "events", "exits", "intervals", "main_snapshot",
        "final_snapshot", "stop_reason", "clearance_minutes",
    ):
        assert getattr(first, attr) == getattr(second, attr)
    assert first._demand_rng.getstate() == demand_state


def test_return_exactly_at_protection_boundary_retains_occupied_seat():
    model = make(
        [Arrival(0, 0, 4, 4)], T=2, L=1,
        departure_policy=lambda t, student, rng: 3,
    )
    model.initialize()
    finish(model)
    assert model.final_snapshot.minute == 3
    assert model.final_snapshot.students[0].remaining_study_time == 3
    assert model.final_snapshot.seats[0].state is SeatState.OCCUPIED
    assert model.events[-1].kind == "returned" and model.events[-1].minute == 3
    assert model.stop_reason == "clearance_limit"


def test_bad_behavior_fails_before_holding_seat():
    model = make([Arrival(0, 0, 3, 4)], departure_policy=lambda t, student, rng: t - 1)
    model.initialize()
    with pytest.raises(ValueError):
        model.advance_one_minute()
    assert model.failure.stage == 2 and model.failure.minute == 1
    assert model.room.get_seat(0).state is SeatState.OCCUPIED
    assert len(model.intervals) == 1


def test_main_snapshot_survives_failure_after_cutoff(monkeypatch):
    model = make([Arrival(0, 0, 3, 4)], T=1)
    model.initialize()

    def fail():
        raise OSError("clearance fault")

    monkeypatch.setattr(model, "_return_students", fail)
    with pytest.raises(OSError):
        model.advance_one_minute()
    assert model.failure.stage == 3 and model.failure.minute == 1
    assert model.main_snapshot.students[0].remaining_study_time == 2
    assert len(model.intervals) == 1
