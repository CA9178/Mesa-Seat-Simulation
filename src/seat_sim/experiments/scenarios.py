"""P0 外生需求及暂离回调。随机流由 Model 提供。"""

from dataclasses import asdict
from random import Random

from ..config import AbsenceSpec, DemandSpec, Weights, fingerprint
from ..simulation.model import Arrival, DeparturePolicy, StudentSnapshot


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


def demand_digest(arrivals: tuple[Arrival, ...]) -> str:
    return fingerprint([asdict(a) for a in arrivals])


def make_departure_policy(spec: AbsenceSpec | None) -> DeparturePolicy | None:
    if spec is None:
        return None

    def departure(minute: int, student: StudentSnapshot, rng: Random) -> int | None:
        # 调用资格、学习结算及清场限制由 Model 的第二阶段保证。
        if rng.random() < spec.probability:
            return minute + _draw(spec.duration, rng)
        return None

    return departure
