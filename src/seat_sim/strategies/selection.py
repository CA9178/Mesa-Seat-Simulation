"""单轮 P0 选座，只计算方案，不修改座位或学生。"""

from collections.abc import Sequence
from dataclasses import dataclass
from random import Random

from ..simulation.seat import Identifier, Seat, _check_id


@dataclass(frozen=True, slots=True)
class SeatIntent:
    student_id: Identifier
    seat_id: int


@dataclass(frozen=True, slots=True)
class SeatAssignment:
    student_id: Identifier
    initial_seat_id: int
    final_seat_id: int

    @property
    def is_reselection(self) -> bool:
        return self.initial_seat_id != self.final_seat_id


@dataclass(frozen=True, slots=True)
class SelectionResult:
    intents: tuple[SeatIntent, ...]
    assignments: tuple[SeatAssignment, ...]
    conflict_events: int
    conflict_failures: int

    @property
    def assignment_count(self) -> int:
        return len(self.assignments)

    @property
    def reselection_count(self) -> int:
        return sum(a.is_reselection for a in self.assignments)


def _validate_inputs(
    students: Sequence[Identifier], seats: Sequence[Seat]
) -> tuple[int, ...]:
    for items in (students, seats):
        if not isinstance(items, Sequence) or isinstance(items, (str, bytes, bytearray)):
            raise ValueError("申请者和座位必须分别以有序序列传入")
    for student_id in students:
        _check_id(student_id)
    if len(set(students)) != len(students):
        raise ValueError("同一学生不能重复提交初选")
    seat_ids = set()
    for seat in seats:
        if not isinstance(seat, Seat) or not seat.is_available:
            raise ValueError("快照只能包含空闲座位")
        if type(seat.seat_id) is not int or seat.seat_id < 0:
            raise ValueError("Room 座位编号必须是非负整数")
        if seat.seat_id in seat_ids:
            raise ValueError("座位编号重复")
        seat_ids.add(seat.seat_id)
    if len(students) > len(seat_ids):
        raise ValueError("合格申请人数不能超过空座数")
    # 仅规范座位顺序，不改变申请者的原队序。
    return tuple(sorted(seat_ids))


def _generate_intents(
    students: Sequence[Identifier], seat_ids: tuple[int, ...], rng: Random
) -> tuple[SeatIntent, ...]:
    # 初选共享同一份快照，允许多人选中同一座位。
    return tuple(SeatIntent(student, rng.choice(seat_ids)) for student in students)


def _resolve_intents(
    intents: tuple[SeatIntent, ...],
) -> tuple[dict[Identifier, int], list[SeatIntent]]:
    claimed = set()
    winners = {}
    losers = []
    # 按全局队序扫描，首个申请者胜出，跨座位的失败者也保持原顺序。
    for intent in intents:
        if intent.seat_id in claimed:
            losers.append(intent)
        else:
            claimed.add(intent.seat_id)
            winners[intent.student_id] = intent.seat_id
    return winners, losers


def _conflict_counts(losers: Sequence[SeatIntent]) -> tuple[int, int]:
    # 每个有失败者的首选座位只算一次事件，每名失败者各算一人次。
    return len({intent.seat_id for intent in losers}), len(losers)


def select_seats(
    eligible_student_ids: Sequence[Identifier],
    available_seats: Sequence[Seat],
    rng: Random,
) -> SelectionResult:
    """按原队序处理一轮合格申请。调用方提供专用随机流并负责提交方案。"""
    if not isinstance(rng, Random):
        raise ValueError("请传入独立的 random.Random 实例")
    seat_ids = _validate_inputs(eligible_student_ids, available_seats)
    intents = _generate_intents(eligible_student_ids, seat_ids, rng)
    final, losers = _resolve_intents(intents)
    events, failures = _conflict_counts(losers)

    if losers:
        # 全部胜者先锁座。过滤与删除均保持升序，不按竞争组重排补选者。
        locked = set(final.values())
        remaining = [i for i in seat_ids if i not in locked]
        for intent in losers:
            chosen = rng.choice(remaining)
            remaining.remove(chosen)
            final[intent.student_id] = chosen

    assignments = tuple(
        SeatAssignment(i.student_id, i.seat_id, final[i.student_id]) for i in intents
    )
    return SelectionResult(intents, assignments, events, failures)
