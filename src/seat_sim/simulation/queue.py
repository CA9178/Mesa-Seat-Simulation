"""P0 等待队列。学生状态、座位和仿真时钟由外部协调。"""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from itertools import islice
from random import Random

from .room import Room
from .seat import Identifier, SeatState, _check_id
from .student import ExitReason, StudentAgent, StudentState, WaitOutcome


def _minute(value: int) -> None:
    if type(value) is not int or value < 0:
        raise ValueError("时间必须为非负整数分钟")


@dataclass(frozen=True, slots=True)
class QueueEntry:
    student_id: Identifier
    enqueue_time: int
    deadline: int

    def __post_init__(self) -> None:
        _check_id(self.student_id)
        _minute(self.enqueue_time)
        _minute(self.deadline)
        if self.deadline <= self.enqueue_time:
            raise ValueError("截止时间必须晚于入队时间")

    def is_expired(self, current_time: int) -> bool:
        _minute(current_time)
        if current_time < self.enqueue_time:
            raise ValueError("不能在入队前查询超时状态")
        return current_time >= self.deadline


class WaitingQueue:
    """字典插入顺序即服务顺序。每分钟只接收一个完整的非空批次。"""

    def __init__(self, scenario_id: str, seed: int) -> None:
        if not isinstance(scenario_id, str) or not scenario_id.strip():
            raise ValueError("场景编号必须是非空字符串")
        if type(seed) is not int:
            raise ValueError("种子必须是整数")
        self._scenario_id = scenario_id
        self._seed = seed
        self._entries: dict[Identifier, QueueEntry] = {}
        self._last_enqueue_time: int | None = None

    def __len__(self) -> int:
        return len(self._entries)

    def contains(self, student_id: Identifier) -> bool:
        _check_id(student_id)
        return student_id in self._entries

    def get_entry(self, student_id: Identifier) -> QueueEntry:
        _check_id(student_id)
        return self._entries[student_id]

    def snapshot(self) -> tuple[QueueEntry, ...]:
        return tuple(self._entries.values())

    def _prepare_batch(
        self,
        students: Sequence[StudentAgent],
        current_time: int,
        patience_by_id: Mapping[Identifier, int],
        expected: StudentState,
    ) -> dict[Identifier, QueueEntry]:
        _minute(current_time)
        if not isinstance(students, Sequence) or isinstance(students, (str, bytes)):
            raise ValueError("学生批次必须为序列")
        if not isinstance(patience_by_id, Mapping):
            raise ValueError("等待期限必须按业务编号提供")
        if students and self._last_enqueue_time is not None and current_time <= self._last_enqueue_time:
            raise ValueError("入队时间倒退或同一分钟重复提交批次")
        for key in patience_by_id:
            _check_id(key)

        pending = {}
        for student in students:
            if not isinstance(student, StudentAgent):
                raise ValueError("批次包含无效学生对象")
            sid = student.student_id
            _check_id(sid)
            if sid in pending or sid in self._entries:
                raise ValueError("学生重复入队")
            if student.state is not expected or student.has_seat or not student.is_active:
                raise ValueError("学生状态或持座关系不允许入队")
            start = None if expected is StudentState.ARRIVED else current_time
            if student.wait_start_time != start:
                raise ValueError("等待起点与入队时刻不符")
            if student.wait_history:
                last = student.wait_history[-1]
                if (expected is not StudentState.WAITING or last.outcome is not WaitOutcome.SEATED
                        or last.end_time >= current_time):
                    raise ValueError("再次申请必须在上次入座之后")
            elif student.arrival_time != current_time:
                raise ValueError("首次申请时间与到达时刻不符")
            patience = patience_by_id.get(sid)
            if type(patience) is not int or patience <= 0:
                raise ValueError("每名学生的等待期限必须为正整数分钟")
            pending[sid] = QueueEntry(sid, current_time, current_time + patience)
        if pending.keys() != patience_by_id.keys():
            raise ValueError("等待期限与本批学生编号不匹配")
        return pending

    def validate_arrivals(
        self,
        students: Sequence[StudentAgent],
        current_time: int,
        patience_by_id: Mapping[Identifier, int],
    ) -> None:
        """供 Model 在调用 start_waiting 前预检，不生成队序或修改状态。"""
        self._prepare_batch(students, current_time, patience_by_id, StudentState.ARRIVED)

    def _batch_order(self, entries: Mapping[Identifier, QueueEntry], t: int) -> list[Identifier]:
        # 整数先按数值排序，字符串再按字典序排序，区分 1 和 "1"。
        ids = sorted(entries, key=lambda sid: (isinstance(sid, str), sid))
        # 每批独立派生随机流，之前的批次和 Selection 抽样均不影响此次结果。
        key = json.dumps(["queue-order", self._scenario_id, self._seed, t])
        Random(key).shuffle(ids)
        return ids

    def enqueue_batch(
        self,
        students: Sequence[StudentAgent],
        current_time: int,
        patience_by_id: Mapping[Identifier, int],
    ) -> tuple[QueueEntry, ...]:
        pending = self._prepare_batch(students, current_time, patience_by_id, StudentState.WAITING)
        if not pending:
            return ()
        order = self._batch_order(pending, current_time)
        added = tuple(pending[sid] for sid in order)
        self._entries.update((entry.student_id, entry) for entry in added)
        self._last_enqueue_time = current_time
        return added

    def expired_entries(self, current_time: int) -> tuple[QueueEntry, ...]:
        """耐心期限可能不同，必须检查中间和队尾成员。"""
        _minute(current_time)
        return tuple(e for e in self._entries.values() if e.is_expired(current_time))

    def _finished_entry(
        self, student: StudentAgent, current_time: int, outcome: WaitOutcome
    ) -> QueueEntry:
        _minute(current_time)
        if not isinstance(student, StudentAgent) or not self.contains(student.student_id):
            raise ValueError("确认对象不是当前排队学生")
        entry = self.get_entry(student.student_id)
        if student.wait_start_time is not None or not student.wait_history:
            raise ValueError("等待段尚未结束")
        record = student.wait_history[-1]
        if (
            record.start_time != entry.enqueue_time
            or record.end_time != current_time
            or record.outcome is not outcome
        ):
            raise ValueError("等待记录与本次出队不匹配")
        return entry

    def confirm_abandoned(self, student: StudentAgent, current_time: int) -> QueueEntry:
        """允许队列中间成员到期退出，保留其余学生的相对顺序。"""
        entry = self._finished_entry(student, current_time, WaitOutcome.ABANDONED)
        if (
            not entry.is_expired(current_time)
            or student.state is not StudentState.EXITED
            or student.exit_reason is not ExitReason.ABANDONED
            or student.exit_time != current_time
            or student.has_seat
        ):
            raise ValueError("学生尚未完成超时放弃")
        return self._entries.pop(entry.student_id)

    def eligible_student_ids(self, free_capacity: int, current_time: int) -> tuple[Identifier, ...]:
        """只读获取队首候选。任何位置的超时成员都必须先处理完毕。"""
        if type(free_capacity) is not int or free_capacity < 0:
            raise ValueError("空座数必须为非负整数")
        if self.expired_entries(current_time):
            raise RuntimeError("仍有未完成放弃处理的超时学生")
        return tuple(islice(self._entries, min(free_capacity, len(self))))

    def confirm_seated(
        self, student: StudentAgent, current_time: int, *, room: Room
    ) -> QueueEntry:
        """只读核对 Room 和学生记录，确认队首已实际入座后再删除。"""
        entry = self._finished_entry(student, current_time, WaitOutcome.SEATED)
        if (
            next(iter(self._entries)) != entry.student_id
            or entry.is_expired(current_time)
            or student.state is not StudentState.LEARNING
            or not student.has_seat
        ):
            raise ValueError("只允许已入座且未超时的队首学生出队")
        if self.expired_entries(current_time):
            raise RuntimeError("仍有未完成放弃处理的超时学生")
        seat = room.get_seat(student.seat_id)
        if seat.state is not SeatState.OCCUPIED or seat.student_id != entry.student_id:
            raise ValueError("房间实际持座关系与学生不一致")
        return self._entries.pop(entry.student_id)

    def check_consistency(self, students_by_id: Mapping[Identifier, StudentAgent]) -> None:
        """在整批业务提交后核对完整学生映射，不在跨模块更新中途调用。"""
        previous = -1
        for sid, entry in self._entries.items():
            if sid != entry.student_id or entry.enqueue_time < previous:
                raise RuntimeError("队列编号或入队时间顺序异常")
            previous = entry.enqueue_time
            student = students_by_id.get(sid)
            if (
                not isinstance(student, StudentAgent)
                or student.student_id != sid
                or student.state is not StudentState.WAITING
                or student.has_seat
                or student.wait_start_time != entry.enqueue_time
            ):
                raise RuntimeError(f"队列成员 {sid!r} 与学生状态不一致")
        for sid, student in students_by_id.items():
            if student.student_id != sid:
                raise RuntimeError("学生映射编号不匹配")
            if student.state is StudentState.WAITING and sid not in self._entries:
                raise RuntimeError(f"等待学生 {sid!r} 未入队")
