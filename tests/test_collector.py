"""用真实 Mesa 模型检查 P0 采集契约。"""

from dataclasses import FrozenInstanceError, replace

import mesa
import pytest

from seat_sim.analysis.collector import CaptureBatch, SimulationDataCollector
from seat_sim.simulation.model import Arrival, StudyRoomModel
from seat_sim.simulation.seat import SeatState
from seat_sim.simulation.student import ExitReason, StudentState


def make(arrivals=(), *, T=2, L=3, columns=1):
    return StudyRoomModel(
        scenario_id="collector-test", seed=41, rows=1, columns=columns, T=T, L=L,
        arrivals=arrivals,
    )


def finish(model):
    while model.running:
        model.advance_one_minute()


def test_capture_each_committed_minute():
    model = make([Arrival(0, 0, 1, 3)])
    assert mesa.__version__ == "3.5.5" and isinstance(model, mesa.Model)
    collector = SimulationDataCollector("normal")
    model.initialize()
    batch = collector.capture(model)
    assert [(rec.start, rec.end, rec.phase) for rec in batch.intervals] == [(0, 1, "main")]
    assert batch.intervals[0].snapshot.seats[0].state is SeatState.OCCUPIED
    assert [event.kind for event in batch.events] == ["arrived", "seated"]
    assert batch.intervals[0].selection.assignments[0].student_id == 0
    model.advance_one_minute()
    batch = collector.capture(model)
    assert [rec.start for rec in batch.intervals] == [1]
    assert [event.kind for event in batch.events] == ["released", "completed"]
    assert batch.exits[0].reason is ExitReason.COMPLETED


def test_initial_snapshot_is_separate_and_optional():
    model = make([Arrival(0, 0, 1, 3)])
    collector = SimulationDataCollector("initial")
    initial = collector.capture_initial(model)
    assert initial.minute == 0 and initial.seats[0].is_available
    assert initial.students == initial.queue == ()
    assert collector.capture(model).intervals == ()
    model.initialize()
    assert collector.capture_initial(model) == initial
    with pytest.raises(ValueError, match="初始化前"):
        SimulationDataCollector("late").capture_initial(model)
    finish(model)
    data = collector.finalize(model)
    assert data.initial_snapshot == initial
    assert [r.start for r in data.intervals] == [0, 1]
    assert data.intervals[0].snapshot.seats[0].state is SeatState.OCCUPIED


def test_cutoff_and_clearance_events_preserve_model_phase():
    collector = SimulationDataCollector("cutoff")
    # A 持座至 T，B 也恰在 T 达到等待期限。
    model = make([Arrival("A", 0, 2, 4), Arrival("B", 1, 1, 1)], T=2)
    model.initialize()
    finish(model)
    data = collector.finalize(model)
    assert data.main_snapshot.minute == 2
    assert data.main_snapshot.seats[0].is_available
    assert data.main_snapshot.queue[0].student_id == "B"
    assert data.main_snapshot.students[0].state is StudentState.WAITING
    assert [(e.minute, e.phase, e.reason) for e in data.exits] == [
        (2, "main", ExitReason.COMPLETED), (2, "clearance", ExitReason.ABANDONED),
    ]
    assert [(e.kind, e.phase) for e in data.events if e.minute == 2] == [
        ("released", "main"), ("completed", "main"), ("abandoned", "clearance"),
    ]
    assert len(data.intervals) == 2 and data.clearance_minutes == 0


def test_clearance_interval_and_termination_are_separate():
    model = make([Arrival(0, 0, 2, 4)], T=1)
    collector = SimulationDataCollector("clearance")
    model.initialize()
    collector.capture(model)
    model.advance_one_minute()
    batch = collector.capture(model)
    assert batch.main_snapshot.minute == 1 and batch.final_snapshot is None
    assert [(r.start, r.end, r.phase) for r in batch.intervals] == [(1, 2, "clearance")]
    model.advance_one_minute()
    batch = collector.capture(model)
    assert batch.intervals == () and batch.final_snapshot.minute == 2
    assert batch.exits[0].phase == "clearance"
    assert collector.finalize(model).clearance_minutes == 1


def test_all_same_minute_exits_and_idempotent_reads():
    model = make([Arrival(sid, 0, 1, 4) for sid in (0, 1, "1")], columns=3)
    collector = SimulationDataCollector("same-minute")
    model.initialize()
    collector.capture(model)
    model.advance_one_minute()
    batch = collector.capture(model)
    assert len(batch.exits) == 3 and {e.student.student_id for e in batch.exits} == {0, 1, "1"}
    assert all(e.minute == 1 for e in batch.exits)
    assert len(batch.events) == 6 and not model.agents
    assert collector.capture(model) == CaptureBatch((), (), (), None, None)
    finish(model)
    data = collector.finalize(model)
    assert data.exits == batch.exits and collector.finalize(model) == data
    assert not collector.capture(model).exits


@pytest.mark.parametrize("capture_before_exit", [False, True])
def test_reject_duplicate_exit_without_advancing_any_cursor(capture_before_exit):
    model = make([Arrival(0, 0, 1, 4)])
    collector = SimulationDataCollector("duplicate")
    model.initialize()
    model.advance_one_minute()
    if capture_before_exit:
        collector.capture(model)
    original = model.published_minutes()[-1]
    # 在发布日志中注入重复记录，模拟错误的发布者。
    model._minute_commits.append(
        replace(original, minute=original.minute + 1, events=(), interval=None)
    )
    with pytest.raises(ValueError, match="退出记录重复"):
        collector.capture(model)
    model._minute_commits.pop()
    batch = collector.capture(model)
    assert len(batch.events) == (0 if capture_before_exit else 4)
    assert len(batch.exits) == (0 if capture_before_exit else 1)
    finish(model)
    assert len(collector.finalize(model).exits) == 1


def test_failed_minute_excludes_staged_exit_and_events(monkeypatch):
    model = make([Arrival(0, 0, 1, 4)], T=1)
    collector = SimulationDataCollector("failure")
    model.initialize()
    committed = collector.capture(model)

    def fail():
        assert len(model._minute_exits) == 1
        assert [event.kind for event in model._minute_events] == ["released", "completed"]
        raise RuntimeError("injected stage 8")

    monkeypatch.setattr(model, "check_consistency", fail)
    with pytest.raises(RuntimeError, match="injected stage 8"):
        model.advance_one_minute()
    data = collector.finalize(model)
    assert data.stop_reason == "failed" and data.failure.stage == 8
    assert data.main_snapshot.minute == 1 and data.final_snapshot is None
    assert data.intervals == committed.intervals and data.events == committed.events
    assert not data.exits


def test_past_capture_is_independent_of_live_model():
    model = make([Arrival(0, 0, 1, 4)])
    collector = SimulationDataCollector("immutable")
    model.initialize()
    snapshot = collector.capture(model).intervals[0].snapshot
    finish(model)
    data = collector.finalize(model)
    assert not model.agents and model.room.get_seat(0).is_available
    assert snapshot.seats[0].state is SeatState.OCCUPIED
    assert snapshot.students[0].remaining_study_time == 1
    assert data.exits[0].student.remaining_study_time == 0
    with pytest.raises(FrozenInstanceError):
        snapshot.students[0].remaining_study_time = 7
    model.events.clear()
    model.intervals.clear()
    model.exits.clear()
    assert len(data.intervals) == 2 and len(data.events) == 4 and len(data.exits) == 1
    assert (tuple(model.intervals), tuple(model.events), tuple(model.exits)) == (
        data.intervals, data.events, data.exits,
    )


def test_empty_arrivals():
    model = make()
    model.initialize()
    finish(model)
    data = SimulationDataCollector("empty").finalize(model)
    assert len(data.intervals) == model.T and data.clearance_minutes == 0
    assert data.exits == data.events == ()
    assert all(not row.snapshot.students and not row.snapshot.queue for row in data.intervals)


def test_clearance_limit_keeps_unfinished_state():
    model = make([Arrival(0, 0, 4, 5), Arrival(1, 0, 4, 5)], T=1, L=1)
    model.initialize()
    finish(model)
    data = SimulationDataCollector("limit").finalize(model)
    assert data.stop_reason == "clearance_limit" and data.clearance_minutes is None
    assert data.final_snapshot.minute == 2 and len(data.final_snapshot.students) == 2
    assert data.main_snapshot.queue == data.final_snapshot.queue and not data.exits


def test_incremental_and_end_only_same_config_produce_equal_snapshots():
    arrivals = [Arrival(i, i // 3, 2, 6) for i in range(6)]
    datasets = []
    for incremental in (True, False):
        model = make(arrivals, columns=2)
        collector = SimulationDataCollector("replay-fixture")
        collector.capture_initial(model)
        model.initialize()
        while model.running:
            if incremental:
                collector.capture(model)
            model.advance_one_minute()
        datasets.append(collector.finalize(model))
    assert datasets[0] == datasets[1]


def test_reject_other_model_and_premature_finalization():
    model = make()
    collector = SimulationDataCollector("bound")
    collector.capture_initial(model)
    with pytest.raises(ValueError, match="其他模型"):
        collector.capture(make())
    with pytest.raises(ValueError, match="终止后"):
        collector.finalize(model)
    model.initialize()
    collector.capture(model)
    model._minute_commits.pop()
    with pytest.raises(ValueError, match="发布记录被改动"):
        collector.capture(model)
