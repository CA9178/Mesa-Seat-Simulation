"""单次运行的冻结样本契约及 V1.2 指标读取。"""

from dataclasses import KW_ONLY, dataclass
from math import isfinite

from .metrics import MetricsResult, MetricValue, Number, WaitGroup
from .statistics import RunIdentity


class MetricContractError(ValueError):
    """指标键或实际数据与指标定义冲突。"""


# 在读取前校验窗口和单位，即使该次运行没有产生相应的阶段记录。
_OUTCOMES = {
    "completed_students": "students", "abandoned_students": "students",
    "exited_students": "students", "student_abandonment_rate": "student_ratio",
    "wait_segment_abandonment_rate": "segment_ratio",
}
_PHASE = {
    **_OUTCOMES,
    **dict.fromkeys(("utilization_rate", "occupancy_rate", "held_idle_rate",
                     "reserved_idle_rate", "congestion_rate"), "ratio"),
    **dict.fromkeys(("free_seat_minutes", "learning_seat_minutes", "held_seat_minutes",
                     "reserved_seat_minutes"), "seat_minutes"),
    **dict.fromkeys(("mean_queue_length", "max_queue_length", "unfinished_students",
                     "remaining_queue", "remaining_waiting", "remaining_learning",
                     "remaining_away"), "students"),
    "conflict_events": "events", "conflict_failures": "attempts",
}
_MINUTES = ("evacuation_minutes", "observed_minutes")
_SECONDS = ("total_seconds", "main_seconds", "clearance_seconds")
_UNITS = {
    "main": {**_PHASE, "average_waiting_time": "minutes"},
    "clearance": {**_PHASE, **dict.fromkeys(_MINUTES, "minutes")},
    "run": {**_OUTCOMES, **dict.fromkeys(_SECONDS, "seconds")},
}
_WAIT_GROUPS = {
    f"{kind}_{outcome}_mean_wait" + ("" if origin == "all" else f"_{origin}"):
        (kind, outcome, origin)
    for kind in ("first", "repeat")
    for outcome in ("seated", "abandoned", "censored")
    for origin in ("all", "cross_boundary", "clearance_only")
}


@dataclass(frozen=True, slots=True)
class MetricKey:
    name: str
    scope: str
    unit: str
    definition_version: str
    _: KW_ONLY
    wait_group: str | None = None
    wait_dimension: str | None = None

    def __post_init__(self) -> None:
        if not all(isinstance(s, str) and s.strip() for s in (
            self.name, self.scope, self.unit, self.definition_version
        )):
            raise MetricContractError("指标键必填字段必须是非空字符串")
        if self.definition_version != "V1.2" or self.scope not in _UNITS:
            raise MetricContractError("不支持的指标版本或窗口")
        if self.wait_group is None and self.wait_dimension is None:
            if _UNITS[self.scope].get(self.name) != self.unit:
                raise MetricContractError(f"指标名称、窗口或单位不匹配: {self.name}")
            return

        if not isinstance(self.wait_group, str) or self.wait_group not in _WAIT_GROUPS:
            raise MetricContractError("未知等待分组")
        if self.wait_dimension not in ("duration", "additional_duration"):
            raise MetricContractError("等待维度无效")
        additional = self.wait_dimension == "additional_duration"
        origin = _WAIT_GROUPS[self.wait_group][2]
        if self.scope == "run" or (self.scope == "main" and (additional or origin != "all")):
            raise MetricContractError("窗口不支持此等待分组或维度")
        expected = self.wait_group + ("_clearance_part" if additional else "")
        if self.name != expected or self.unit != "minutes":
            raise MetricContractError("等待指标名称或单位不匹配")


@dataclass(frozen=True, slots=True)
class SamplePoint:
    slot_id: str
    identity: RunIdentity
    metric: MetricKey
    value: Number
    numerator: Number | None
    denominator: Number | None
    sample_count: int | None

    def __post_init__(self) -> None:
        if not isinstance(self.slot_id, str) or not self.slot_id.strip():
            raise MetricContractError("槽位编号不能为空")
        if not isinstance(self.identity, RunIdentity) or not isinstance(self.metric, MetricKey):
            raise MetricContractError("样本必须具有运行身份和指标键")
        if type(self.value) not in (int, float) or not isfinite(self.value):
            raise MetricContractError("样本值必须是有限数值")
        for number in (self.numerator, self.denominator):
            if number is not None and type(number) not in (int, float):
                raise MetricContractError("分子和分母必须是数值或 None")
        if self.sample_count is not None and (
            type(self.sample_count) is not int or self.sample_count < 0
        ):
            raise MetricContractError("原始样本数必须为非负整数或 None")


def _unique[T: (MetricValue, WaitGroup)](items: tuple[T, ...], name: str) -> T | None:
    matches = [item for item in items if item.name == name]
    if len(matches) > 1:
        raise MetricContractError(f"指标或等待组重复: {name}")
    return matches[0] if matches else None


def _extract_metric(result: MetricsResult, key: MetricKey) -> MetricValue | None:
    """仅提取指定来源。缺少记录返回 None，记录中的空值保留原始原因。"""
    if result.definition_version != key.definition_version:
        raise MetricContractError("指标定义版本冲突")

    # 直接标量独立于阶段指标集合，没有原始分子、分母和样本数。
    if key.name in _MINUTES or key.name in _SECONDS:
        if key.scope == "clearance":
            value = getattr(result.clearance, key.name)
            reason = result.clearance.incomplete_reason
        else:
            value = getattr(result.timing, key.name)
            reason = result.timing.error
        return MetricValue(key.name, value, None, None, None, key.unit,
                           reason if value is None else None)

    if key.scope == "run":
        metric = _unique(result.run, key.name)
    else:
        phase = result.main if key.scope == "main" else result.clearance.phase_metrics
        if phase is None:
            return None
        if phase.phase != key.scope:
            raise MetricContractError("实际阶段与目标窗口冲突")
        if key.wait_group is None:
            metric = _unique(phase.metrics, key.name)
        else:
            group = _unique(phase.waiting, key.wait_group)
            if group is None:
                return None
            # 同名组也要核对结局、次数和来源，避免混用跨界段与汇总视图。
            if group.window != key.scope or (
                group.episode_kind, group.outcome, group.origin
            ) != _WAIT_GROUPS[key.wait_group]:
                raise MetricContractError("等待组身份或窗口冲突")
            metric = group.duration if key.wait_dimension == "duration" else group.additional_duration

    if metric is not None and (metric.name != key.name or metric.unit != key.unit):
        raise MetricContractError("实际指标名称或单位冲突")
    return metric
