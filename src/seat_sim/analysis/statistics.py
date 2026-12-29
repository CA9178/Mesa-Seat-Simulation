"""Statistics 第一阶段的实验身份、计划与运行记录契约。"""

from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import StrEnum

from .metrics import MetricsResult


def _require_text(**values: str) -> None:
    for field, value in values.items():
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field} 必须是非空字符串")


@dataclass(frozen=True, slots=True)
class PairKey:
    experiment_id: str
    comparison_id: str
    scenario_id: str
    seed: int
    demand_id: str

    def __post_init__(self) -> None:
        _require_text(
            experiment_id=self.experiment_id, comparison_id=self.comparison_id,
            scenario_id=self.scenario_id, demand_id=self.demand_id,
        )
        if type(self.seed) is not int:
            raise ValueError("seed 必须是整数主种子")


@dataclass(frozen=True, slots=True)
class RunIdentity:
    run_id: str
    experiment_id: str
    comparison_id: str
    purpose: str
    scenario_id: str
    strategy_id: str
    seed: int
    demand_id: str
    config_id: str
    pair_key: PairKey = field(init=False, repr=False, compare=False)
    strategy_version: str | None = field(default=None, kw_only=True)
    behavior_version: str | None = field(default=None, kw_only=True)

    def __post_init__(self) -> None:
        _require_text(run_id=self.run_id, purpose=self.purpose,
                      strategy_id=self.strategy_id, config_id=self.config_id)
        for name in ("strategy_version", "behavior_version"):
            if getattr(self, name) is not None:
                _require_text(**{name: getattr(self, name)})
        object.__setattr__(self, "pair_key", PairKey(
            self.experiment_id, self.comparison_id, self.scenario_id, self.seed, self.demand_id,
        ))


@dataclass(frozen=True, slots=True)
class ExpectedSlot:
    slot_id: str
    pair_key: PairKey
    purpose: str
    strategy_id: str
    config_id: str
    selected_run_id: str | None = None

    def __post_init__(self) -> None:
        _require_text(slot_id=self.slot_id, purpose=self.purpose,
                      strategy_id=self.strategy_id, config_id=self.config_id)
        if not isinstance(self.pair_key, PairKey):
            raise TypeError("槽位必须提供 PairKey")
        if self.selected_run_id is not None:
            _require_text(selected_run_id=self.selected_run_id)


@dataclass(frozen=True, slots=True)
class ConfigurationApproval:
    """Runner 核对实际配置后登记的允许差异字段。"""

    experiment_id: str
    comparison_id: str
    allowed_strategy_fields: tuple[str, ...]

    def __post_init__(self) -> None:
        _require_text(experiment_id=self.experiment_id, comparison_id=self.comparison_id)
        if isinstance(self.allowed_strategy_fields, str):
            raise TypeError("允许差异字段必须为字段名集合")
        fields = tuple(self.allowed_strategy_fields)
        for field in fields:
            _require_text(field=field)
        if len(fields) != len(set(fields)):
            raise ValueError("批准的策略配置字段重复")
        object.__setattr__(self, "allowed_strategy_fields", fields)


@dataclass(frozen=True, slots=True)
class ExperimentPlan:
    slots: tuple[ExpectedSlot, ...]
    configuration_approvals: tuple[ConfigurationApproval, ...] = ()

    def __post_init__(self) -> None:
        slots = tuple(self.slots)
        approvals = tuple(self.configuration_approvals)
        if not all(isinstance(slot, ExpectedSlot) for slot in slots):
            raise TypeError("计划槽位必须为 ExpectedSlot")
        if not all(isinstance(item, ConfigurationApproval) for item in approvals):
            raise TypeError("计划的配置批准记录类型无效")
        object.__setattr__(self, "slots", slots)
        object.__setattr__(self, "configuration_approvals", approvals)


@dataclass(frozen=True, slots=True)
class ExecutionDiagnostic:
    stage: str
    exception_type: str
    message: str

    def __post_init__(self) -> None:
        _require_text(stage=self.stage, exception_type=self.exception_type)
        if not isinstance(self.message, str):
            raise TypeError("诊断消息必须是字符串")


@dataclass(frozen=True, slots=True)
class ExperimentRecord:
    slot_id: str
    identity: RunIdentity
    metrics: MetricsResult | None = None
    diagnostic: ExecutionDiagnostic | None = None

    def __post_init__(self) -> None:
        _require_text(slot_id=self.slot_id)
        if not isinstance(self.identity, RunIdentity):
            raise TypeError("运行记录必须提供 RunIdentity")
        if self.diagnostic is not None and not isinstance(self.diagnostic, ExecutionDiagnostic):
            raise TypeError("运行诊断必须为 ExecutionDiagnostic")
        if self.metrics is None:
            if self.diagnostic is None:
                raise ValueError("缺少指标的运行必须保留执行诊断")
        elif not isinstance(self.metrics, MetricsResult):
            raise TypeError("指标必须为 MetricsResult")
        elif self.metrics.run_id != self.identity.run_id:
            raise ValueError("运行身份与指标的 run_id 不一致")


class ConflictCode(StrEnum):
    DUPLICATE_RUN_ID = "duplicate_run_id"
    DUPLICATE_SLOT = "duplicate_slot"
    MULTIPLE_SELECTION = "multiple_selection"
    CROSS_SLOT_REUSE = "cross_slot_reuse"
    UNKNOWN_SLOT = "unknown_slot"
    IDENTITY_MISMATCH = "identity_mismatch"
    UNAPPROVED_CONFIGURATION = "unapproved_configuration"
    DUPLICATE_CONFIGURATION_APPROVAL = "duplicate_configuration_approval"
    UNSELECTED_SLOT = "unselected_slot"
    UNKNOWN_SELECTION = "unknown_selection"
    WRONG_SLOT_SELECTION = "wrong_slot_selection"


@dataclass(frozen=True, slots=True)
class PlanConflict:
    code: ConflictCode
    detail: str
    slot_id: str | None = None
    run_id: str | None = None


class PlanValidationError(ValueError):
    def __init__(self, conflicts: Iterable[PlanConflict]) -> None:
        self.conflicts = tuple(conflicts)
        super().__init__("；".join(f"{item.code}: {item.detail}" for item in self.conflicts))


@dataclass(frozen=True, slots=True)
class SlotResolution:
    slot: ExpectedSlot
    attempts: tuple[ExperimentRecord, ...]
    selected: ExperimentRecord | None

    def __post_init__(self) -> None:
        attempts = tuple(self.attempts)
        if not isinstance(self.slot, ExpectedSlot):
            raise TypeError("解析槽位必须为 ExpectedSlot")
        if not all(isinstance(item, ExperimentRecord) for item in attempts):
            raise TypeError("运行尝试必须为 ExperimentRecord")
        if self.selected is not None and not isinstance(self.selected, ExperimentRecord):
            raise TypeError("选定记录必须为 ExperimentRecord 或 None")
        object.__setattr__(self, "attempts", attempts)


@dataclass(frozen=True, slots=True)
class ExperimentResolution:
    slots: tuple[SlotResolution, ...]

    def __post_init__(self) -> None:
        slots = tuple(self.slots)
        if not all(isinstance(item, SlotResolution) for item in slots):
            raise TypeError("槽位解析结果必须为 SlotResolution")
        object.__setattr__(self, "slots", slots)


def _index_plan(plan: ExperimentPlan) -> dict[str, ExpectedSlot]:
    slots: dict[str, ExpectedSlot] = {}
    sides: dict[tuple[PairKey, str], ExpectedSlot] = {}
    selected: dict[str, str] = {}
    by_pair: dict[PairKey, ExpectedSlot] = {}
    approvals: dict[tuple[str, str], ConfigurationApproval] = {}
    conflicts: list[PlanConflict] = []
    for approval in plan.configuration_approvals:
        approval_key = approval.experiment_id, approval.comparison_id
        if approval_key in approvals:
            conflicts.append(PlanConflict(
                ConflictCode.DUPLICATE_CONFIGURATION_APPROVAL, f"配置差异批准重复 {approval_key!r}",
            ))
        approvals[approval_key] = approval
    for slot in plan.slots:
        previous = slots.get(slot.slot_id) or sides.get((slot.pair_key, slot.strategy_id))
        if previous is not None:
            code = (
                ConflictCode.MULTIPLE_SELECTION if slot.selected_run_id and previous.selected_run_id
                else ConflictCode.DUPLICATE_SLOT
            )
            conflicts.append(PlanConflict(code, "同一逻辑槽位被重复声明", slot.slot_id, slot.selected_run_id))
        slots[slot.slot_id] = slot
        sides[slot.pair_key, slot.strategy_id] = slot

        if slot.selected_run_id is not None:
            owner = selected.setdefault(slot.selected_run_id, slot.slot_id)
            if owner != slot.slot_id:
                conflicts.append(PlanConflict(
                    ConflictCode.CROSS_SLOT_REUSE, f"同一运行也被槽位 {owner!r} 选中",
                    slot.slot_id, slot.selected_run_id,
                ))

        reference = by_pair.setdefault(slot.pair_key, slot)
        if reference.purpose != slot.purpose:
            conflicts.append(PlanConflict(
                ConflictCode.IDENTITY_MISMATCH, "同一配对身份不能混用实验用途", slot.slot_id,
            ))
        if reference.config_id != slot.config_id:
            approval = approvals.get((slot.pair_key.experiment_id, slot.pair_key.comparison_id))
            if approval is None or not approval.allowed_strategy_fields:
                conflicts.append(PlanConflict(
                    ConflictCode.UNAPPROVED_CONFIGURATION, "不同配置缺少 Runner 的策略差异批准",
                    slot.slot_id,
                ))
    if conflicts:
        raise PlanValidationError(conflicts)
    return slots


def resolve_experiment(
    plan: ExperimentPlan, records: Iterable[ExperimentRecord]
) -> ExperimentResolution:
    """核对运行归属和显式选择，按计划保留所有槽位及历史尝试。"""
    slots = _index_plan(plan)
    by_run: dict[str, ExperimentRecord] = {}
    attempts: dict[str, list[ExperimentRecord]] = {slot_id: [] for slot_id in slots}
    conflicts: list[PlanConflict] = []
    for record in records:
        identity = record.identity
        rid = identity.run_id
        if rid in by_run:
            conflicts.append(PlanConflict(
                ConflictCode.DUPLICATE_RUN_ID, "物理运行编号重复", record.slot_id, rid,
            ))
            continue
        by_run[rid] = record
        slot = slots.get(record.slot_id)
        if slot is None:
            conflicts.append(PlanConflict(ConflictCode.UNKNOWN_SLOT, "运行指定的槽位不存在", record.slot_id, rid))
            continue
        attempts[slot.slot_id].append(record)
        if (identity.pair_key, identity.strategy_id, identity.purpose) != (
            slot.pair_key, slot.strategy_id, slot.purpose
        ):
            conflicts.append(PlanConflict(
                ConflictCode.IDENTITY_MISMATCH, "运行的配对身份、策略侧或用途与槽位不符",
                slot.slot_id, rid,
            ))
        if identity.config_id != slot.config_id:
            conflicts.append(PlanConflict(
                ConflictCode.UNAPPROVED_CONFIGURATION, "运行的配置编号与获批槽位不符",
                slot.slot_id, rid,
            ))

    resolved = []
    for slot in plan.slots:
        history = attempts[slot.slot_id]
        rid = slot.selected_run_id
        chosen = None
        if rid is None:
            if history:
                conflicts.append(PlanConflict(
                    ConflictCode.UNSELECTED_SLOT, "已有尝试但 Runner 未显式选择", slot.slot_id,
                ))
        else:
            chosen = by_run.get(rid)
            if chosen is None:
                conflicts.append(PlanConflict(
                    ConflictCode.UNKNOWN_SELECTION, "选择的运行编号不存在", slot.slot_id, rid,
                ))
            elif chosen.slot_id != slot.slot_id:
                conflicts.append(PlanConflict(
                    ConflictCode.WRONG_SLOT_SELECTION, "选择的运行属于其他槽位", slot.slot_id, rid,
                ))
        # 保留失败和未选中的尝试，选择结果不按成功状态自动替换。
        resolved.append(SlotResolution(
            slot, tuple(sorted(history, key=lambda row: row.identity.run_id)), chosen,
        ))
    if conflicts:
        raise PlanValidationError(conflicts)
    return ExperimentResolution(tuple(resolved))
