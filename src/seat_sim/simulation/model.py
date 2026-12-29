"""Mesa 3.5.5 的 P0 分钟调度与原始状态记录。"""

import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from random import Random
from types import MappingProxyType
from typing import Literal

from mesa import Model

from ..strategies.policy import ManagementPolicy
from ..strategies.selection import SelectionResult, select_seats
from .queue import QueueEntry, WaitingQueue
from ..strategies.reservation import decide_reservations
from .reservation import ReservationBook, ReservationRecord, ReservationState
from .room import Room
from .seat import Identifier, Seat, SeatState, _check_id
from .student import ExitReason, StudentAgent, StudentState, WaitRecord

type Phase = Literal["main", "clearance"]


@dataclass(frozen=True, slots=True)
class Arrival:
    student_id: Identifier
    arrival_time: int
    study_duration: int
    patience_minutes: int


@dataclass(frozen=True, slots=True)
class StudentSnapshot:
    student_id: Identifier
    state: StudentState
    arrival_time: int
    study_duration: int
    remaining_study_time: int
    seat_id: int | None
    wait_start_time: int | None
    away_start_time: int | None
    return_time: int | None
    wait_history: tuple[WaitRecord, ...]


@dataclass(frozen=True, slots=True)
class Snapshot:
    minute: int
    seats: tuple[Seat, ...]
    students: tuple[StudentSnapshot, ...]
    queue: tuple[QueueEntry, ...]

    @property
    def away_without_seat_count(self) -> int:
        return sum(s.state is StudentState.AWAY and s.seat_id is None for s in self.students)


@dataclass(frozen=True, slots=True)
class ReservationSnapshot(Snapshot):
    locks: tuple[ReservationRecord, ...]
    max_locks: int


@dataclass(frozen=True, slots=True)
class Event:
    minute: int
    phase: Phase
    kind: str
    student_id: Identifier
    seat_id: int | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class ReservationDecision(Event):
    """保留被拒绝者的裁决依据，不改变旧策略的事件结构。"""

    record: ReservationRecord


@dataclass(frozen=True, slots=True)
class ExitRecord:
    student: StudentSnapshot
    seat_id: int | None
    minute: int
    phase: Phase
    reason: ExitReason


@dataclass(frozen=True, slots=True)
class MinuteRecord:
    phase: Phase
    start: int
    end: int
    snapshot: Snapshot
    selection: SelectionResult | None


@dataclass(frozen=True, slots=True)
class MinuteCommit:
    """一个边界的完整发布单元，终止边界可以没有区间。"""

    minute: int
    events: tuple[Event, ...]
    exits: tuple[ExitRecord, ...]
    interval: MinuteRecord | None
    final_snapshot: Snapshot | None = None
    stop_reason: str | None = None
    clearance_minutes: int | None = None


@dataclass(frozen=True, slots=True)
class Failure:
    minute: int
    stage: int
    exception_type: str
    message: str


type DeparturePolicy = Callable[[int, StudentSnapshot, Random], int | None]
type Demand = Iterable[Arrival] | Callable[[Random], Iterable[Arrival]]


def _integer(value: int, label: str, minimum: int) -> None:
    if type(value) is not int or value < minimum:
        raise ValueError(f"{label}必须是大于或等于 {minimum} 的整数")


def _id_order(student_id: Identifier) -> tuple[bool, Identifier]:
    return isinstance(student_id, str), student_id


class StudyRoomModel(Model):
    """通过 initialize 和 advance_one_minute 运行单场自习室仿真。"""

    def __init__(
        self,
        *,
        scenario_id: str,
        seed: int,
        rows: int,
        columns: int,
        T: int,
        L: int,
        arrivals: Demand,
        departure_policy: DeparturePolicy | None = None,
        policy: ManagementPolicy = ManagementPolicy("P0"),
        reservation_intents=(),
        demand_id: str | None = None,
    ) -> None:
        if not isinstance(scenario_id, str) or not scenario_id.strip():
            raise ValueError("场景编号必须是非空字符串")
        if type(seed) is not int:
            raise ValueError("种子必须是整数")
        for value, label, minimum in (
            (rows, "行数", 1), (columns, "列数", 1), (T, "主窗口长度", 1), (L, "清场上限", 0)
        ):
            _integer(value, label, minimum)
        if departure_policy is not None and not callable(departure_policy):
            raise ValueError("暂离决策必须可调用")
        if not isinstance(policy, ManagementPolicy):
            raise ValueError("需要有效的管理策略")
        self.policy = policy
        self.random_seeds = MappingProxyType({
            name: Random(json.dumps([scenario_id, seed, name])).getrandbits(128)
            for name in ("demand", "behavior", "queue", "selection")
        })
        self._demand_rng = Random(self.random_seeds["demand"])
        self._behavior_rng = Random(self.random_seeds["behavior"])
        self._selection_rng = Random(self.random_seeds["selection"])
        # FIFO 以队列子种子派生每分钟专属流，保留已验收的整批排序规则。
        self.queue = WaitingQueue(scenario_id, self.random_seeds["queue"])
        self.T, self.L = T, L
        self._arrivals = self._validate_arrivals(arrivals)
        self._patience = {a.student_id: a.patience_minutes
                          for batch in self._arrivals.values() for a in batch}
        self.reservations = None
        if policy.reservation is not None:
            if policy.reservation.max_locks > rows * columns:
                raise ValueError("预约上限超过有效容量")
            intents = reservation_intents() if callable(reservation_intents) else reservation_intents
            self.reservations = ReservationBook(
                policy.reservation, intents, (a for batch in self._arrivals.values() for a in batch)
            )
            self._reservation_key = (scenario_id, seed, demand_id)
        self._departure_policy = departure_policy
        self.room = Room(rows, columns)
        super().__init__(rng=seed % (1 << 128))
        # Mesa 已捕获子类的 step 回调，这里保留它的公开步进包装器。
        self._mesa_step = self.step
        self.step = self.advance_one_minute
        self.students: dict[Identifier, StudentAgent] = {}
        self.minute = 0
        self.initialized = False
        self.main_snapshot: Snapshot | None = None
        self.failure: Failure | None = None
        self._minute_commits: list[MinuteCommit] = []

    def published_minutes(self, start: int = 0) -> tuple[MinuteCommit, ...]:
        """返回从指定索引开始的已提交记录。"""
        return tuple(self._minute_commits[start:])

    @property
    def intervals(self) -> list[MinuteRecord]:
        return [commit.interval for commit in self._minute_commits if commit.interval is not None]

    @property
    def events(self) -> list[Event]:
        return [event for commit in self._minute_commits for event in commit.events]

    @property
    def exits(self) -> list[ExitRecord]:
        return [record for commit in self._minute_commits for record in commit.exits]

    @property
    def final_snapshot(self) -> Snapshot | None:
        return self._minute_commits[-1].final_snapshot if self._minute_commits else None

    @property
    def stop_reason(self) -> str | None:
        if self.failure is not None:
            return "failed"
        return self._minute_commits[-1].stop_reason if self._minute_commits else None

    @property
    def clearance_minutes(self) -> int | None:
        return self._minute_commits[-1].clearance_minutes if self._minute_commits else None

    def _validate_arrivals(self, arrivals: Demand) -> dict[int, list[Arrival]]:
        source = arrivals(self._demand_rng) if callable(arrivals) else arrivals
        try:
            entries = iter(source)
        except TypeError as exc:
            raise ValueError("需求必须提供可迭代的 Arrival 序列") from exc
        batches: dict[int, list[Arrival]] = {}
        seen = set()
        for arrival in entries:
            if not isinstance(arrival, Arrival):
                raise ValueError("需求项必须是 Arrival")
            _check_id(arrival.student_id)
            _integer(arrival.arrival_time, "到达时间", 0)
            _integer(arrival.study_duration, "学习时长", 1)
            _integer(arrival.patience_minutes, "等待期限", 1)
            if arrival.arrival_time >= self.T or arrival.student_id in seen:
                raise ValueError("到达必须在主窗口内，且学生编号全程唯一")
            seen.add(arrival.student_id)
            batches.setdefault(arrival.arrival_time, []).append(arrival)
        return batches

    def initialize(self) -> None:
        if self.initialized or self.failure is not None:
            raise RuntimeError("模型不能重复初始化")
        self.initialized = True
        self._process_minute(0)

    def advance_one_minute(self) -> None:
        if not self.initialized or not self.running:
            raise RuntimeError("仅已初始化且运行中的模型可以推进")
        self._mesa_step()

    def step(self) -> None:
        """Mesa 包装器在时间推进后调用的业务回调。"""
        if not self.initialized or not self.running:
            raise RuntimeError("当前模型状态不允许步进")
        self._process_minute(self.minute + 1)

    def _process_minute(self, t: int) -> None:
        self.minute = t
        self._stage = 1
        self._minute_events: list[Event] = []
        self._minute_exits: list[ExitRecord] = []
        self._selection: SelectionResult | None = None
        self._returning_applicants: list[StudentAgent] = []
        try:
            if self.time != t or self.steps != t:
                raise RuntimeError("Mesa 时钟与业务分钟不一致")
            stages = (
                self._settle_learning, self._start_absences, self._return_students,
                self._reservation_checkin, self._reservation_expiry,
                self._expire_and_admit, self._allocate, self.check_consistency,
            )
            for number, stage in enumerate(stages, 1):
                self._stage = number
                stage()
                if number == 1 and t == self.T:
                    # 截止时先结算最后一个主区间，再冻结清场前的仍等待学生。
                    self.main_snapshot = self._snapshot()
            self._record_minute()
        except Exception as exc:
            self.failure = Failure(t, self._stage, type(exc).__name__, str(exc))
            self.running = False
            raise

    @staticmethod
    def _student_snapshot(student: StudentAgent) -> StudentSnapshot:
        return StudentSnapshot(
            student.student_id, student.state, student.arrival_time, student.study_duration,
            student.remaining_study_time, student.seat_id, student.wait_start_time,
            student.away_start_time, student.return_time, student.wait_history,
        )

    def _ordered_students(self) -> list[StudentAgent]:
        return [self.students[sid] for sid in sorted(self.students, key=_id_order)]

    def _snapshot(self) -> Snapshot:
        if self.reservations is not None:
            return ReservationSnapshot(
                self.minute, tuple(self.room.seats.values()),
                tuple(self._student_snapshot(s) for s in self._ordered_students()),
                self.queue.snapshot(),
                tuple(sorted(self.reservations.active.values(), key=lambda r: r.seat_id)),
                self.reservations.rules.max_locks,
            )
        return Snapshot(
            self.minute, tuple(self.room.seats.values()),
            tuple(self._student_snapshot(s) for s in self._ordered_students()),
            self.queue.snapshot(),
        )

    def _phase(self) -> Phase:
        # 在 T 结算完成的学习属于最后一个主区间，其余 T 时刻事件属于清场。
        if self.minute < self.T or (self.minute == self.T and self._stage == 1):
            return "main"
        return "clearance"

    def _event(self, kind: str, student: StudentAgent, seat: int | None = None) -> None:
        self._minute_events.append(Event(self.minute, self._phase(), kind, student.student_id, seat))

    def _archive_and_remove(self, student: StudentAgent, seat: int | None) -> None:
        reason = student.exit_reason
        if reason is None:
            raise RuntimeError("归档前必须完成学生退出")
        record = ExitRecord(
            self._student_snapshot(student), seat, self.minute, self._phase(), reason
        )
        student.remove()
        del self.students[student.student_id]
        self._minute_exits.append(record)

    def _require_seat(self, student: StudentAgent, expected: SeatState) -> int:
        if student.seat_id is None:
            raise RuntimeError("学生缺少座位编号")
        seat = self.room.get_seat(student.seat_id)
        if seat.state is not expected or seat.student_id != student.student_id:
            raise RuntimeError("实际座位状态或归属与学生不一致")
        return student.seat_id

    def _settle_learning(self) -> None:
        if self.minute == 0:
            return
        learning = [s for s in self._ordered_students() if s.state is StudentState.LEARNING]
        seats = [self._require_seat(s, SeatState.OCCUPIED) for s in learning]
        for student, seat in zip(learning, seats, strict=True):
            if student.study_one_minute(self.minute) == 0:
                self.room.release(seat, student.student_id)
                student.complete_study(self.minute)
                self._archive_and_remove(student, seat)
                self._event("released", student, seat)
                self._event("completed", student, seat)

    def _start_absences(self) -> None:
        self._begin_new_absences()
        # 阶段 2 在阶段 3 返回前撤销到期座权，清场只停止新暂离。
        if self.policy.holding_limit_minutes is None:
            return
        for student in self._ordered_students():
            if (student.state is StudentState.AWAY and student.has_seat
                    and self.policy.should_release_hold(student.away_start_time, self.minute)):
                seat = self._require_seat(student, SeatState.HELD)
                self.room.expire_hold(seat, student.student_id)
                student.lose_hold(self.minute)
                self._event("hold_expired", student, seat)

    def _begin_new_absences(self) -> None:
        if self.minute >= self.T or self._departure_policy is None:
            return
        pending = []
        for student in self._ordered_students():
            if student.state is StudentState.LEARNING:
                due = self._departure_policy(
                    self.minute, self._student_snapshot(student), self._behavior_rng
                )
                if due is not None:
                    _integer(due, "计划返回时间", self.minute)
                    pending.append((student, self._require_seat(student, SeatState.OCCUPIED), due))
        for student, seat, due in pending:
            self.room.hold(seat, student.student_id)
            student.leave_temporarily(self.minute, due)
            self._event("held", student, seat)

    def _return_students(self) -> None:
        returning = []
        for student in self._ordered_students():
            if student.state is StudentState.AWAY:
                if student.return_time is None or student.return_time < self.minute:
                    raise RuntimeError("暂离学生缺少有效返回时刻")
                if student.return_time == self.minute:
                    self.policy.check_away(student.away_start_time, self.minute, student.has_seat)
                    if student.has_seat:
                        returning.append((student, self._require_seat(student, SeatState.HELD)))
                    else:
                        student.return_to_waiting(self.minute)
                        self._returning_applicants.append(student)
                        self._event("returned_without_seat", student)
        for student, seat in returning:
            self.room.resume(seat, student.student_id)
            student.return_from_away(self.minute)
            self._event("returned", student, seat)

    def _reservation_checkin(self) -> None:
        book = self.reservations
        t = self.minute
        if book is None or t >= self.T:
            return
        for sid, record in tuple(book.active.items()):
            if record.intent.actual != t or t > record.deadline:
                continue
            student = StudentAgent(self, sid, t, book.baseline[sid].study_duration)
            self.students[sid] = student
            student.start_waiting(t)
            self.room.check_in(record.seat_id, sid)
            student.take_seat(record.seat_id, t)
            book.close(sid, ReservationState.CHECKED_IN, t)
            self._event("arrived", student)
            self._event("reservation_checked_in", student, record.seat_id)
            self._event("seated", student, record.seat_id)

    def _reservation_expiry(self) -> None:
        book = self.reservations
        if book is None:
            return
        for sid, record in tuple(book.active.items()):
            # T 边界撤销优先于自然失效，包括截止恰好等于 T 的锁。
            if self.minute == self.T:
                state = ReservationState.CANCELLED_AT_T
            elif record.deadline == self.minute:
                state = ReservationState.EXPIRED
            else:
                continue
            self.room.cancel_reservation(record.seat_id, sid)
            book.close(sid, state, self.minute)
            self._reservation_event("reservation_" + state.value, sid, record.seat_id)

    def _reservation_event(self, kind, sid, seat=None):
        self._minute_events.append(Event(self.minute, self._phase(), kind, sid, seat))

    def _lock_future_seats(self):
        book = self.reservations
        t = self.minute
        if book is None or t >= self.T or t not in book.requests:
            return
        free = self.room.available_seats()
        if free and self.queue.snapshot():
            raise RuntimeError("普通队列尚未完成分配")
        decisions = decide_reservations(
            book.requests[t], (s.seat_id for s in free), book.rules.max_locks - len(book.active),
            book.rules.grace_minutes, (self._reservation_key, t),
        )
        for record in decisions:
            sid = record.intent.student_id
            seat = record.seat_id
            self._reservation_event("reservation_requested", sid, seat)
            if record.intent.actual is None:
                self._reservation_event("reservation_potential_absent", sid, seat)
            book.register(record)
            if record.state is ReservationState.LOCKED:
                self.room.reserve(seat, sid)
                kind = "reservation_locked"
            else:
                kind = "reservation_rejected_" + record.reason
            self._minute_events.append(ReservationDecision(t, self._phase(), kind, sid, seat, record=record))

    def _expire_and_admit(self) -> None:
        t = self.minute
        for entry in self.queue.expired_entries(t):
            student = self.students[entry.student_id]
            if student.has_seat or student.wait_start_time != entry.enqueue_time:
                raise RuntimeError("超时学生的持座或等待记录不一致")
            student.abandon_waiting(t)
            self.queue.confirm_abandoned(student, t)
            self._archive_and_remove(student, None)
            self._event("abandoned", student)
        # 清场禁止新到达，但仍接收已在场且失座的返回者。
        batch = sorted(self._arrivals.get(t, ()), key=lambda a: _id_order(a.student_id)) if t < self.T else []
        if self.reservations is not None and t < self.T:
            book = self.reservations
            batch = [a for a in batch if book.ordinary(a.student_id)]
            for arrival in book.late.get(t, ()):
                batch.append(arrival)
                self._reservation_event("reservation_late", arrival.student_id)
            batch.sort(key=lambda a: _id_order(a.student_id))
        agents = [StudentAgent(self, a.student_id, t, a.study_duration) for a in batch]
        self.queue.validate_arrivals(agents, t, {a.student_id: a.patience_minutes for a in batch})
        for student in agents:
            student.start_waiting(t)
            self.students[student.student_id] = student
        # 一次合并入队，重用原始耐心长度，截止时间由本次起点重新计算。
        applicants = self._returning_applicants + agents
        patience = {s.student_id: self._patience[s.student_id] for s in applicants}
        self.queue.enqueue_batch(applicants, t, patience)
        for student in self._returning_applicants:
            self._event("requeued", student)
        for student in agents:
            self._event("arrived", student)

    def _allocate(self) -> None:
        if self.minute >= self.T + self.L:
            return
        self._allocate_ordinary()
        self._lock_future_seats()

    def _allocate_ordinary(self):
        seats = self.room.available_seats()
        ids = self.queue.eligible_student_ids(len(seats), self.minute)
        if not ids:
            return
        plan = select_seats(ids, seats, self._selection_rng)
        targets = {item.final_seat_id for item in plan.assignments}
        owners = {seat.student_id for seat in self.room.seats.values()}
        if (
            tuple(item.student_id for item in plan.assignments) != ids
            or len(targets) != len(ids)
            or not targets <= {seat.seat_id for seat in seats}
        ):
            raise RuntimeError("选座方案的队序、人数或座位不一致")
        for student_id in ids:
            student = self.students[student_id]
            entry = self.queue.get_entry(student_id)
            if (
                student.state is not StudentState.WAITING or student.has_seat
                or student_id in owners or student.wait_start_time != entry.enqueue_time
            ):
                raise RuntimeError("选座申请人与当前持座或等待记录不一致")
        for assignment in plan.assignments:
            student = self.students[assignment.student_id]
            seat = assignment.final_seat_id
            self.room.assign(seat, student.student_id)
            student.take_seat(seat, self.minute)
            self.queue.confirm_seated(student, self.minute, room=self.room)
            self._event("seated", student, seat)
        self._selection = plan

    def check_consistency(self) -> None:
        self.room.check_consistency()
        self.queue.check_consistency(self.students)
        if set(self.agents) != set(self.students.values()):
            raise RuntimeError("Mesa 注册集合与活动学生索引不一致")
        locks = self.reservations.active if self.reservations is not None else {}
        if self.reservations is not None and len(locks) > self.reservations.rules.max_locks:
            raise RuntimeError("超过预约上限")
        if sum(s.state is SeatState.RESERVED for s in self.room.seats.values()) != len(locks):
            raise RuntimeError("锁座数量与台账不符")
        for seat in self.room.seats.values():
            if seat.state is SeatState.RESERVED:
                lock = locks.get(seat.student_id)
                if (lock is None or lock.seat_id != seat.seat_id or seat.student_id in self.students
                        or lock.deadline <= self.minute or self.minute >= self.T):
                    raise RuntimeError("预约座权与活动台账不一致")
                continue
            if not seat.is_available:
                student = self.students.get(seat.student_id)
                state = StudentState.LEARNING if seat.state is SeatState.OCCUPIED else StudentState.AWAY
                if student is None or student.seat_id != seat.seat_id or student.state is not state:
                    raise RuntimeError("房间持座记录与学生不一致")
        for student in self.students.values():
            if student.state is StudentState.LEARNING:
                self._require_seat(student, SeatState.OCCUPIED)
            elif student.state is StudentState.AWAY:
                self.policy.check_away(student.away_start_time, self.minute, student.has_seat)
                if student.has_seat:
                    self._require_seat(student, SeatState.HELD)
            elif student.state is not StudentState.WAITING:
                raise RuntimeError("稳定状态中存在未处理的学生")
        if self.queue.expired_entries(self.minute):
            raise RuntimeError("本分钟结束时存在未处理的超时学生")

    def _record_minute(self) -> None:
        t = self.minute
        snapshot = self._snapshot()
        events = tuple(self._minute_events)
        exits = tuple(self._minute_exits)
        terminating = t >= self.T and (not self.students or t == self.T + self.L)
        if terminating:
            reason = "clearance_limit" if self.students else "cleared"
            duration = None if self.students else t - self.T
            commit = MinuteCommit(t, events, exits, None, snapshot, reason, duration)
        else:
            phase = "main" if t < self.T else "clearance"
            # 样本描述即将经历的区间，下一边界才结算其学习量。
            interval = MinuteRecord(phase, t, t + 1, snapshot, self._selection)
            commit = MinuteCommit(t, events, exits, interval)
        # 所有构造先完成，一次追加是分钟记录的唯一可见发布点。
        self._minute_commits.append(commit)
        if terminating:
            self.running = False
