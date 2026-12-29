import pytest

from seat_sim.simulation.reservation import ReservationIntent, ReservationRules, ReservationBook
from seat_sim.simulation.room import Room
from seat_sim.simulation.seat import SeatState
from seat_sim.strategies.reservation import decide_reservations
from seat_sim.simulation.model import Arrival


def test_reserved_transitions():
    room = Room(1, 2)
    assert room.reserve(0, 1).state is SeatState.RESERVED
    assert room.state_counts()[SeatState.RESERVED] == 1
    for action in (room.reserve, room.release, room.hold, room.expire_hold, room.assign):
        with pytest.raises(ValueError):
            action(0, 1)
    for action in (room.check_in, room.cancel_reservation):
        with pytest.raises(ValueError):
            action(0, 2)
    with pytest.raises(ValueError):
        room.assign(1, 1)
    room.check_consistency()
    assert room.check_in(0, 1).state is SeatState.OCCUPIED
    with pytest.raises(ValueError):
        room.check_in(0, 1)
    room.release(0, 1)
    room.reserve(1, 1)
    assert room.cancel_reservation(1, 1).is_available
    room.assign(0, 1)
    room.check_consistency()
    assert room.state_counts(include_reserved=True)[SeatState.RESERVED] == 0


def test_priority_and_capacity():
    intents = [ReservationIntent(i, 2, True, 1, 0) for i in range(8)]
    def decide(items, seats):
        return list(decide_reservations(items, seats, 1, 0, "case"))
    single = decide(intents, [1])
    assert [x.reason for x in single] == [None] + ["conflict"] * 7
    many = decide(intents, range(16))
    assert many == decide(reversed(intents), reversed(range(16)))
    assert many[0].priority == min(x.priority for x in many)
    assert sum(x.reason is None for x in many) == 1
    assert any(x.reason == "capacity" for x in many)
    book = ReservationBook(ReservationRules(1, 0), intents, [Arrival(i, 2, 1, 1) for i in range(8)])
    book.register(many[0])
    with pytest.raises(ValueError):
        book.register(many[0])
