"""P0 单座位状态与归属约束。编号与坐标仅为测试样例。"""

from dataclasses import FrozenInstanceError

import pytest

from seat_sim.simulation.seat import Seat, SeatState


@pytest.mark.parametrize("student", [0, "student-A"])
def test_lifecycle_and_snapshots(student):
    free = Seat("A", 1, 2)
    occupied = free.occupy(student)
    held = occupied.hold(student)
    returned = held.resume(student)
    released = returned.release(student)

    assert free.state is SeatState.FREE and free.student_id is None
    assert occupied.state is SeatState.OCCUPIED and occupied.student_id == student
    assert held.state is SeatState.HELD and held.student_id == student
    assert returned == occupied
    assert released == free
    assert released.occupy("next").student_id == "next"
    for seat in (free, occupied, held, returned, released):
        assert (seat.seat_id, seat.row, seat.column) == ("A", 1, 2)
        assert seat.is_available == (seat.student_id is None)


@pytest.mark.parametrize(
    "state,operation",
    [
        (SeatState.FREE, "hold"),
        (SeatState.FREE, "resume"),
        (SeatState.FREE, "release"),
        (SeatState.OCCUPIED, "occupy"),
        (SeatState.OCCUPIED, "resume"),
        (SeatState.HELD, "occupy"),
        (SeatState.HELD, "hold"),
        (SeatState.HELD, "release"),
    ],
)
def test_invalid_transition(state, operation):
    owner = None if state is SeatState.FREE else 1
    seat = Seat(1, 0, 0, state, owner)
    with pytest.raises(ValueError):
        getattr(seat, operation)(1)
    assert (seat.state, seat.student_id) == (state, owner)


@pytest.mark.parametrize(
    "state,operation",
    [
        (SeatState.OCCUPIED, "hold"),
        (SeatState.OCCUPIED, "release"),
        (SeatState.HELD, "resume"),
        (SeatState.OCCUPIED, "occupy"),
        (SeatState.HELD, "occupy"),
    ],
)
def test_other_student_cannot_take_control(state, operation):
    seat = Seat(1, 0, 0, state, "owner")
    with pytest.raises(ValueError):
        getattr(seat, operation)("other")
    assert seat.student_id == "owner" and not seat.is_available


@pytest.mark.parametrize(
    "state,owner",
    [(SeatState.FREE, 0), (SeatState.OCCUPIED, None), (SeatState.HELD, None),
     ("RESERVED", 1), ("FREE", None)],
)
def test_inconsistent_snapshot_rejected(state, owner):
    with pytest.raises(ValueError):
        Seat(1, 0, 0, state, owner)


@pytest.mark.parametrize("invalid", [None, True, 1.0, "  "])
def test_invalid_id_cannot_impersonate_owner(invalid):
    seat = Seat(1, 0, 0)
    with pytest.raises(ValueError):
        seat.occupy(invalid)
    with pytest.raises(ValueError):
        seat.occupy(1).release(invalid)


def test_snapshot_cannot_be_modified_directly():
    seat = Seat(1, 0, 0)
    with pytest.raises(FrozenInstanceError):
        seat.student_id = "bypass"
