"""从已发布的冻结记录复算单次运行指标。"""

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

from ..simulation.model import Failure, MinuteRecord, Phase, Snapshot
from ..simulation.reservation import ReservationState
from ..simulation.seat import Identifier, SeatState
from ..simulation.student import ExitReason, StudentState, WaitOutcome, WaitRecord
from .collector import RunData


class RunStatus(StrEnum):
    SUCCESS = "SUCCESS"
    INCOMPLETE = "INCOMPLETE"
    FAILED = "FAILED"


type Number = int | float


@dataclass(frozen=True, slots=True)
class MetricValue:
    name: str
    value: Number | None
    numerator: Number | None
    denominator: Number | None
    sample_count: int | None
    unit: str
    availability_reason: str | None = None


@dataclass(frozen=True, slots=True)
class WaitGroup:
    name: str
    outcome: str
    episode_kind: str
    window: str
    student_count: int
    segment_count: int
    duration: MetricValue
    additional_duration: MetricValue | None = None
    origin: str = "all"


@dataclass(frozen=True, slots=True)
class PhaseMetrics:
    phase: Phase
    interval_count: int
    metrics: tuple[MetricValue, ...]
    waiting: tuple[WaitGroup, ...]
    availability_reason: str | None = None


@dataclass(frozen=True, slots=True)
class ClearanceMetrics:
    phase_metrics: PhaseMetrics | None
    completed: bool
    observed_minutes: int
    evacuation_minutes: int | None
    completed_students: int
    abandoned_students: int
    remaining_active: int | None
    remaining_queue: int | None
    incomplete_reason: str | None


@dataclass(frozen=True, slots=True)
class TimingInput:
    total_ns: int | None = None
    main_ns: int | None = None
    clearance_ns: int | None = None
    scope: str = "model_dispatch"
    error: str | None = None

    def __post_init__(self) -> None:
        for reading in (self.total_ns, self.main_ns, self.clearance_ns):
            if reading is not None and (type(reading) is not int or reading < 0):
                raise ValueError("计时值必须为非负整数纳秒")


@dataclass(frozen=True, slots=True)
class TimingMetrics:
    total_seconds: float | None
    main_seconds: float | None
    clearance_seconds: float | None
    scope: str
    error: str | None


@dataclass(frozen=True, slots=True)
class MetricsResult:
    run_id: str
    definition_version: str
    status: RunStatus
    main: PhaseMetrics | None
    clearance: ClearanceMetrics
    run: tuple[MetricValue, ...]
    failure: Failure | None
    timing: TimingMetrics
    main_observed_intervals: int
    main_observed_arrivals: int
    main_observed_exits: int

    @property
    def eligible_for_strategy_summary(self) -> bool:
        return self.status is RunStatus.SUCCESS


def _run_status(data: RunData) -> tuple[RunStatus, bool]:
    """T 的快照可以在失败分钟留下，主观察窗还需要该分钟成功发布。"""
    T = data.main_minutes
    if T <= 0 or data.capacity <= 0 or data.clearance_limit < 0:
        raise ValueError("无效的窗口、容量或清场上限")
    if not 0 <= data.minute <= T + data.clearance_limit or len(data.intervals) != data.minute:
        raise ValueError("区间数量与运行边界不一致")
    for minute, record in enumerate(data.intervals):
        phase = "main" if minute < T else "clearance"
        if (record.start, record.end, record.phase, record.snapshot.minute) != (
            minute, minute + 1, phase, minute
        ):
            raise ValueError(f"分钟 {minute} 的区间或阶段不连续")
    if data.main_snapshot is not None and (
        data.main_snapshot.minute != T or data.minute < T
    ):
        raise ValueError("主窗口快照时刻不正确")
    main_complete = data.main_snapshot is not None and (
        data.failure is None or data.failure.minute > T
    )

    if data.failure is not None:
        if (
            data.stop_reason != "failed" or data.failure.minute != data.minute
            or data.final_snapshot is not None or data.clearance_minutes is not None
            or (data.minute > T and not main_complete)
        ):
            raise ValueError("失败记录与运行终止状态不一致")
        return RunStatus.FAILED, main_complete

    reason = data.stop_reason
    end = data.final_snapshot
    if reason not in ("cleared", "clearance_limit") or end is None or end.minute != data.minute:
        raise ValueError("运行缺少合法的终止状态或终态快照")
    if reason == "cleared":
        if not main_complete or end.students or end.queue or data.clearance_minutes != data.minute - T:
            raise ValueError("清场完成与窗口或终态记录不一致")
        return RunStatus.SUCCESS, True
    if (
        not main_complete or data.minute != T + data.clearance_limit
        or not (end.students or end.queue) or data.clearance_minutes is not None
    ):
        raise ValueError("清场保护停止与窗口或终态记录不一致")
    return RunStatus.INCOMPLETE, True


def _ratio(name: str, numerator: int, denominator: int, unit: str) -> MetricValue:
    if denominator == 0:
        return MetricValue(name, None, numerator, 0, 0, unit, "no_samples")
    return MetricValue(name, numerator / denominator, numerator, denominator, denominator, unit)


def _count(name: str, value: int, unit: str, samples: int | None = None) -> MetricValue:
    return MetricValue(name, value, value, None, samples, unit)


def _validate_snapshot(snapshot: Snapshot, capacity: int) -> None:
    students = {student.student_id: student for student in snapshot.students}
    if len(students) != len(snapshot.students) or len(snapshot.seats) != capacity:
        raise ValueError(f"快照 {snapshot.minute} 的学生编号或容量不一致")
    if len({seat.seat_id for seat in snapshot.seats}) != capacity:
        raise ValueError(f"快照 {snapshot.minute} 的座位编号重复")
    locks = getattr(snapshot, "locks", ())
    reserved = {r.seat_id: r.intent.student_id for r in locks}
    if (len(reserved) != len(locks) or len(set(reserved.values())) != len(locks)
            or not len(locks) <= getattr(snapshot, "max_locks", 0) <= capacity
            or any(r.state is not ReservationState.LOCKED or not r.minute <= snapshot.minute <= r.deadline
                   for r in locks)):
        raise ValueError("预约快照锁额、归属或期限错误")
    owners = {}
    for seat in snapshot.seats:
        if seat.state is SeatState.FREE:
            if seat.student_id is not None:
                raise ValueError("空闲座位存在归属")
            continue
        if seat.state is SeatState.RESERVED:
            if seat.student_id in students or reserved.pop(seat.seat_id, None) != seat.student_id:
                raise ValueError("预约座位与预约记录不一致")
            continue
        expected = {SeatState.OCCUPIED: StudentState.LEARNING, SeatState.HELD: StudentState.AWAY}
        student = students.get(seat.student_id)
        if (
            seat.state not in expected or student is None or student.state is not expected[seat.state]
            or student.seat_id != seat.seat_id or student.student_id in owners
        ):
            raise ValueError(f"快照 {snapshot.minute} 的座位归属不一致")
        owners[student.student_id] = seat.seat_id
    if reserved:
        raise ValueError("存在没有实际锁座的预约")
    queue = {entry.student_id: entry for entry in snapshot.queue}
    waiting = {s.student_id for s in students.values() if s.state is StudentState.WAITING}
    if len(queue) != len(snapshot.queue) or set(queue) != waiting:
        raise ValueError(f"快照 {snapshot.minute} 的队列与等待学生不一致")
    for student in students.values():
        sid = student.student_id
        if sid in waiting:
            if student.seat_id is not None or student.wait_start_time != queue[sid].enqueue_time:
                raise ValueError("等待学生的座位或等待起点不一致")
        elif student.state is StudentState.AWAY and student.seat_id is None:
            # P1 到期只收回座权。T 的步骤 1 快照也可能恰好处于返回边界。
            if (student.away_start_time is None or student.return_time is None
                    or not student.away_start_time <= snapshot.minute <= student.return_time
                    or student.wait_start_time is not None):
                raise ValueError("失座暂离学生的时间或等待状态不一致")
        elif sid not in owners:
            raise ValueError("活动学生缺少对应座位")


def _interval_metrics(records: tuple[MinuteRecord, ...], capacity: int) -> tuple[MetricValue, ...]:
    n = len(records)
    counts: Counter[SeatState] = Counter()
    waiting = peak = congested = events = failures = rounds = 0
    for record in records:
        _validate_snapshot(record.snapshot, capacity)
        counts.update(seat.state for seat in record.snapshot.seats)
        q = len(record.snapshot.queue)
        waiting += q
        peak = max(peak, q)
        congested += q > 0
        selection = record.selection
        if selection is not None:
            groups = Counter(intent.seat_id for intent in selection.intents)
            if (
                len({i.student_id for i in selection.intents}) != len(selection.intents)
                or selection.conflict_events != sum(k > 1 for k in groups.values())
                or selection.conflict_failures != sum(k - 1 for k in groups.values())
            ):
                raise ValueError(f"分钟 {record.start} 的选座竞争计数不一致")
            rounds += 1
            events += selection.conflict_events
            failures += selection.conflict_failures
    free = counts[SeatState.FREE]
    occupied = counts[SeatState.OCCUPIED]
    held = counts[SeatState.HELD]
    reserved = counts[SeatState.RESERVED]
    available = capacity * n
    return (
        _ratio("utilization_rate", occupied, available, "ratio"),
        _ratio("occupancy_rate", occupied + held + reserved, available, "ratio"),
        _ratio("held_idle_rate", held, available, "ratio"),
        _ratio("reserved_idle_rate", reserved, available, "ratio"),
        _count("free_seat_minutes", free, "seat_minutes", n),
        _count("learning_seat_minutes", occupied, "seat_minutes", n),
        _count("held_seat_minutes", held, "seat_minutes", n),
        _count("reserved_seat_minutes", reserved, "seat_minutes", n),
        _ratio("mean_queue_length", waiting, n, "students"),
        MetricValue("max_queue_length", peak if n else None, None, None, n, "students",
                    None if n else "no_samples"),
        _ratio("congestion_rate", congested, n, "ratio"),
        _count("conflict_events", events, "events", rounds),
        _count("conflict_failures", failures, "attempts", rounds),
    )


@dataclass(frozen=True, slots=True)
class _Wait:
    student_id: Identifier
    episode: int
    start: int
    end: int
    outcome: str
    window: str

    @property
    def key(self) -> tuple[Identifier, int]:
        return self.student_id, self.episode


def _wait_facts(data: RunData, snapshots: tuple[Snapshot, ...]) -> tuple[_Wait, ...]:
    histories: dict[tuple[Identifier, int], WaitRecord] = {}
    sources = [record.snapshot.students for record in data.intervals]
    sources.extend(snapshot.students for snapshot in snapshots)
    sources.extend((record.student,) for record in data.exits)
    for students in sources:
        for student in students:
            for record in student.wait_history:
                if record.episode == 1 and record.start_time != student.arrival_time:
                    raise ValueError("首次等待段起点与到达时刻不一致")
                key = student.student_id, record.episode
                if record != histories.setdefault(key, record):
                    raise ValueError(f"等待段 {key!r} 有冲突的历史记录")
    events = {}
    for event in data.events:
        if event.kind in ("seated", "abandoned"):
            key = event.student_id, event.minute, event.kind
            if key in events:
                raise ValueError(f"等待结束事件重复 {key!r}")
            events[key] = event.phase
    facts = []
    for (sid, episode), record in histories.items():
        kind = "seated" if record.outcome is WaitOutcome.SEATED else "abandoned"
        window = events.pop((sid, record.end_time, kind), None)
        if window is None:
            raise ValueError(f"等待段 {(sid, episode)!r} 缺少唯一的结束事件")
        facts.append(_Wait(sid, episode, record.start_time, record.end_time, kind, window))
    if events:
        raise ValueError("等待结束事件缺少对应的等待段")
    return tuple(facts)


def _censored(snapshot: Snapshot | None, window: str) -> tuple[_Wait, ...]:
    if snapshot is None:
        return ()
    students = {student.student_id: student for student in snapshot.students}
    return tuple(
        _Wait(entry.student_id, len(students[entry.student_id].wait_history) + 1,
              entry.enqueue_time, snapshot.minute, "censored", window)
        for entry in snapshot.queue
    )


def _waiting_groups(facts: tuple[_Wait, ...], phase: Phase, T: int) -> tuple[WaitGroup, ...]:
    groups = []

    def record_group(name, outcome, episode_kind, samples, origin="all"):
        duration = _ratio(name, sum(w.end - w.start for w in samples), len(samples), "minutes")
        additional = None
        if phase == "clearance":
            additional = _ratio(
                f"{name}_clearance_part", sum(w.end - max(w.start, T) for w in samples),
                len(samples), "minutes",
            )
        groups.append(WaitGroup(
            name, outcome, episode_kind, phase, len({w.student_id for w in samples}),
            len(samples), duration, additional, origin,
        ))

    for outcome in ("seated", "abandoned", "censored"):
        for first in (True, False):
            episode_kind = "first" if first else "repeat"
            samples = [w for w in facts if w.outcome == outcome and (w.episode == 1) == first]
            if len({w.key for w in samples}) != len(samples):
                raise ValueError("等待分组内存在重复段")
            name = f"{episode_kind}_{outcome}_mean_wait"
            record_group(name, outcome, episode_kind, samples)
            if phase == "clearance":
                # 汇总组与起点分组是两种视图，调用方不能相加。
                for origin, cross in (("cross_boundary", True), ("clearance_only", False)):
                    record_group(f"{name}_{origin}", outcome, episode_kind,
                                 [w for w in samples if (w.start < T) == cross], origin)
    return tuple(groups)


def _validate_events_and_exits(data: RunData) -> tuple[set[Identifier], dict[Phase, Counter]]:
    T = data.main_minutes
    arrivals = set()
    for event in data.events:
        expected = "main" if event.minute < T or (
            event.minute == T and event.kind in ("completed", "released")
        ) else "clearance"
        if (
            event.phase != expected or not 0 <= event.minute <= data.minute
            or (data.failure is not None and event.minute >= data.failure.minute)
        ):
            raise ValueError("事件分钟或阶段不一致")
        if event.kind == "arrived":
            if event.phase != "main" or event.student_id in arrivals:
                raise ValueError("到达事件重复或落在清场")
            arrivals.add(event.student_id)
    counts: dict[Phase, Counter] = {"main": Counter(), "clearance": Counter()}
    seen = set()
    terminal_events = Counter(
        (event.student_id, event.minute, event.phase, event.kind)
        for event in data.events if event.kind in ("completed", "abandoned")
    )
    for record in data.exits:
        sid = record.student.student_id
        kind = "completed" if record.reason is ExitReason.COMPLETED else "abandoned"
        key = sid, record.minute, record.phase, kind
        if (
            sid in seen or sid not in arrivals or terminal_events.pop(key, 0) != 1
            or record.student.state is not StudentState.EXITED
        ):
            raise ValueError("退出记录重复或与已发布的到达及结局事件不一致")
        seen.add(sid)
        counts[record.phase][kind] += 1
    if terminal_events:
        raise ValueError("退出事件缺少对应归档")
    for snapshot in data.main_snapshot, data.final_snapshot:
        if snapshot is None or (snapshot is data.main_snapshot and data.failure and data.failure.minute <= T):
            continue
        _validate_snapshot(snapshot, data.capacity)
        departed = {
            r.student.student_id for r in data.exits
            if snapshot is data.final_snapshot or r.phase == "main"
        }
        if {student.student_id for student in snapshot.students} != arrivals - departed:
            raise ValueError("边界活动学生与到达和退出记录不守恒")
    return arrivals, counts


def _outcome_metrics(counts: Counter, facts: tuple[_Wait, ...], arrivals: int,
                     lost: set[Identifier]) -> tuple[MetricValue, ...]:
    completed, abandoned = counts["completed"], counts["abandoned"]
    return (
        _count("completed_students", completed, "students"),
        _count("abandoned_students", abandoned, "students"),
        _count("exited_students", completed + abandoned, "students"),
        _ratio("student_abandonment_rate", abandoned, arrivals, "student_ratio"),
        _ratio("wait_segment_abandonment_rate", sum(w.outcome == "abandoned" for w in facts),
               len(facts), "segment_ratio"),
        _count("hold_expired_students", len(lost), "students"),
    )


def _timing_metrics(timing: TimingInput | None) -> TimingMetrics:
    def seconds(ns: int | None) -> float | None:
        return None if ns is None else ns / 1_000_000_000

    timing = timing if timing is not None else TimingInput()
    return TimingMetrics(seconds(timing.total_ns), seconds(timing.main_ns),
                         seconds(timing.clearance_ns), timing.scope, timing.error)


def _boundary_metrics(snapshot: Snapshot) -> tuple[MetricValue, ...]:
    counts = Counter(student.state for student in snapshot.students)
    return (
        _count("unfinished_students", len(snapshot.students), "students"),
        _count("remaining_queue", len(snapshot.queue), "students"),
        _count("remaining_waiting", counts[StudentState.WAITING], "students"),
        _count("remaining_learning", counts[StudentState.LEARNING], "students"),
        _count("remaining_away", counts[StudentState.AWAY], "students"),
        _count("remaining_away_without_seat", snapshot.away_without_seat_count, "students"),
    )


RESERVATION_EVENTS = (
    "reservation_requested", "reservation_locked", "reservation_checked_in",
    "reservation_expired", "reservation_cancelled_at_t", "reservation_late",
    "reservation_potential_absent", "reservation_rejected_conflict",
    "reservation_rejected_capacity", "reservation_rejected_no_seat",
)


def _reservation_counts(data, phase=None):
    # 潜在未到按已申请者记录，可能被拒绝。自然到期与实际迟到为两个独立事件。
    counts = Counter(e.kind for e in data.events if phase is None or e.phase == phase)
    return tuple(_count(name, counts[name], "events") for name in RESERVATION_EVENTS)


def compute_metrics(run_data: RunData, *, timing: TimingInput | None = None) -> MetricsResult:
    """确定性地复算窗口与清场指标，失败数据不具备正式策略汇总资格。"""
    data = run_data
    status, main_complete = _run_status(data)
    T = data.main_minutes
    main_records, clearance_records = data.intervals[:T], data.intervals[T:]
    arrivals, counts = _validate_events_and_exits(data)
    # 同一人可多次失座，按各自观察范围去重；同刻失座并返回也算一次失座经历。
    lost = {"main": set(), "clearance": set()}
    for event in data.events:
        if event.kind == "hold_expired":
            if event.student_id not in arrivals:
                raise ValueError("失座事件缺少到达记录")
            lost[event.phase].add(event.student_id)
    boundary = data.main_snapshot if main_complete else None
    final = data.final_snapshot
    snapshots = tuple(s for s in (boundary, final) if s is not None)
    facts = _wait_facts(data, snapshots)
    main_closed = tuple(w for w in facts if w.window == "main")
    clearance_closed = tuple(w for w in facts if w.window == "clearance")
    main_interval_metrics = _interval_metrics(main_records, data.capacity)
    main = None
    if main_complete:
        censored = _censored(boundary, "main")
        # 同一跨界段在主窗只取截尾视图一次，清场关闭记录仍可独立统计。
        observed = {w.key: w for w in facts}
        observed.update((w.key, w) for w in censored)
        person_minutes = sum(max(0, min(w.end, T) - w.start) for w in observed.values())
        if person_minutes != sum(len(r.snapshot.queue) for r in main_records):
            raise ValueError("主窗口等待时长与队列人分钟不守恒")
        groups = _waiting_groups(main_closed + censored, "main", T)
        first = groups[0].duration
        main = PhaseMetrics(
            "main", T, main_interval_metrics
            + _outcome_metrics(counts["main"], main_closed, len(arrivals), lost["main"])
            + (MetricValue("average_waiting_time", first.value, first.numerator,
                           first.denominator, first.sample_count, first.unit, first.availability_reason),)
            + _reservation_counts(data, "main") + _boundary_metrics(boundary),
            groups,
        )

    cleared = status is RunStatus.SUCCESS
    failure_reason = data.failure.message if data.failure else data.stop_reason
    clearance_phase = None
    if main_complete:
        groups = _waiting_groups(clearance_closed + _censored(final, "final"), "clearance", T)
        clearance_phase = PhaseMetrics(
            "clearance", len(clearance_records), _interval_metrics(clearance_records, data.capacity)
            + _outcome_metrics(counts["clearance"], clearance_closed, len(arrivals), lost["clearance"])
            + _reservation_counts(data, "clearance")
            + (_boundary_metrics(final) if final is not None else ()),
            groups, None if cleared else "partial_clearance",
        )
    clearance = ClearanceMetrics(
        clearance_phase, cleared, len(clearance_records), data.clearance_minutes if cleared else None,
        counts["clearance"]["completed"], counts["clearance"]["abandoned"],
        len(final.students) if final is not None else None,
        len(final.queue) if final is not None else None, None if cleared else failure_reason,
    )
    run = _outcome_metrics(counts["main"] + counts["clearance"], facts, len(arrivals),
                           lost["main"] | lost["clearance"]) if main_complete else ()
    if main_complete:
        run += _reservation_counts(data)
    return MetricsResult(
        data.run_id, "V1.2", status, main, clearance, run, data.failure, _timing_metrics(timing),
        len(main_records), len(arrivals), sum(counts["main"].values()),
    )
