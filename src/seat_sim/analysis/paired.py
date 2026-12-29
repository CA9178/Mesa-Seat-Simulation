"""按冻结计划匹配正式运行，输出探索性双侧配对比较。"""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, replace
from math import isfinite
from statistics import mean

from .descriptive import (
    Exclusion, ExclusionReason, MetricKey, SampleGroup, SamplePoint, SummaryCounts,
    SummaryGroupKey, _summarize_group, _validate_level, prepare_samples,
)
from .metrics import Number
from .statistics import ExperimentPlan, ExperimentRecord, PairKey


@dataclass(frozen=True, slots=True, order=True)
class ComparisonGroup:
    experiment_id: str
    comparison_id: str
    scenario_id: str
    purpose: str
    baseline: str
    candidate: str
    baseline_config: str | None
    candidate_config: str | None


@dataclass(frozen=True, slots=True)
class Match:
    key: PairKey
    baseline: SamplePoint | Exclusion | None
    candidate: SamplePoint | Exclusion | None
    history: tuple[Exclusion, ...]

    @property
    def complete(self):
        return isinstance(self.baseline, SamplePoint) and isinstance(self.candidate, SamplePoint)

    @property
    def difference(self):
        """原单位下的有符号差值，缺侧时保留空值。"""
        if self.complete:
            return self.candidate.value - self.baseline.value
        return None

    @property
    def percentage_points(self):
        if self.complete and self.baseline.metric.unit in ("ratio", "student_ratio", "segment_ratio"):
            return self.difference * 100
        return None


def _match(records, metric, baseline, candidate, plan):
    if baseline == candidate or not all(isinstance(s, str) and s.strip() for s in (baseline, candidate)):
        raise ValueError("需要两个不同的策略编号")
    # 全计划只解析一次。历史尝试不能覆盖正式失败或填补空缺。
    groups = prepare_samples(records, metric, plan=plan)
    selected = {}
    history = defaultdict(list)
    for group in groups:
        for point in group.samples:
            selected[point.slot_id] = point
        for exclusion in group.exclusions:
            if exclusion.reason is ExclusionReason.NOT_SELECTED:
                history[exclusion.slot.slot_id].append(exclusion)
            else:
                selected[exclusion.slot.slot_id] = exclusion

    sides = defaultdict(dict)
    configs = {}
    for slot in plan.slots:
        if slot.strategy_id not in (baseline, candidate):
            continue
        key = slot.pair_key
        scope = (key.experiment_id, key.comparison_id, key.scenario_id, slot.purpose)
        side = (scope, slot.strategy_id)
        if configs.setdefault(side, slot.config_id) != slot.config_id:
            raise ValueError(f"同一比较组的策略配置不唯一 {side}")
        sides[scope, key][slot.strategy_id] = slot.slot_id

    matched = defaultdict(list)
    for (scope, key), ids in sides.items():
        group = ComparisonGroup(*scope, baseline, candidate, configs.get((scope, baseline)),
                                configs.get((scope, candidate)))
        left, right = ids.get(baseline), ids.get(candidate)
        row = Match(key, selected.get(left), selected.get(right),
                    tuple(history.get(left, ())) + tuple(history.get(right, ())))
        if row.complete and row.baseline.identity.behavior_version != row.candidate.identity.behavior_version:
            raise ValueError(f"行为版本冲突 {key}")
        matched[group].append(row)
    return {g: tuple(sorted(matched[g], key=lambda r: (r.key.seed, r.key.demand_id)))
            for g in sorted(matched)}


@dataclass(frozen=True, slots=True)
class PairedComparison:
    group: ComparisonGroup
    metric: MetricKey
    pairs: tuple[Match, ...]
    unmatched: tuple[Match, ...]
    baseline_mean: Number | None
    candidate_mean: Number | None
    relative_change: float | None
    mean: Number | None
    variance: Number | None
    std: float | None
    median: Number | None
    confidence_level: float
    confidence_interval: tuple[Number, Number] | None
    interval_reason: str | None
    interval_degenerate: bool
    degrees_of_freedom: int | None
    t_statistic: float | None
    p_value: float | None
    test_reason: str | None
    interval_method: str
    test_method: str = "paired_t_two_sided"
    exploratory: bool = True
    adjustment: str = "none"

    @property
    def n(self):
        return len(self.pairs)

    @property
    def mean_percentage_points(self):
        if self.pairs and self.pairs[0].percentage_points is not None:
            return self.mean * 100
        return None


def _paired_test(summary):
    if summary.n < 2:
        return None, None, "INSUFFICIENT_SAMPLES"
    if summary.interval_degenerate:
        return None, None, "ZERO_DIFFERENCE_VARIANCE"
    try:
        from scipy.stats import t
    except ImportError:
        return None, None, "SCIPY_UNAVAILABLE"
    statistic = summary.mean / summary.standard_error
    # 直接取右尾，避免大统计量下 1 - cdf 的精度损失。
    p = 2 * float(t.sf(abs(statistic), summary.degrees_of_freedom))
    if not isfinite(statistic) or not 0 <= p <= 1:
        return None, None, "NUMERICAL_ERROR"
    return statistic, p, None


def _compare_group(group, metric, rows, level):
    pairs = tuple(row for row in rows if row.complete)
    unmatched = tuple(row for row in rows if not row.complete)
    n = len(pairs)
    left = mean(row.baseline.value for row in pairs) if n else None
    right = mean(row.candidate.value for row in pairs) if n else None
    relative = (right - left) / left if left else None

    # 仅在内部将每个完整对投影成一个等权差值，复用描述统计及区间算法。
    # 原始证据保留在 Match 中，差值不继承候选侧的业务分子分母。
    differences = tuple(
        replace(row.candidate, value=row.difference, numerator=None, denominator=None, sample_count=None)
        for row in pairs
    )
    summary_key = SummaryGroupKey(group.experiment_id, group.purpose, group.scenario_id,
                                  group.candidate, group.candidate_config or group.baseline_config)
    counts = SummaryCounts(n, n, n, 0, 0, n, 0, 0, 0, n, 0, 0)
    summary = _summarize_group(SampleGroup(summary_key, metric, counts, differences, ()), level)
    return PairedComparison(
        group, metric, pairs, unmatched, left, right, relative,
        summary.mean, summary.variance, summary.std, summary.median,
        level, summary.confidence_interval, summary.interval_reason,
        summary.interval_degenerate, summary.degrees_of_freedom,
        *_paired_test(summary), summary.interval_method,
    )


def compare_paired(records: Iterable[ExperimentRecord], metric: MetricKey, *,
                   baseline: str, candidate: str, plan: ExperimentPlan,
                   confidence_level: float = 0.95) -> tuple[PairedComparison, ...]:
    """按实验、比较组、场景及用途返回稳定排序的完整配对和缺失证据。"""
    _validate_level(confidence_level)
    groups = _match(records, metric, baseline, candidate, plan)
    return tuple(_compare_group(g, metric, rows, confidence_level) for g, rows in groups.items())
