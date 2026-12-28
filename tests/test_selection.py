"""选座策略单轮测试。输入与种子均为测试夹具。"""

import random
from dataclasses import FrozenInstanceError
from unittest.mock import Mock, call

import pytest

from seat_sim.simulation.seat import Seat
from seat_sim.strategies import selection as sel


def test_immutable_selection_records():
    intents = (sel.SeatIntent("A", 0), sel.SeatIntent("B", 0))
    assignments = (sel.SeatAssignment("A", 0, 0), sel.SeatAssignment("B", 0, 1))
    result = sel.SelectionResult(intents, assignments, 1, 1)
    assert result.assignment_count == 2 and result.reselection_count == 1
    with pytest.raises(FrozenInstanceError):
        result.conflict_events = 0
    with pytest.raises(FrozenInstanceError):
        result.intents[0].seat_id = 1
    with pytest.raises(FrozenInstanceError):
        result.assignments[1].final_seat_id = 0


def seats(*ids):
    return [Seat(i, 0, column) for column, i in enumerate(ids)]


@pytest.mark.parametrize("students,snapshot", [
    (["A", "A"], seats(1, 2)),
    (["A"], seats(1, 1)),
    ([0], [Seat(1, 0, 0).occupy("A")]),
    ([0], [Seat(1, 0, 0).occupy("A").hold("A")]),
    ([1, 2], seats(0)),
    ([1], []),
    ([False], seats(1)),
    ([" "], seats(1)),
    ([0], [object()]),
    ([0], seats(-1)),
    ([0], seats("0")),
    ({"A"}, seats(0)),
    ("A", seats(0)),
    ([0], set(seats(0))),
])
def test_reject_invalid_inputs(students, snapshot):
    rng = random.Random(31)
    before = rng.getstate()
    with pytest.raises(ValueError):
        sel.select_seats(students, snapshot, rng)
    assert rng.getstate() == before


def test_sort_snapshot_without_mutation():
    snapshot = seats(7, 0, 4)
    assert sel._validate_inputs(["Z", 0], snapshot) == (0, 4, 7)
    assert [s.seat_id for s in snapshot] == [7, 0, 4]


def test_one_draw_per_student_from_same_snapshot():
    rng = Mock(spec=random.Random)
    rng.choice.side_effect = [7, 7, 0]
    snapshot = (0, 4, 7)
    intents = sel._generate_intents(["Z", 0, "A"], snapshot, rng)
    assert intents == (sel.SeatIntent("Z", 7), sel.SeatIntent(0, 7), sel.SeatIntent("A", 0))
    assert rng.choice.call_args_list == [call(snapshot)] * 3
    assert all(c.args[0] is snapshot for c in rng.choice.call_args_list)


def test_winners_follow_queue_not_id_and_losers_keep_global_order():
    intents = tuple(sel.SeatIntent(s, i) for s, i in zip("ZBACDE", [4, 1, 1, 4, 1, 4]))
    winners, losers = sel._resolve_intents(intents)
    assert winners == {"Z": 4, "B": 1}
    assert losers == list(intents[2:])


@pytest.mark.parametrize("targets,expected", [
    ([2, 1, 0], (0, 0)),
    ([2, 2, 2, 2], (1, 3)),
    ([0, 1, 0, 1, 0, 2], (2, 3)),
])
def test_conflict_counts_by_contested_seat(targets, expected):
    intents = tuple(sel.SeatIntent(i, target) for i, target in enumerate(targets))
    _, losers = sel._resolve_intents(intents)
    assert sel._conflict_counts(losers) == expected


def test_interleaved_conflicts_and_serial_reselection():
    # 两组失败者依次为 C、D、E，F 虽然排在最后，首选 5 仍需提前锁定。
    candidates = []
    draws = iter([4, 1, 1, 4, 1, 5, 2, 3, 0])

    def draw(options):
        candidates.append(tuple(options))
        target = next(draws)
        assert target in options
        return target

    rng = Mock(spec=random.Random)
    rng.choice.side_effect = draw
    students = list("ZBCDEF")
    result = sel.select_seats(students, seats(5, 3, 4, 1, 0, 2), rng)
    assert candidates == [(0, 1, 2, 3, 4, 5)] * 6 + [(0, 2, 3), (0, 3), (0,)]
    assert [a.student_id for a in result.assignments] == list("ZBCDEF")
    assert [a.final_seat_id for a in result.assignments] == [4, 1, 2, 3, 0, 5]
    assert result.conflict_events == 2
    assert result.conflict_failures == result.reselection_count == 3


def test_everyone_targets_same_seat():
    rng = Mock(spec=random.Random)
    rng.choice.side_effect = [2, 2, 2, 1, 0]
    result = sel.select_seats(["Z", "A", "B"], seats(0, 1, 2), rng)
    assert [a.final_seat_id for a in result.assignments] == [2, 1, 0]
    assert (result.conflict_events, result.conflict_failures) == (1, 2)


def test_distinct_choices_do_not_trigger_reselection():
    rng = Mock(spec=random.Random)
    rng.choice.side_effect = [2, 0]
    result = sel.select_seats(["B", "A"], seats(2, 0, 1), rng)
    assert [a.final_seat_id for a in result.assignments] == [2, 0]
    assert (result.conflict_events, result.conflict_failures) == (0, 0)
    assert rng.choice.call_count == 2


def test_single_zero_ids():
    result = sel.select_seats([0], seats(0), random.Random(9))
    assert result.assignments == (sel.SeatAssignment(0, 0, 0),)
    assert result.assignment_count == 1 and result.reselection_count == 0


@pytest.mark.parametrize("snapshot", [[], seats(1, 0)])
def test_empty_round_preserves_rng(snapshot):
    rng = random.Random(17)
    before = rng.getstate()
    assert sel.select_seats([], snapshot, rng) == sel.SelectionResult((), (), 0, 0)
    assert rng.getstate() == before


def test_global_rng_is_not_an_explicit_stream():
    with pytest.raises(ValueError):
        sel.select_seats([0], seats(0), random)


def test_seeded_result_invariant_to_seat_permutation():
    applicants = ["Z", "B", 0, "D"]
    snapshot = seats(12, 0, 20, 3)
    before = tuple(snapshot)
    first = random.Random(42)
    second = random.Random(42)
    result = sel.select_seats(applicants, snapshot, first)
    assert result.reselection_count > 0
    assert result == sel.select_seats(applicants, snapshot[::-1], second)
    assert first.getstate() == second.getstate()
    assert tuple(snapshot) == before and applicants == ["Z", "B", 0, "D"]


def test_interleaved_streams_leave_demand_and_global_rng_untouched():
    a, b, demand = random.Random(12), random.Random(24), random.Random(36)
    global_state = random.getstate()
    demand_state = demand.getstate()

    def run(rng):
        return sel.select_seats([2, 0, 1], seats(4, 3, 5), rng)

    first_a = run(a)
    first_b = run(b)
    second_a = run(a)
    second_b = run(b)
    for seed, observed in [(12, (first_a, second_a)), (24, (first_b, second_b))]:
        isolated = random.Random(seed)
        assert observed == (run(isolated), run(isolated))
    assert random.getstate() == global_state and demand.getstate() == demand_state


def test_seeded_rounds_conserve_eligibility_and_unique_allocation():
    rng = random.Random(43)
    for n in range(1, 16):
        snapshot = seats(*range(0, 2 * n, 2))
        for k in range(1, n + 1):
            students = list(reversed(range(k)))
            result = sel.select_seats(students, snapshot, rng)
            assert [i.student_id for i in result.intents] == students
            assert [a.student_id for a in result.assignments] == students
            allocated = {a.final_seat_id for a in result.assignments}
            assert len(allocated) == k and allocated <= {s.seat_id for s in snapshot}
            assert result.reselection_count == result.conflict_failures
            for intent, assignment in zip(result.intents, result.assignments, strict=True):
                assert intent.seat_id == assignment.initial_seat_id


def test_external_commit_only():
    from mesa import Model
    from seat_sim.simulation.room import Room
    from seat_sim.simulation.student import StudentAgent

    room, model = Room(1, 2), Model()
    agents = [StudentAgent(model, sid, 0, 1) for sid in ("B", "A")]
    for agent in agents:
        agent.start_waiting(0)
    snapshot = room.available_seats()
    before = [vars(agent).copy() for agent in agents]
    result = sel.select_seats([a.student_id for a in agents], snapshot, random.Random(3))
    assert room.available_seats() == snapshot
    assert [vars(agent) for agent in agents] == before
    for agent, assignment in zip(agents, result.assignments, strict=True):
        room.assign(assignment.final_seat_id, assignment.student_id)
        agent.take_seat(assignment.final_seat_id, 0)
        assert room.get_seat(agent.seat_id).student_id == agent.student_id
    room.check_consistency()
    assert not room.available_seats() and all(s.is_available for s in snapshot)
