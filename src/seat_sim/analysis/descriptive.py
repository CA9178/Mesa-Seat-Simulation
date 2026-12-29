"""单次运行的冻结样本契约及 V1.2 指标读取。"""

import statistics as stats
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import KW_ONLY, dataclass, field
from enum import StrEnum
from math import isfinite, sqrt

from .metrics import RESERVATION_EVENTS, MetricsResult, MetricValue, Number, RunStatus, WaitGroup
from .statistics import (
    ExecutionDiagnostic, ExpectedSlot, ExperimentPlan, ExperimentRecord,
    RunIdentity, SlotResolution, resolve_experiment,
)


class MetricContractError(ValueError):
    """指标键或实际数据与指标定义冲突。"""


# 在读取前校验窗口和单位，即使该次运行没有产生相应的阶段记录。
_OUTCOMES = {
    **dict.fromkeys(RESERVATION_EVENTS, "events"),
    "completed_students": "students", "abandoned_students": "students",
    "exited_students": "students", "student_abandonment_rate": "student_ratio",
    "wait_segment_abandonment_rate": "segment_ratio",
    "hold_expired_students": "students",
}
_PHASE = {
    **_OUTCOMES,
    **dict.fromkeys(("utilization_rate", "occupancy_rate", "held_idle_rate",
                     "reserved_idle_rate", "congestion_rate"), "ratio"),
    **dict.fromkeys(("free_seat_minutes", "learning_seat_minutes", "held_seat_minutes",
                     "reserved_seat_minutes"), "seat_minutes"),
    **dict.fromkeys(("mean_queue_length", "max_queue_length", "unfinished_students",
                     "remaining_queue", "remaining_waiting", "remaining_learning",
                     "remaining_away", "remaining_away_without_seat"), "students"),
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


@dataclass(frozen=True, slots=True, order=True)
class SummaryGroupKey:
    experiment_id: str
    purpose: str
    scenario_id: str
    strategy_id: str
    config_id: str


class ExclusionReason(StrEnum):
    NOT_RUN = "not_run"
    NOT_SELECTED = "not_selected"
    EXECUTION_FAILED = "execution_failed"
    FAILED = "failed"
    INCOMPLETE = "incomplete"
    METRIC_MISSING = "metric_missing"
    METRIC_UNAVAILABLE = "metric_unavailable"
    NON_FINITE = "non_finite"
    INVALID_NUMERIC_TYPE = "invalid_numeric_type"


@dataclass(frozen=True, slots=True)
class Exclusion:
    slot: ExpectedSlot
    identity: RunIdentity | None
    reason: ExclusionReason
    status: RunStatus | None
    diagnostic: ExecutionDiagnostic | None
    detail: str | None

    @property
    def run_id(self) -> str | None:
        return self.identity.run_id if self.identity else None


@dataclass(frozen=True, slots=True)
class SummaryCounts:
    planned_count: int
    attempt_count: int
    selected_count: int
    unrun_count: int
    unselected_attempt_count: int
    success_count: int
    failed_count: int
    incomplete_count: int
    execution_failed_count: int
    valid_count: int
    missing_count: int
    invalid_count: int

    def __post_init__(self) -> None:
        if (self.planned_count != self.selected_count + self.unrun_count
                or self.attempt_count != self.selected_count + self.unselected_attempt_count
                or self.selected_count != self.success_count + self.failed_count
                + self.incomplete_count + self.execution_failed_count
                or self.success_count != self.valid_count + self.missing_count + self.invalid_count):
            raise ValueError("分组计数不守恒")


@dataclass(frozen=True, slots=True)
class SampleGroup:
    group: SummaryGroupKey
    metric: MetricKey
    counts: SummaryCounts
    samples: tuple[SamplePoint, ...]
    exclusions: tuple[Exclusion, ...]

    def __post_init__(self) -> None:
        for name, kind in (("samples", SamplePoint), ("exclusions", Exclusion)):
            items = tuple(getattr(self, name))
            if not all(isinstance(item, kind) for item in items):
                raise TypeError(f"{name} 成员类型错误")
            object.__setattr__(self, name, items)


class DemandReuseError(ValueError):
    """同一摘要跨比较组复用了需求，无法确认运行独立性。"""


def _classify(row: SlotResolution, record: ExperimentRecord,
              metric: MetricKey) -> SamplePoint | Exclusion:
    result = record.metrics
    status = result.status if result is not None else None

    def exclude(reason: ExclusionReason, detail: str | None = None) -> Exclusion:
        if result is not None and result.failure:
            failure = result.failure
            detail = (f"minute={failure.minute}, stage={failure.stage}, "
                      f"{failure.exception_type}: {failure.message}")
        elif status is RunStatus.INCOMPLETE:
            detail = result.clearance.incomplete_reason
        return Exclusion(row.slot, record.identity, reason, status, record.diagnostic, detail)

    # 历史尝试保留原状态及诊断，不能替换正式选择或增加正式失败数。
    if record is not row.selected:
        return exclude(ExclusionReason.NOT_SELECTED)
    if result is None:
        return exclude(ExclusionReason.EXECUTION_FAILED)
    if status is RunStatus.FAILED:
        return exclude(ExclusionReason.FAILED)
    if status is RunStatus.INCOMPLETE:
        return exclude(ExclusionReason.INCOMPLETE)
    if status is not RunStatus.SUCCESS:
        raise MetricContractError("未知运行状态")

    try:
        item = _extract_metric(result, metric)
    except MetricContractError as exc:
        exc.add_note(
            f"slot_id={row.slot.slot_id}, run_id={record.identity.run_id}, metric={metric!r}"
        )
        raise
    if item is None:
        return exclude(ExclusionReason.METRIC_MISSING)
    if item.value is None:
        return exclude(ExclusionReason.METRIC_UNAVAILABLE, item.availability_reason)
    if type(item.value) not in (int, float):
        return exclude(ExclusionReason.INVALID_NUMERIC_TYPE, type(item.value).__name__)
    if not isfinite(item.value):
        return exclude(ExclusionReason.NON_FINITE, str(item.value))
    return SamplePoint(row.slot.slot_id, record.identity, metric, item.value,
                       item.numerator, item.denominator, item.sample_count)


def _prepare_group(group: SummaryGroupKey, metric: MetricKey,
                   rows: list[SlotResolution]) -> SampleGroup:
    samples = []
    exclusions = []
    demands: dict[str, SamplePoint] = {}
    selected = success = attempts = 0
    for row in sorted(rows, key=lambda r: r.slot.slot_id):
        if row.selected is None:
            exclusions.append(Exclusion(row.slot, None, ExclusionReason.NOT_RUN, None, None, None))
            continue
        selected += 1
        attempts += len(row.attempts)
        if row.selected.metrics is not None and row.selected.metrics.status is RunStatus.SUCCESS:
            success += 1
        # 第一阶段已按 run_id 排序并校验唯一性。
        for record in row.attempts:
            item = _classify(row, record, metric)
            if isinstance(item, Exclusion):
                exclusions.append(item)
                continue
            # 仅同一摘要内的有效样本参与独立性检查，不能只凭 seed 判重。
            identity = item.identity
            prior = demands.setdefault(identity.demand_id, item)
            if prior.identity.comparison_id != identity.comparison_id:
                raise DemandReuseError(
                    f"跨比较组复用需求 {identity.demand_id}: "
                    f"{prior.identity.comparison_id}/{prior.slot_id}/{prior.identity.run_id} 与 "
                    f"{identity.comparison_id}/{item.slot_id}/{identity.run_id}"
                )
            samples.append(item)

    reasons = Counter(entry.reason for entry in exclusions)
    counts = SummaryCounts(
        planned_count=len(rows), attempt_count=attempts, selected_count=selected,
        unrun_count=reasons[ExclusionReason.NOT_RUN],
        unselected_attempt_count=reasons[ExclusionReason.NOT_SELECTED],
        success_count=success, failed_count=reasons[ExclusionReason.FAILED],
        incomplete_count=reasons[ExclusionReason.INCOMPLETE],
        execution_failed_count=reasons[ExclusionReason.EXECUTION_FAILED],
        valid_count=len(samples),
        missing_count=reasons[ExclusionReason.METRIC_MISSING] + reasons[ExclusionReason.METRIC_UNAVAILABLE],
        invalid_count=reasons[ExclusionReason.NON_FINITE] + reasons[ExclusionReason.INVALID_NUMERIC_TYPE],
    )
    return SampleGroup(group, metric, counts, tuple(samples), tuple(exclusions))


def prepare_samples(records: Iterable[ExperimentRecord], metric: MetricKey, *,
                    plan: ExperimentPlan) -> tuple[SampleGroup, ...]:
    """按计划保留所有组，返回单项指标的正式样本、排除记录与计数。"""
    resolution = resolve_experiment(plan, records)
    groups: dict[SummaryGroupKey, list[SlotResolution]] = defaultdict(list)
    for row in resolution.slots:
        slot = row.slot
        key = SummaryGroupKey(slot.pair_key.experiment_id, slot.purpose,
                              slot.pair_key.scenario_id, slot.strategy_id, slot.config_id)
        groups[key].append(row)
    return tuple(_prepare_group(key, metric, groups[key]) for key in sorted(groups))


def _validate_level(level: float) -> None:
    if type(level) not in (float, int) or not 0 < level < 1:
        raise ValueError("confidence_level 必须是 0 与 1 之间的有限实数")


@dataclass(frozen=True, slots=True)
class DescriptiveSummary(SampleGroup):
    """保留原分组、样本与排除证据的运行间描述统计。"""

    mean: Number | None
    variance: Number | None
    std: float | None
    median: Number | None
    confidence_level: float = 0.95
    confidence_interval: tuple[Number, Number] | None = field(init=False, default=None)
    interval_reason: str | None = field(init=False, default=None)
    interval_method: str = field(init=False, default="student_t_two_sided")
    critical_value: float | None = field(init=False, default=None)

    def __post_init__(self) -> None:
        SampleGroup.__post_init__(self)
        _validate_level(self.confidence_level)
        if self.n < 2:
            reason = "NO_SAMPLES" if self.n == 0 else "INSUFFICIENT_SAMPLES"
            object.__setattr__(self, "interval_reason", reason)
            return
        if self.interval_degenerate:
            object.__setattr__(self, "confidence_interval", (self.mean, self.mean))
            return

        # 仅正方差样本需要分位数，缺少可选依赖时保留全部描述统计。
        try:
            from scipy.stats import t
        except ImportError:
            object.__setattr__(self, "interval_reason", "SCIPY_UNAVAILABLE")
            return

        critical = float(t.ppf((1 + self.confidence_level) / 2, self.degrees_of_freedom))
        if not isfinite(critical) or critical <= 0:
            object.__setattr__(self, "interval_reason", "NUMERICAL_ERROR")
            return
        half_width = critical * self.standard_error
        lower, upper = self.mean - half_width, self.mean + half_width
        if not (isfinite(lower) and isfinite(upper) and lower <= upper):
            object.__setattr__(self, "interval_reason", "NUMERICAL_ERROR")
            return
        object.__setattr__(self, "critical_value", critical)
        object.__setattr__(self, "confidence_interval", (lower, upper))

    @property
    def n(self) -> int:
        return self.counts.valid_count

    @property
    def degrees_of_freedom(self) -> int | None:
        return self.n - 1 if self.n else None

    @property
    def interval_degenerate(self) -> bool:
        return self.n >= 2 and self.variance == 0

    @property
    def standard_error(self) -> float | None:
        return self.std / sqrt(self.n) if self.n >= 2 else None


def _summarize_group(group: SampleGroup, confidence_level: float = 0.95) -> DescriptiveSummary:
    # 每次有效运行只贡献一个值，原运行的分子、分母和内部样本数仅用于追溯。
    values = tuple(point.value for point in group.samples)
    variance = stats.variance(values) if len(values) >= 2 else None
    return DescriptiveSummary(
        group=group.group, metric=group.metric, counts=group.counts,
        samples=group.samples, exclusions=group.exclusions,
        mean=stats.mean(values) if values else None,
        variance=variance,
        std=sqrt(variance) if variance is not None else None,
        median=stats.median(values) if values else None,
        confidence_level=confidence_level,
    )


def summarize_runs(records: Iterable[ExperimentRecord], metric: MetricKey, *,
                   plan: ExperimentPlan, confidence_level: float = 0.95) -> tuple[DescriptiveSummary, ...]:
    """按阶段 B 的确定顺序汇总单项指标，保留无有效样本的计划组。"""
    _validate_level(confidence_level)
    groups = prepare_samples(records, metric, plan=plan)
    return tuple(_summarize_group(group, confidence_level) for group in groups)
