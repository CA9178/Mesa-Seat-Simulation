"""P0 自习室测试。房间尺寸只用于验证边界和布局。"""

import pytest

from seat_sim.simulation.room import Room
from seat_sim.simulation.seat import Seat, SeatState


def check_counts(room, free, occupied, held):
    counts = room.state_counts()
    assert counts == {
        SeatState.FREE: free,
        SeatState.OCCUPIED: occupied,
        SeatState.HELD: held,
    }
    assert sum(counts.values()) == room.capacity == len(room.seats)
    assert len(room.available_seats()) == free
    room.check_consistency()


def test_zero_based_row_major_layout():
    room = Room(2, 3)
    assert (room.rows, room.columns, room.capacity) == (2, 3, 6)
    assert list(room.seats) == list(range(6))
    assert [(s.row, s.column) for s in room.available_seats()] == [
        (0, 0), (0, 1), (0, 2), (1, 0), (1, 1), (1, 2)
    ]
    assert room.get_seat(3) == Seat(3, 1, 0)
    check_counts(room, 6, 0, 0)


@pytest.mark.parametrize("bad", [0, -1, True, 2.0, "2", None])
def test_invalid_dimensions(bad):
    with pytest.raises(ValueError):
        Room(bad, 1)
    with pytest.raises(ValueError):
        Room(1, bad)


@pytest.mark.parametrize("bad,error", [
    (-1, KeyError), (1, KeyError), (False, ValueError), (0.0, ValueError), ("0", ValueError)
])
def test_invalid_seat_id(bad, error):
    room = Room(1, 1)
    with pytest.raises(error):
        room.get_seat(bad)
    with pytest.raises(error):
        room.assign(bad, "A")
    check_counts(room, 1, 0, 0)


def test_read_only_view_and_stable_snapshot():
    room = Room(1, 1)
    view = room.seats
    snapshot = room.available_seats()
    with pytest.raises(TypeError):
        view[0] = Seat(0, 0, 0)
    for attr in ("rows", "columns", "capacity", "seats"):
        with pytest.raises(AttributeError):
            setattr(room, attr, None)
    assert room.assign(0, 0) == view[0]
    assert snapshot == (Seat(0, 0, 0),)
    assert room.available_seats() == ()
    check_counts(room, 0, 1, 0)


def test_lifecycle_conservation_and_reuse():
    room = Room(1, 3)
    assert room.assign(0, 0) == Seat(0, 0, 0, SeatState.OCCUPIED, 0)
    check_counts(room, 2, 1, 0)
    room.assign(2, "A")
    assert room.hold(0, 0) == Seat(0, 0, 0, SeatState.HELD, 0)
    assert room.available_seats() == (Seat(1, 0, 1),)
    check_counts(room, 1, 1, 1)
    assert room.resume(0, 0) == room.get_seat(0)
    check_counts(room, 1, 2, 0)
    assert room.release(0, 0) == Seat(0, 0, 0)
    check_counts(room, 2, 1, 0)
    room.assign(1, 0)
    room.assign(0, "B")
    check_counts(room, 0, 3, 0)


@pytest.mark.parametrize("held", [False, True])
def test_unique_student_and_seat_even_during_absence(held):
    room = Room(1, 2)
    room.assign(0, 0)
    if held:
        room.hold(0, 0)
    original = dict(room.seats)
    for seat_id, student in [(1, 0), (0, "other"), (0, 0)]:
        with pytest.raises(ValueError):
            room.assign(seat_id, student)
        assert dict(room.seats) == original
        room.check_consistency()


@pytest.mark.parametrize("held,action,student", [
    (False, "hold", "other"), (False, "resume", "A"),
    (False, "release", "other"), (True, "hold", "A"),
    (True, "resume", "other"), (True, "release", "A"),
])
def test_rejected_change_preserves_both_indexes(held, action, student):
    room = Room(1, 2)
    room.assign(0, "A")
    room.assign(1, "other")
    if held:
        room.hold(0, "A")
    before = dict(room.seats)
    with pytest.raises(ValueError):
        getattr(room, action)(0, student)
    assert dict(room.seats) == before
    room.check_consistency()


@pytest.mark.parametrize("student", [None, False, 0.0, " "])
def test_invalid_student_rejected(student):
    room = Room(1, 1)
    with pytest.raises(ValueError):
        room.assign(0, student)
    check_counts(room, 1, 0, 0)


def test_consistency_detects_missing_seat():
    room = Room(1, 1)
    # 故意绕过公共接口，验证一致性检查能识别内部损坏。
    del room._seats[0]
    with pytest.raises(RuntimeError, match="容量"):
        room.check_consistency()


@pytest.mark.parametrize("wrong", [Seat(0, 0, 1), Seat(1, 0, 0)])
def test_consistency_detects_wrong_layout(wrong):
    room = Room(1, 1)
    room._seats[0] = wrong
    with pytest.raises(RuntimeError, match="编号或坐标"):
        room.check_consistency()


def test_consistency_detects_duplicate_owner():
    room = Room(1, 2)
    room.assign(0, "A")
    room._seats[1] = room.get_seat(1).occupy("A")
    with pytest.raises(RuntimeError, match="多个座位"):
        room.check_consistency()


def test_consistency_detects_stale_index():
    room = Room(1, 1)
    room._seat_by_student["A"] = 0
    with pytest.raises(RuntimeError, match="索引"):
        room.check_consistency()
