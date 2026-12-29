"""在分钟准备和发布边界注入故障。"""

from dataclasses import FrozenInstanceError

import pytest

from seat_sim.analysis.collector import CaptureBatch, SimulationDataCollector
from seat_sim.simulation import model as scheduler
from seat_sim.simulation.model import Arrival, StudyRoomModel


def make(T=3, L=1):
    arrivals = [Arrival("A", 0, 1, 5), Arrival("B", 0, 2, 5), Arrival("C", 0, 2, 5)]
    return StudyRoomModel(
        scenario_id="atomicity-test", seed=21, rows=1, columns=3, T=T, L=L,
        arrivals=arrivals,
    )


@pytest.mark.parametrize("location", ["exit_preparation", "interval_preparation", "append"])
def test_publication_failure_keeps_entire_previous_prefix(monkeypatch, location):
    model = make()
    collector = SimulationDataCollector("fault")
    model.initialize()
    assert collector.capture(model).intervals[0].start == 0
    model.advance_one_minute()
    previous = model.published_minutes()
    expected = (model.events, model.exits, model.intervals)
    assert [e.student.student_id for e in expected[1]] == ["A"]
    original_check = model.check_consistency
    original_tuple = tuple
    injections = []

    def check_publication_point():
        assert model.published_minutes() == previous
        assert (model.events, model.exits, model.intervals) == expected
        batch = collector.capture(model)
        assert [r.start for r in batch.intervals] == [1]
        assert [e.student.student_id for e in batch.exits] == ["A"]
        assert [e.kind for e in batch.events] == ["released", "completed"]
        injections.append(location)
        raise RuntimeError("injected publication fault")

    if location == "exit_preparation":
        # 校验阶段成功退出后，事件冻结成功，冻结退出记录时抛错。
        prepared_events = []

        def freeze(records):
            if records is model._minute_events:
                prepared_events.extend(original_tuple(records))
            if records is model._minute_exits:
                assert len(prepared_events) == 4 and len(records) == 2
                check_publication_point()
            return original_tuple(records)

        def check_then_inject():
            original_check()
            monkeypatch.setattr(scheduler, "tuple", freeze, raising=False)

        monkeypatch.setattr(model, "check_consistency", check_then_inject)
    elif location == "interval_preparation":
        def fail_interval(*args):
            assert len(model._minute_events) == 4 and len(model._minute_exits) == 2
            check_publication_point()

        monkeypatch.setattr(scheduler, "MinuteRecord", fail_interval)
    else:
        class FailingLog(list):
            def append(self, commit):
                assert commit.minute == commit.interval.start == 2
                assert len(commit.events) == 4 and len(commit.exits) == 2
                check_publication_point()

        monkeypatch.setattr(model, "_minute_commits", FailingLog(previous))

    with pytest.raises(RuntimeError, match="injected publication fault"):
        model.advance_one_minute()
    assert injections == [location]
    assert model.failure.minute == 2 and model.failure.stage == 8
    assert model.published_minutes() == previous
    assert collector.capture(model) == CaptureBatch((), (), (), None, None)
    result = collector.finalize(model)
    assert result.stop_reason == "failed"
    assert (result.events, result.exits, result.intervals) == tuple(map(tuple, expected))


def test_failed_cutoff_commit_keeps_main_snapshot_without_publishing_terminal_state(monkeypatch):
    model = make(T=2, L=0)
    collector = SimulationDataCollector("terminal-fault")
    model.initialize()
    model.advance_one_minute()
    previous = model.published_minutes()

    class FailingLog(list):
        def append(self, commit):
            assert commit.interval is None
            assert commit.final_snapshot.minute == 2 and commit.stop_reason == "cleared"
            assert len(commit.exits) == 2 and len(commit.events) == 4
            assert model.final_snapshot is None
            raise OSError("terminal publication fault")

    monkeypatch.setattr(model, "_minute_commits", FailingLog(previous))
    with pytest.raises(OSError, match="terminal publication fault"):
        model.advance_one_minute()
    result = collector.finalize(model)
    assert model.published_minutes() == previous
    assert result.main_snapshot.minute == 2
    assert result.final_snapshot is result.clearance_minutes is None
    assert result.stop_reason == "failed" and len(result.exits) == 1


def test_successful_commits_retain_multi_exit_and_legacy_projections():
    model = make(T=2, L=0)
    incremental = SimulationDataCollector("complete")
    model.initialize()
    while model.running:
        incremental.capture(model)
        model.advance_one_minute()
    result = incremental.finalize(model)
    assert result == SimulationDataCollector("complete").finalize(model)
    first, second, terminal = model.published_minutes()
    assert first.interval.start == 0 and second.interval.start == 1
    assert terminal.minute == 2 and terminal.interval is None
    assert [row.student.student_id for row in terminal.exits] == ["B", "C"]
    assert all(row.phase == "main" for row in terminal.exits)
    assert tuple(model.intervals) == result.intervals
    assert tuple(model.exits) == result.exits and tuple(model.events) == result.events
    assert model.final_snapshot == result.final_snapshot and result.clearance_minutes == 0
    with pytest.raises(FrozenInstanceError):
        terminal.events = ()
