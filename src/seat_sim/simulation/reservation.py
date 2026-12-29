"""潜在预约需求与单场预约台账。未到者不创建 Mesa Agent。"""

from collections import defaultdict
from dataclasses import dataclass, replace
from enum import StrEnum

from .seat import Identifier, _check_id


@dataclass(frozen=True, slots=True)
class ReservationRules:
    max_locks: int
    grace_minutes: int

    def __post_init__(self):
        if any(type(x) is not int or x < 0 for x in (self.max_locks, self.grace_minutes)):
            raise ValueError("锁座上限和宽限必须为非负整数")


@dataclass(frozen=True, slots=True)
class ReservationIntent:
    student_id: Identifier
    planned: int
    willing: bool
    lead: int
    delay: int | None  # None 为潜在未到，零为准时

    def __post_init__(self):
        _check_id(self.student_id)
        if (type(self.planned) is not int or self.planned < 0 or type(self.willing) is not bool
                or type(self.lead) is not int or self.lead <= 0
                or self.delay is not None and (type(self.delay) is not int or self.delay < 0)):
            raise ValueError("预约意愿或时间非法")

    @property
    def requested(self):
        return self.planned - self.lead

    @property
    def actual(self):
        return None if self.delay is None else self.planned + self.delay


class ReservationState(StrEnum):
    REJECTED = "rejected"
    LOCKED = "locked"
    CHECKED_IN = "checked_in"
    EXPIRED = "expired"
    CANCELLED_AT_T = "cancelled_at_t"


@dataclass(frozen=True, slots=True)
class ReservationRecord:
    intent: ReservationIntent
    seat_id: int | None
    deadline: int
    priority: int
    state: ReservationState
    minute: int
    reason: str | None = None


class ReservationBook:
    def __init__(self, rules, intents, arrivals):
        self.rules = rules
        self.requests = defaultdict(list)
        self.records = {}
        self.active = {}
        self.late = defaultdict(list)
        self.baseline = {a.student_id: a for a in arrivals}
        seen = set()
        for intent in intents:
            sid = intent.student_id
            if (sid in seen or sid not in self.baseline
                    or self.baseline[sid].arrival_time != intent.planned):
                raise ValueError("预约需求重复或与到达需求不符")
            seen.add(sid)
            if intent.willing and intent.requested >= 0:
                self.requests[intent.requested].append(intent)
        if seen != self.baseline.keys():
            raise ValueError("预约需求不完整")

    def register(self, record):
        sid = record.intent.student_id
        if sid in self.records:
            raise ValueError("重复预约")
        if record.state is ReservationState.LOCKED:
            if len(self.active) >= self.rules.max_locks:
                raise ValueError("超过预约容量")
            self.active[sid] = record
        elif record.state is not ReservationState.REJECTED:
            raise ValueError("非法预约初态")
        self.records[sid] = record

    def close(self, sid, state, t):
        record = self.active[sid]
        actual = record.intent.actual
        if state is ReservationState.CHECKED_IN:
            if actual != t or t > record.deadline:
                raise ValueError("签到时间不符")
        elif state is ReservationState.EXPIRED:
            if record.deadline != t or actual is not None and actual <= t:
                raise ValueError("失效时间不符")
            if actual is not None:
                self.late[actual].append(self.baseline[sid])
        elif state is not ReservationState.CANCELLED_AT_T:
            raise ValueError("非法预约终态")
        self.records[sid] = replace(record, state=state, minute=t)
        del self.active[sid]

    def ordinary(self, sid):
        # 成功锁座后永久替代原始入口，失效也不能恢复原入口。
        return sid not in self.records or self.records[sid].state is ReservationState.REJECTED
