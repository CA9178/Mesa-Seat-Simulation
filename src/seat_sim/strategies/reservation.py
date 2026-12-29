"""普通分配之后的预约裁决，隔离目标与优先级随机性。"""

import json
from hashlib import sha256
from random import Random

from ..simulation.reservation import ReservationRecord, ReservationState


def reservation_rng(identity, sid, purpose):
    key = json.dumps([identity, sid, purpose], separators=(",", ":"))
    return Random(sha256(key.encode()).digest())


def decide_reservations(requests, free_ids, remaining, grace, identity):
    seats = sorted(free_ids)

    def order(intent):
        sid = intent.student_id
        rank = reservation_rng(identity, sid, "priority").getrandbits(128)
        return intent.requested, rank, isinstance(sid, str), sid

    # 全局顺序同时裁决同座冲突和不同座位之间的剩余名额。
    seen = set()
    for (_, priority, _, sid), intent in sorted(
        ((order(i), i) for i in requests), key=lambda pair: pair[0]
    ):
        target = reservation_rng(identity, sid, "target").choice(seats) if seats else None
        if target is None:
            reason = "no_seat"
        elif target in seen:
            reason = "conflict"
        elif remaining <= 0:
            reason = "capacity"
        else:
            reason = None
            remaining -= 1
        seen.add(target)
        yield ReservationRecord(
            intent, target, intent.planned + grace, priority,
            ReservationState.REJECTED if reason else ReservationState.LOCKED,
            intent.requested, reason,
        )
