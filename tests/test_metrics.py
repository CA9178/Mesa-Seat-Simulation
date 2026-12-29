"""以冻结 RunData 和真实 P0 模型检验统计口径。"""

from dataclasses import FrozenInstanceError, replace
from random import Random
from unittest.mock import patch

import pytest

from seat_sim.analysis.collector import SimulationDataCollector
from seat_sim.analysis.metrics import MetricValue, RunStatus, compute_metrics, _run_status
from seat_sim.experiments.timing import DispatchTimer
from seat_sim.simulation.model import Arrival, Event, ExitRecord, MinuteRecord, Snapshot, StudentSnapshot, StudyRoomModel
from seat_sim.simulation.queue import QueueEntry
from seat_sim.simulation.seat import Seat
from seat_sim.simulation.student import ExitReason, StudentState, WaitOutcome, WaitRecord


def make(arrivals=(), **options):
    settings = dict(scenario_id="metrics-fixture", seed=17, rows=1, columns=1, T=2, L=3)
    settings.update(options)
    return StudyRoomModel(arrivals=arrivals, **settings)


def run(model, *, initial=False):
    collector = SimulationDataCollector("metrics-fixture")
    if initial:
        collector.capture_initial(model)
    model.initialize()
    while model.running:
        model.advance_one_minute()
    return collector.finalize(model)


def test_status_success_and_structure_validation():
    data = run(make())
    assert _run_status(data) == (RunStatus.SUCCESS, True)
    with pytest.raises(ValueError, match="区间数量"):
        _run_status(replace(data, intervals=data.intervals[:-1]))
    with pytest.raises(ValueError, match="清场完成"):
        _run_status(replace(data, clearance_minutes=5))


def test_status_clearance_limit():
    data = run(make([Arrival(0, 0, 9, 6)], L=1))
    assert _run_status(data) == (RunStatus.INCOMPLETE, True)


@pytest.mark.parametrize("fault_at", [1, 2, 3])
def test_failed_status_respects_atomic_T_boundary(monkeypatch, fault_at):
    model = make([Arrival(0, 0, 9, 9)], L=4)
    original = model.check_consistency

    def check():
        original()
        if model.minute == fault_at:
            raise RuntimeError("fixture fault")

    monkeypatch.setattr(model, "check_consistency", check)
    model.initialize()
    with pytest.raises(RuntimeError, match="fixture fault"):
        while model.running:
            model.advance_one_minute()
    data = SimulationDataCollector("metrics-fixture").finalize(model)
    assert (data.main_snapshot is not None) == (fault_at >= model.T)
    assert _run_status(data) == (RunStatus.FAILED, fault_at > model.T)
    result = compute_metrics(data)
    assert result.status is RunStatus.FAILED and result.failure == data.failure
    assert (result.main is not None) == (fault_at > model.T)
    assert result.clearance.evacuation_minutes is result.clearance.remaining_active is None
    assert not result.eligible_for_strategy_summary


def test_metric_value_is_frozen():
    value = MetricValue("test", None, 0, 0, 0, "minutes")
    with pytest.raises(FrozenInstanceError):
        value.value = 0


def metrics(section):
    return {metric.name: metric for metric in section.metrics}


def groups(section):
    return {group.name: group for group in section.waiting}


def assert_ratio(metric, numerator, denominator):
    assert (metric.numerator, metric.denominator, metric.sample_count) == (
        numerator, denominator, denominator
    )
    assert metric.value == (numerator / denominator if denominator else None)


def test_design_hand_calculation_with_real_model_and_collector():
    model = make(
        [Arrival("A", 0, 2, 4), Arrival("B", 0, 4, 5), Arrival("C", 0, 2, 2),
         Arrival("D", 1, 2, 6), Arrival("E", 3, 1, 6)],
        T=4, L=3, columns=2,
        departure_policy=lambda t, student, rng: 2 if t == 1 and student.student_id == "A" else None,
    )
    collector = SimulationDataCollector("hand-calculation")
    collector.capture_initial(model)
    with patch.object(Random, "shuffle", autospec=True), patch.object(
        model._selection_rng, "choice", side_effect=[0, 0, 1]
    ):
        model.initialize()
    while model.running:
        model.advance_one_minute()
    data = collector.finalize(model)
    original = replace(data)
    result = compute_metrics(data)
    assert compute_metrics(data) == result and data == original
    with pytest.raises(FrozenInstanceError):
        result.clearance.remaining_active = 20
    assert result.status is RunStatus.SUCCESS and result.eligible_for_strategy_summary
    assert result.main.interval_count == 4
    main = metrics(result.main)
    clearance = metrics(result.clearance.phase_metrics)
    for name, n, d in [
        ("utilization_rate", 7, 8), ("occupancy_rate", 8, 8), ("held_idle_rate", 1, 8),
        ("reserved_idle_rate", 0, 8), ("mean_queue_length", 5, 4), ("congestion_rate", 4, 4),
        ("average_waiting_time", 2, 3), ("student_abandonment_rate", 1, 5),
        ("wait_segment_abandonment_rate", 1, 4),
    ]:
        assert_ratio(main[name], n, d)
    assert [main[name].value for name in (
        "max_queue_length", "conflict_events", "conflict_failures", "completed_students",
        "unfinished_students", "remaining_queue"
    )] == [2, 1, 1, 2, 2, 1]
    waits = groups(result.main)
    assert_ratio(waits["first_abandoned_mean_wait"].duration, 2, 1)
    assert_ratio(waits["first_censored_mean_wait"].duration, 1, 1)
    assert_ratio(waits["repeat_seated_mean_wait"].duration, 0, 0)
    for name, n, d in [
        ("utilization_rate", 2, 2), ("occupancy_rate", 2, 2), ("congestion_rate", 0, 1),
        ("student_abandonment_rate", 0, 5), ("wait_segment_abandonment_rate", 0, 1),
    ]:
        assert_ratio(clearance[name], n, d)
    clear_wait = groups(result.clearance.phase_metrics)["first_seated_mean_wait"]
    assert_ratio(clear_wait.duration, 1, 1)
    assert_ratio(clear_wait.additional_duration, 0, 1)
    clear_groups = groups(result.clearance.phase_metrics)
    assert_ratio(clear_groups["first_seated_mean_wait_cross_boundary"].duration, 1, 1)
    assert_ratio(clear_groups["first_seated_mean_wait_clearance_only"].duration, 0, 0)
    assert (result.clearance.evacuation_minutes, result.clearance.completed_students,
            result.clearance.abandoned_students, result.clearance.remaining_active,
            result.clearance.remaining_queue) == (1, 2, 0, 0, 0)
    run_metrics = {m.name: m for m in result.run}
    assert_ratio(run_metrics["student_abandonment_rate"], 1, 5)
    assert_ratio(run_metrics["wait_segment_abandonment_rate"], 1, 5)


def test_empty_window_and_simultaneous_zero_wait_completions():
    empty = compute_metrics(run(make()))
    main = metrics(empty.main)
    for name in ("utilization_rate", "occupancy_rate", "congestion_rate"):
        assert_ratio(main[name], 0, 2)
    for name in ("average_waiting_time", "student_abandonment_rate", "wait_segment_abandonment_rate"):
        assert_ratio(main[name], 0, 0)
    assert main["conflict_events"].value == main["conflict_failures"].value == 0
    assert empty.clearance.evacuation_minutes == 0
    assert_ratio(metrics(empty.clearance.phase_metrics)["occupancy_rate"], 0, 0)

    full = compute_metrics(run(make([Arrival(0, 0, 1, 2), Arrival("0", 0, 1, 2)], T=1, columns=2)))
    assert_ratio(metrics(full.main)["average_waiting_time"], 0, 2)
    assert metrics(full.main)["completed_students"].value == 2
    assert full.clearance.completed_students == full.clearance.remaining_active == 0


def test_T_abandonment_with_no_clearance_interval():
    model = make([Arrival("A", 0, 1, 4), Arrival("B", 0, 1, 1)], T=1, L=0)
    with patch.object(Random, "shuffle", autospec=True):
        result = compute_metrics(run(model))
    assert_ratio(groups(result.main)["first_censored_mean_wait"].duration, 1, 1)
    assert_ratio(metrics(result.main)["wait_segment_abandonment_rate"], 0, 1)
    clear = metrics(result.clearance.phase_metrics)
    assert_ratio(clear["student_abandonment_rate"], 1, 2)
    assert_ratio(clear["wait_segment_abandonment_rate"], 1, 1)
    assert_ratio(clear["congestion_rate"], 0, 0)
    assert clear["max_queue_length"].value is None
    assert result.clearance.evacuation_minutes == 0 and result.clearance.abandoned_students == 1


def test_clearance_cap_preserves_open_wait_and_main():
    arrivals = [Arrival("A", 0, 7, 6), Arrival("B", 0, 1, 6)]
    with patch.object(Random, "shuffle", autospec=True):
        runs = [compute_metrics(run(make(arrivals, L=limit))) for limit in (0, 1)]
    assert runs[0].main == runs[1].main
    result = runs[1]
    assert result.status is RunStatus.INCOMPLETE and not result.eligible_for_strategy_summary
    clear = result.clearance
    assert not clear.completed and clear.evacuation_minutes is None
    assert (clear.observed_minutes, clear.remaining_active, clear.remaining_queue) == (1, 2, 1)
    assert_ratio(groups(result.main)["first_censored_mean_wait"].duration, 2, 1)
    assert_ratio(groups(clear.phase_metrics)["first_censored_mean_wait"].duration, 3, 1)
    assert_ratio(metrics(clear.phase_metrics)["wait_segment_abandonment_rate"], 0, 0)


def test_repeat_wait_distinguishes_segment_and_student_rates():
    # P0 没有再排队业务，这里只扩展冻结历史夹具来检验段号。
    with patch.object(Random, "shuffle", autospec=True):
        original = run(make([Arrival("A", 0, 4, 5), Arrival("B", 0, 2, 2)], T=3, L=1))
    record = next(record for record in original.exits if record.student.student_id == "B")
    history = (WaitRecord(1, 0, 0, WaitOutcome.SEATED),
               WaitRecord(2, 0, 2, WaitOutcome.ABANDONED))
    updated = replace(record, student=replace(record.student, wait_history=history))
    data = replace(original, exits=tuple(updated if r == record else r for r in original.exits),
                   events=original.events + (Event(0, "main", "seated", "B", 0),))
    result = compute_metrics(data)
    assert_ratio(metrics(result.main)["student_abandonment_rate"], 1, 2)
    assert_ratio(metrics(result.main)["wait_segment_abandonment_rate"], 1, 3)
    repeated = groups(result.main)["repeat_abandoned_mean_wait"]
    assert (repeated.student_count, repeated.segment_count) == (1, 1)
    assert_ratio(repeated.duration, 2, 1)


def test_abandonment_without_any_successful_seating():
    # 构造只含等待和放弃的指标夹具，避免引入新的 Model 选座策略。
    base = run(make(T=2, L=0))
    seat = Seat(0, 0, 0)
    student = StudentSnapshot(0, StudentState.WAITING, 0, 1, 1, None, 0, None, None, ())
    queue = (QueueEntry(0, 0, 1),)
    data = replace(
        base, intervals=(
            MinuteRecord("main", 0, 1, Snapshot(0, (seat,), (student,), queue), None),
            base.intervals[1],
        ),
        events=(Event(0, "main", "arrived", 0), Event(1, "main", "abandoned", 0)),
        exits=(ExitRecord(
            replace(student, state=StudentState.EXITED, wait_start_time=None,
                    wait_history=(WaitRecord(1, 0, 1, WaitOutcome.ABANDONED),)),
            None, 1, "main", ExitReason.ABANDONED,
        ),),
    )
    main = metrics(compute_metrics(data).main)
    assert_ratio(main["average_waiting_time"], 0, 0)
    assert_ratio(main["student_abandonment_rate"], 1, 1)
    assert_ratio(main["wait_segment_abandonment_rate"], 1, 1)


def test_multiple_competing_seats_and_corrupted_conflict_count():
    model = make([Arrival(i, 0, 1, 5) for i in range(5)], T=1, columns=5)
    with patch.object(model._selection_rng, "choice", side_effect=[0, 0, 0, 1, 1, 2, 3, 4]):
        model.initialize()
    model.advance_one_minute()
    data = SimulationDataCollector("metrics-fixture").finalize(model)
    result = metrics(compute_metrics(data).main)
    assert result["conflict_events"].value == 2
    assert result["conflict_failures"].value == 3
    first = data.intervals[0]
    broken = replace(first, selection=replace(first.selection, conflict_events=3))
    with pytest.raises(ValueError, match="竞争计数"):
        compute_metrics(replace(data, intervals=(broken,)))
    with pytest.raises(ValueError, match="缺少唯一的结束事件"):
        compute_metrics(replace(data, events=tuple(e for e in data.events if e.kind != "seated")))


def test_injected_timing_observes_only_dispatch_and_keeps_zero():
    model = make(T=1)
    clock = iter((25, 25, 30, 30))
    timer = DispatchTimer(lambda: next(clock))
    timer.measure(model.initialize)
    timer.measure(model.advance_one_minute)
    data = SimulationDataCollector("timed").finalize(model)
    result = compute_metrics(data, timing=timer.result())
    assert result.timing.total_seconds == 0
    assert result.timing.main_seconds is result.timing.clearance_seconds is None
    assert result.clearance.evacuation_minutes == 0
    assert compute_metrics(data).timing.total_seconds is None


def test_positive_timing_excludes_gaps_and_converts_nanoseconds():
    readings = iter((10, 500_000_010, 1_000_000_000, 1_750_000_000))
    timer = DispatchTimer(lambda: next(readings))
    assert timer.measure(lambda: "first") == "first"
    assert timer.measure(lambda: "second") == "second"
    assert compute_metrics(run(make()), timing=timer.result()).timing.total_seconds == 1.25


@pytest.mark.parametrize("bad_clock", [None, 99, "bad"])
def test_clock_fault_keeps_original_failure_or_success(monkeypatch, bad_clock):
    model = make(T=1)
    timer_values = iter((100, bad_clock))

    def clock():
        value = next(timer_values)
        if value is None:
            raise OSError("timing fixture")
        return value

    timer = DispatchTimer(clock)
    timer.measure(model.initialize)
    timer.measure(model.advance_one_minute)
    data = SimulationDataCollector("timed").finalize(model)
    result = compute_metrics(data, timing=timer.result())
    assert result.status is RunStatus.SUCCESS
    assert result.timing.total_seconds is None and result.timing.error

    model = make()
    values = iter((100, bad_clock))
    simultaneous = DispatchTimer(values.__next__)

    def fail():
        raise RuntimeError("simulation fixture")

    monkeypatch.setattr(model, "check_consistency", fail)
    with pytest.raises(RuntimeError, match="simulation fixture"):
        simultaneous.measure(model.initialize)
    data = SimulationDataCollector("timed-failure").finalize(model)
    result = compute_metrics(data, timing=simultaneous.result())
    assert result.status is RunStatus.FAILED and result.failure.message == "simulation fixture"
    assert result.timing.total_seconds is None and result.timing.error
