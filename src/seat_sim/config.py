"""运行配置、规范化及稳定身份。所有业务参数由调用方提供。"""

import json
import math
from collections.abc import Mapping
from dataclasses import asdict, dataclass, replace
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

from .analysis.descriptive import MetricKey
from .simulation.model import Arrival
from .simulation.reservation import ReservationRules
from .strategies.policy import ALIGNED, LEGACY, ManagementPolicy, resolve_policy


def fingerprint(payload: object) -> str:
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"), allow_nan=False)
    return sha256(encoded.encode("utf-8")).hexdigest()


def _text(**fields):
    for name, value in fields.items():
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{name} 必须是非空字符串")


def _int(value, name, minimum=1):
    if type(value) is not int or value < minimum:
        raise ValueError(f"{name} 必须为不小于 {minimum} 的整数")


def _array(items, name):
    if not isinstance(items, (list, tuple)):
        raise ValueError(f"{name} 必须是数组")
    return tuple(items)


def _object(cls, value):
    if isinstance(value, cls):
        return value
    if not isinstance(value, Mapping):
        raise ValueError(f"{cls.__name__} 必须是对象")
    try:
        return cls(**value)
    except TypeError as exc:
        raise ValueError(f"{cls.__name__} 字段错误: {exc}") from exc


type Weights = tuple[tuple[int, int], ...]


def _weights(items, name, minimum=1) -> Weights:
    """合并重复取值、去掉零权重，再约成最简整数比，使等价输入复用同一随机映射。"""
    weights = {}
    for pair in _array(items, name):
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            raise ValueError(f"{name} 每项应为 [取值, 权重]")
        value, weight = pair
        _int(value, name, minimum)
        if type(weight) not in (float, int) or weight < 0 or (
            isinstance(weight, float) and not math.isfinite(weight)
        ):
            raise ValueError(f"{name} 权重必须有限且非负")
        if weight:
            weights[value] = weights.get(value, 0) + Fraction(str(weight))
    if not weights:
        raise ValueError(f"{name} 总权重必须大于零")
    scale = math.lcm(*(w.denominator for w in weights.values()))
    ratios = [(v, int(w * scale)) for v, w in sorted(weights.items())]
    divisor = math.gcd(*(w for _, w in ratios))
    return tuple((v, w // divisor) for v, w in ratios)


@dataclass(frozen=True, slots=True)
class Period:
    start: int
    end: int
    counts: Weights

    def __post_init__(self):
        _int(self.start, "start", 0)
        _int(self.end, "end", self.start + 1)
        object.__setattr__(self, "counts", _weights(self.counts, "counts", 0))


@dataclass(frozen=True, slots=True)
class DemandSpec:
    arrivals: tuple[Arrival, ...] | None = None
    periods: tuple[Period, ...] | None = None
    study_duration: Weights | None = None
    patience_minutes: Weights | None = None

    def __post_init__(self):
        if self.arrivals is not None:
            if any(x is not None for x in (self.periods, self.study_duration, self.patience_minutes)):
                raise ValueError("显式 arrivals 与生成规则不能混用")
            entries = [_object(Arrival, a) for a in _array(self.arrivals, "arrivals")]
            seen = set()
            for a in entries:
                if type(a.student_id) is not int:
                    _text(student_id=a.student_id)
                if a.student_id in seen:
                    raise ValueError("student_id 重复")
                seen.add(a.student_id)
                _int(a.arrival_time, "arrival_time", 0)
                _int(a.study_duration, "study_duration")
                _int(a.patience_minutes, "patience_minutes")
            entries.sort(key=lambda a: (a.arrival_time, isinstance(a.student_id, str), a.student_id))
            object.__setattr__(self, "arrivals", tuple(entries))
            return

        periods = [_object(Period, p) for p in _array(self.periods, "periods")]
        merged = []
        for p in sorted(periods, key=lambda p: p.start):
            if p.start != (merged[-1].end if merged else 0):
                raise ValueError("periods 必须从零开始连续覆盖且不重叠")
            if merged and merged[-1].counts == p.counts:
                p = Period(merged.pop().start, p.end, p.counts)
            merged.append(p)
        if not merged:
            raise ValueError("periods 不能为空")
        object.__setattr__(self, "periods", tuple(merged))
        for name in ("study_duration", "patience_minutes"):
            object.__setattr__(self, name, _weights(getattr(self, name), name))


@dataclass(frozen=True, slots=True)
class AbsenceSpec:
    probability: float
    duration: Weights

    def __post_init__(self):
        if type(self.probability) not in (float, int) or not 0 <= self.probability <= 1:
            raise ValueError("probability 必须在 [0,1] 内")
        object.__setattr__(self, "probability", float(self.probability) or 0.0)
        object.__setattr__(self, "duration", _weights(self.duration, "duration"))


@dataclass(frozen=True, slots=True)
class ReservationDemandSpec:
    probability: float
    lead_minutes: Weights
    no_show_probability: float
    delay_probability: float
    delay_minutes: Weights

    def __post_init__(self):
        for name in ("probability", "no_show_probability", "delay_probability"):
            value = getattr(self, name)
            if type(value) not in (float, int) or not 0 <= value <= 1:
                raise ValueError("预约概率必须在 [0,1] 内")
            object.__setattr__(self, name, float(value) or 0.0)
        if self.no_show_probability + self.delay_probability > 1:
            raise ValueError("未到与延迟概率之和不能超过 1")
        for name in ("lead_minutes", "delay_minutes"):
            object.__setattr__(self, name, _weights(getattr(self, name), name))


@dataclass(frozen=True, slots=True)
class ScenarioConfig:
    scenario_id: str
    strategy_id: str
    rows: int
    columns: int
    T: int
    L: int
    demand: DemandSpec
    absence: AbsenceSpec | None
    source: str
    assumptions: str
    generator_version: str
    holding_limit_minutes: int | None = None
    strategy_version: str = "v1"
    behavior_version: str | None = None
    reservation_demand: ReservationDemandSpec | None = None
    reservation: ReservationRules | None = None

    def __post_init__(self):
        _text(scenario_id=self.scenario_id, source=self.source, assumptions=self.assumptions,
              generator_version=self.generator_version)
        if self.reservation_demand is not None:
            spec = _object(ReservationDemandSpec, self.reservation_demand)
            object.__setattr__(self, "reservation_demand", spec)
        if self.reservation is not None:
            object.__setattr__(self, "reservation", _object(ReservationRules, self.reservation))
            if self.reservation_demand is None:
                raise ValueError("缺少共享预约需求")
        resolve_policy(self.strategy_id, self.holding_limit_minutes, self.strategy_version,
                       reservation=self.reservation)
        if self.behavior_version not in (None, LEGACY, ALIGNED):
            raise ValueError("未知行为版本")
        if (self.strategy_id != "P0" or self.reservation_demand) and self.behavior_version == LEGACY:
            raise ValueError("对照组需要按学习进度对齐的行为版本")
        for name in ("rows", "columns", "T", "L"):
            _int(getattr(self, name), name, 0 if name == "L" else 1)
        if self.reservation and self.reservation.max_locks > self.rows * self.columns:
            raise ValueError("超过有效座位容量")
        demand = _object(DemandSpec, self.demand)
        if demand.arrivals is not None:
            if any(a.arrival_time >= self.T for a in demand.arrivals):
                raise ValueError("arrival_time 必须小于 T")
        elif demand.periods[-1].end != self.T:
            raise ValueError("periods 必须覆盖 [0,T)")
        object.__setattr__(self, "demand", demand)
        if self.absence is not None:
            object.__setattr__(self, "absence", _object(AbsenceSpec, self.absence))

    @property
    def policy(self) -> ManagementPolicy:
        return resolve_policy(self.strategy_id, self.holding_limit_minutes, self.strategy_version,
                              reservation=self.reservation)

    @property
    def effective_behavior_version(self) -> str:
        return self.behavior_version or (LEGACY if self.strategy_id == "P0" and not self.reservation_demand else ALIGNED)

    @property
    def config_id(self) -> str:
        payload = asdict(self)
        if self.reservation_demand is None:
            del payload["reservation_demand"], payload["reservation"]
        if self.effective_behavior_version == LEGACY:
            # 历史 P0 的三个新增字段均有唯一含义，沿用原规范化字节。
            for name in ("holding_limit_minutes", "strategy_version", "behavior_version"):
                del payload[name]
        else:
            payload["behavior_version"] = self.effective_behavior_version
        return fingerprint(payload)

    def demand_id(self, seed: int) -> str:
        if type(seed) is not int:
            raise ValueError("seed 必须为整数")
        # 显式输入不因换种子而变更身份。行为规则属于潜在需求，布局和策略不参与。
        payload = dict(demand=asdict(self.demand), version=self.generator_version,
                       absence=asdict(self.absence) if self.absence else None)
        if self.effective_behavior_version != LEGACY:
            payload["behavior_version"] = self.effective_behavior_version
        if self.reservation_demand is not None:
            payload.update(reservation_demand=asdict(self.reservation_demand), reservation_version="v1")
        if self.demand.arrivals is None or self.reservation_demand is not None:
            payload.update(scenario_id=self.scenario_id, seed=seed, T=self.T)
        return fingerprint(payload)


@dataclass(frozen=True, slots=True)
class ExperimentConfig:
    experiment_id: str
    comparison_id: str
    purpose: str
    scenarios: tuple[ScenarioConfig, ...]
    seeds: tuple[int, ...]
    metrics: tuple[MetricKey, ...]
    confidence_level: float = 0.95

    def __post_init__(self):
        _text(experiment_id=self.experiment_id, comparison_id=self.comparison_id, purpose=self.purpose)
        scenarios = tuple(_object(ScenarioConfig, s) for s in _array(self.scenarios, "scenarios"))
        seeds = _array(self.seeds, "seeds")
        metrics = tuple(_object(MetricKey, m) for m in _array(self.metrics, "metrics"))
        if not scenarios or len({(s.scenario_id, s.strategy_id) for s in scenarios}) != len(scenarios):
            raise ValueError("scenarios 不能为空或重复场景与策略组合")
        # 同场景比较必须使用相同的潜在行为版本，不能把旧 P0 的顺序流混入实验。
        paired = {s.scenario_id for s in scenarios if s.strategy_id != "P0" or s.reservation_demand}
        scenarios = tuple(
            replace(s, behavior_version=ALIGNED)
            if s.scenario_id in paired and s.behavior_version is None else s
            for s in scenarios
        )
        common = {}
        for scene in scenarios:
            if scene.scenario_id in paired:
                baseline = replace(scene, strategy_id="P0", holding_limit_minutes=None, reservation=None)
                if common.setdefault(scene.scenario_id, baseline) != baseline:
                    raise ValueError("同场景策略只能改变策略编号、暂离保留期限及锁座规则，共同条件或行为版本不同")
        if not seeds or any(type(s) is not int for s in seeds) or len(set(seeds)) != len(seeds):
            raise ValueError("seeds 必须是非空且不重复的整数序列")
        if not metrics or len(set(metrics)) != len(metrics):
            raise ValueError("metrics 不能为空或重复")
        if type(self.confidence_level) not in (int, float) or not 0 < self.confidence_level < 1:
            raise ValueError("confidence_level 必须在 (0,1) 内")
        object.__setattr__(self, "scenarios", scenarios)
        object.__setattr__(self, "seeds", seeds)
        object.__setattr__(self, "metrics", metrics)


def validate_config(config: ExperimentConfig | Mapping) -> ExperimentConfig:
    return _object(ExperimentConfig, config)


def load_config(path: str | Path) -> ExperimentConfig:
    return validate_config(json.loads(Path(path).read_text(encoding="utf-8-sig")))
