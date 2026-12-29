from random import Random
from unittest.mock import Mock

from seat_sim.config import AbsenceSpec, DemandSpec, Period
from seat_sim.experiments.scenarios import demand_digest, generate_demand, make_departure_policy
from seat_sim.simulation.model import Arrival, StudyRoomModel
from seat_sim.simulation.seat import SeatState


def test_periods_and_stable_ids():
    spec = DemandSpec(periods=[Period(0, 1, [(0, 2)]), Period(1, 3, [(2, 1)])],
                      study_duration=[(3, 1)], patience_minutes=[(1, 1)])
    assert generate_demand(spec, Random(1)) == tuple(
        Arrival(i, 1 + i // 2, 3, 1) for i in range(4)
    )


def test_explicit_and_empty_no_draw():
    rng = Random(5)
    before = rng.getstate()
    arrivals = (Arrival("a", 1, 1, 2),)
    for entries in ((), arrivals):
        assert generate_demand(DemandSpec(arrivals=entries), rng) == entries
    assert before == rng.getstate()


def test_weighted_replay_and_isolation():
    spec = DemandSpec(periods=[Period(0, 5, [(1, 1), (2, 3)])],
                      study_duration=[(2, 1), (3, 2)], patience_minutes=[(1, 1), (2, 1)])
    baseline = generate_demand(spec, Random(8))
    rng = Random(8)
    other = generate_demand(spec, Random(9))
    assert baseline != other and demand_digest(other) != demand_digest(baseline)
    assert generate_demand(spec, rng) == baseline
    assert all(a.study_duration in (2, 3) and a.patience_minutes in (1, 2) for a in baseline)


def test_model_controls_repeat_absences_and_clearance():
    policy = Mock(wraps=make_departure_policy(AbsenceSpec(1, [(2, 1)])))
    model = StudyRoomModel(scenario_id="test", seed=2, rows=1, columns=1, T=5, L=6,
                           arrivals=[Arrival("a", 0, 4, 8), Arrival("b", 1, 1, 8)],
                           departure_policy=policy)
    model.initialize()
    while model.running:
        model.advance_one_minute()
    assert [(c.args[0], c.args[1].student_id, c.args[1].remaining_study_time)
            for c in policy.call_args_list] == [(1, "a", 3), (4, "a", 2)]
    assert [r.start for r in model.intervals if r.snapshot.seats[0].state is SeatState.HELD] == [1, 2, 4, 5]
    assert [(e.student.student_id, e.minute) for e in model.exits] == [("a", 8), ("b", 9)]


def test_completed_student_not_eligible():
    assert make_departure_policy(None) is None
    policy = Mock(wraps=make_departure_policy(AbsenceSpec(1, [(1, 1)])))
    model = StudyRoomModel(scenario_id="test", seed=1, rows=1, columns=1, T=2, L=0,
                           arrivals=[Arrival("a", 0, 1, 1)], departure_policy=policy)
    model.initialize()
    while model.running:
        model.advance_one_minute()
    policy.assert_not_called()
