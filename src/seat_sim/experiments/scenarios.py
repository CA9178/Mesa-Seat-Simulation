"""外生需求及版本化暂离回调。"""

from dataclasses import asdict
from random import Random

from ..simulation.reservation import ReservationIntent
from ..strategies.reservation import reservation_rng
from ..config import ReservationDemandSpec, AbsenceSpec, DemandSpec, Weights, fingerprint
from ..simulation.model import Arrival, DeparturePolicy, StudentSnapshot
from ..strategies.policy import ALIGNED, LEGACY


def _draw(weights: Weights, rng: Random) -> int:
    ticket = rng.randrange(sum(w for _, w in weights))
    for value, weight in weights:
        if ticket < weight:
            return value
        ticket -= weight
    raise RuntimeError("无效的离散分布")


def generate_demand(spec: DemandSpec, rng: Random) -> tuple[Arrival, ...]:
    if spec.arrivals is not None:
        return spec.arrivals
    entries = []
    for period in spec.periods:
        for minute in range(period.start, period.end):
            for _ in range(_draw(period.counts, rng)):
                entries.append(Arrival(len(entries), minute, _draw(spec.study_duration, rng),
                                       _draw(spec.patience_minutes, rng)))
    return tuple(entries)


def generate_intents(spec: ReservationDemandSpec, arrivals, scenario_id, seed, version):
    # 基础到达已生成。各抽样用途按人派生，不依赖执行顺序、策略或抽样次数。
    identity = (scenario_id, seed, version, "reservation-v1")
    intents = []
    for arrival in arrivals:
        sid = arrival.student_id
        willing = reservation_rng(identity, sid, "willing").random() < spec.probability
        lead = _draw(spec.lead_minutes, reservation_rng(identity, sid, "lead"))
        draw = reservation_rng(identity, sid, "attendance").random()
        if draw < spec.no_show_probability:
            delay = None
        elif draw < spec.no_show_probability + spec.delay_probability:
            delay = _draw(spec.delay_minutes, reservation_rng(identity, sid, "delay"))
        else:
            delay = 0
        intents.append(ReservationIntent(sid, arrival.arrival_time, willing, lead, delay))
    return tuple(intents)


def demand_digest(arrivals: tuple[Arrival, ...], intents=None) -> str:
    base = [asdict(a) for a in arrivals]
    return fingerprint(base if intents is None else [base, [asdict(i) for i in intents]])


def make_departure_policy(spec: AbsenceSpec | None, *, behavior_version: str = LEGACY,
                          scenario_id: str | None = None, demand_id: str | None = None,
                          seed: int | None = None) -> DeparturePolicy | None:
    if behavior_version not in (LEGACY, ALIGNED):
        raise ValueError("未知行为版本")
    if behavior_version == ALIGNED and (not scenario_id or not demand_id or type(seed) is not int):
        raise ValueError("对齐行为需要场景、需求编号和主种子")
    if spec is None:
        return None

    def departure(minute: int, student: StudentSnapshot, rng: Random) -> int | None:
        # 调用资格、学习结算及清场限制由 Model 的第二阶段保证。
        if behavior_version == ALIGNED:
            # 仅按学生实际学习进度取潜在决策，不使用日历分钟、策略编号或共享流游标。
            progress = student.study_duration - student.remaining_study_time
            identity = [scenario_id, demand_id, seed, student.student_id, behavior_version, progress]
            if Random(fingerprint([identity, "depart"])).random() < spec.probability:
                return minute + _draw(spec.duration, Random(fingerprint([identity, "duration"])))
            return None
        if rng.random() < spec.probability:
            return minute + _draw(spec.duration, rng)
        return None

    return departure
