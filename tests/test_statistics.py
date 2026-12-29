"""Statistics 第一阶段的实验记录与计划契约测试。"""

from dataclasses import FrozenInstanceError, replace

import pytest

from seat_sim.analysis.collector import SimulationDataCollector
from seat_sim.analysis.metrics import RunStatus, compute_metrics
from seat_sim.analysis.statistics import (
    ConfigurationApproval,
    ConflictCode,
    ExecutionDiagnostic,
    ExpectedSlot,
    ExperimentPlan,
    ExperimentRecord,
    ExperimentResolution,
    PairKey,
    PlanValidationError,
    RunIdentity,
    SlotResolution,
    resolve_experiment,
)
from seat_sim.simulation.model import Arrival, StudyRoomModel


def slot(slot_id="base", strategy="P0", selected=None, config="common", **key_changes):
    identity = dict(experiment_id="study", comparison_id="strategies", scenario_id="room",
                    seed=17, demand_id="demand-17")
    identity.update(key_changes)
    return ExpectedSlot(slot_id, PairKey(**identity), "main", strategy, config, selected)


def execution(run_id, planned, metrics=None, diagnostic=None):
    key = planned.pair_key
    identity = RunIdentity(
        run_id, key.experiment_id, key.comparison_id, planned.purpose, key.scenario_id,
        planned.strategy_id, key.seed, key.demand_id, planned.config_id,
    )
    if metrics is None and diagnostic is None:
        diagnostic = ExecutionDiagnostic("construct", "ValueError", "fixture failed")
    return ExperimentRecord(planned.slot_id, identity, metrics, diagnostic)


def collect_metrics(run_id, *, incomplete=False):
    model = StudyRoomModel(
        scenario_id="room", seed=17, rows=1, columns=1, T=1, L=0,
        arrivals=[Arrival(0, 0, 2 if incomplete else 1, 3)],
    )
    model.initialize()
    while model.running:
        model.advance_one_minute()
    return compute_metrics(SimulationDataCollector(run_id).finalize(model))


def assert_conflict(plan, records, code):
    with pytest.raises(PlanValidationError) as caught:
        resolve_experiment(plan, records)
    assert any(item.code is code for item in caught.value.conflicts)
    return caught.value.conflicts


def test_slot_resolution_freezes_direct_attempts_list():
    planned = slot(selected="chosen")
    chosen = execution("chosen", planned)
    attempts = [chosen]
    result = SlotResolution(planned, attempts, chosen)
    attempts.clear()
    assert result.attempts == (chosen,)
    assert result.selected is chosen
    with pytest.raises(FrozenInstanceError):
        result.attempts = ()
    with pytest.raises(TypeError):
        result.attempts[0] = chosen
    with pytest.raises(TypeError):
        SlotResolution(planned, [[]], chosen)
    with pytest.raises(TypeError):
        SlotResolution([], (chosen,), chosen)
    with pytest.raises(TypeError):
        SlotResolution(planned, (chosen,), [])


def test_experiment_resolution_freezes_direct_slots_list():
    planned = slot(selected="chosen")
    chosen = execution("chosen", planned)
    bucket = SlotResolution(planned, [chosen], chosen)
    slots = [bucket]
    result = ExperimentResolution(slots)
    slots.clear()
    assert result.slots == (bucket,)
    with pytest.raises(FrozenInstanceError):
        result.slots = ()
    with pytest.raises(TypeError):
        result.slots[0] = bucket
    with pytest.raises(TypeError):
        result.slots[0].attempts[0] = chosen
    with pytest.raises(TypeError):
        ExperimentResolution([[]])


def test_true_metrics_and_retry_history_remain_separate():
    planned = slot(selected="run-selected")
    success = collect_metrics("run-selected")
    assert success.status is RunStatus.SUCCESS
    before_model = execution("run-failed", planned)
    chosen = execution("run-selected", planned, success)
    plan = ExperimentPlan((planned,))
    resolved = resolve_experiment(plan, (chosen, before_model))
    assert resolved == resolve_experiment(plan, (before_model, chosen))
    (bucket,) = resolved.slots
    assert bucket.selected == chosen and bucket.attempts == (before_model, chosen)
    assert bucket.attempts[0].diagnostic.stage == "construct"
    assert bucket.selected.metrics == success


def test_explicit_failed_selection_never_substitutes_success():
    planned = slot(selected="failed")
    failure = execution("failed", planned)
    success = execution("successful", planned, collect_metrics("successful"))
    incomplete = execution("unfinished", planned, collect_metrics("unfinished", incomplete=True))
    (bucket,) = resolve_experiment(ExperimentPlan((planned,)), (success, incomplete, failure)).slots
    assert bucket.selected == failure
    assert bucket.attempts == (failure, success, incomplete)
    assert bucket.attempts[-1].metrics.status is RunStatus.INCOMPLETE


def test_frozen_inputs_and_two_unrun_sides_remain_in_plan():
    base = slot()
    candidate = slot("candidate", "P1", config="candidate-config")
    fields = ["policy.holding_minutes"]
    approved = ConfigurationApproval("study", "strategies", fields)
    fields.clear()
    definitions = [base, candidate]
    approvals = [approved]
    plan = ExperimentPlan(definitions, approvals)
    definitions.clear()
    approvals.clear()
    result = resolve_experiment(plan, ())
    assert approved.allowed_strategy_fields == ("policy.holding_minutes",)
    assert tuple(row.slot for row in result.slots) == (base, candidate)
    assert all(row.attempts == () and row.selected is None for row in result.slots)
    assert base.pair_key == candidate.pair_key
    with pytest.raises(FrozenInstanceError):
        base.selected_run_id = "other"
    with pytest.raises(FrozenInstanceError):
        base.pair_key.seed = 18
    with pytest.raises(FrozenInstanceError):
        result.slots[0].selected = execution("other", base)


@pytest.mark.parametrize("field,value", [
    ("experiment_id", "other-study"), ("comparison_id", "other-comparison"),
    ("scenario_id", "other-room"), ("seed", 18), ("demand_id", "different-demand"),
    ("strategy_id", "P2"), ("purpose", "sensitivity"),
])
def test_exact_pair_identity_and_slot_side_are_validated(field, value):
    planned = slot(selected="run")
    attempt = execution("run", planned)
    changed = replace(attempt, identity=replace(attempt.identity, **{field: value}))
    if field in ("strategy_id", "purpose"):
        assert changed.identity.pair_key == planned.pair_key
    else:
        assert changed.identity.pair_key != planned.pair_key
    conflicts = assert_conflict(ExperimentPlan((planned,)), (changed,), ConflictCode.IDENTITY_MISMATCH)
    assert conflicts[0].slot_id == planned.slot_id and conflicts[0].run_id == "run"


def test_configuration_difference_requires_scoped_approval_and_exact_ids():
    base = slot(selected="base-run")
    candidate = slot("candidate", "P1", selected="candidate-run", config="alternative")
    records = (execution("base-run", base), execution("candidate-run", candidate))
    assert_conflict(ExperimentPlan((base, candidate)), records, ConflictCode.UNAPPROVED_CONFIGURATION)
    wrong_scope = ConfigurationApproval("study", "another-comparison", ("policy.holding",))
    assert_conflict(ExperimentPlan((base, candidate), (wrong_scope,)), records,
                    ConflictCode.UNAPPROVED_CONFIGURATION)
    approved = replace(wrong_scope, comparison_id="strategies")
    plan = ExperimentPlan((base, candidate), (approved,))
    assert tuple(row.selected for row in resolve_experiment(plan, records).slots) == records
    changed = replace(records[1], identity=replace(records[1].identity, config_id="unapproved"))
    assert_conflict(plan, (records[0], changed), ConflictCode.UNAPPROVED_CONFIGURATION)


def test_same_seed_distinct_demand_stays_in_distinct_expected_pairs():
    base = slot()
    candidate = slot("candidate", "P1", demand_id="other-demand")
    resolved = resolve_experiment(ExperimentPlan((base, candidate)), ())
    assert resolved.slots[0].slot.pair_key.seed == resolved.slots[1].slot.pair_key.seed
    assert resolved.slots[0].slot.pair_key != resolved.slots[1].slot.pair_key


def test_same_pair_does_not_mix_experiment_purposes():
    base = slot()
    candidate = replace(slot("candidate", "P1"), purpose="sensitivity")
    assert_conflict(ExperimentPlan((base, candidate)), (), ConflictCode.IDENTITY_MISMATCH)


def test_duplicate_approval_cannot_silently_override_allowed_fields():
    approved = ConfigurationApproval("study", "strategies", ("policy.holding",))
    conflicting = replace(approved, allowed_strategy_fields=("arrival.rate",))
    assert_conflict(
        ExperimentPlan((slot(),), (approved, conflicting)), (),
        ConflictCode.DUPLICATE_CONFIGURATION_APPROVAL,
    )


def test_duplicate_run_id_across_slots_is_rejected():
    base = slot(selected="shared")
    candidate = slot("candidate", "P1")
    records = (execution("shared", base), execution("shared", candidate))
    assert_conflict(ExperimentPlan((base, candidate)), records, ConflictCode.DUPLICATE_RUN_ID)


@pytest.mark.parametrize("count", [1, 2])
def test_existing_attempts_require_explicit_selection(count):
    planned = slot()
    history = tuple(execution(f"run-{i}", planned) for i in range(count))
    assert_conflict(ExperimentPlan((planned,)), history, ConflictCode.UNSELECTED_SLOT)
    assert len(history) == count and all(record.diagnostic is not None for record in history)


@pytest.mark.parametrize("alias", ["base", "same-logical-slot"])
def test_multiple_selections_in_one_logical_slot_are_rejected(alias):
    base = slot(selected="first")
    repeated = replace(base, slot_id=alias, selected_run_id="second")
    assert_conflict(ExperimentPlan((base, repeated)), (), ConflictCode.MULTIPLE_SELECTION)


def test_cross_slot_reuse_is_rejected():
    base = slot(selected="shared")
    candidate = slot("candidate", "P1", selected="shared")
    assert_conflict(ExperimentPlan((base, candidate)), (execution("shared", base),),
                    ConflictCode.CROSS_SLOT_REUSE)


def test_selected_run_must_exist_and_belong_to_its_declared_slot():
    base = slot(selected="candidate-run")
    candidate = slot("candidate", "P1")
    assert_conflict(ExperimentPlan((base, candidate)), (), ConflictCode.UNKNOWN_SELECTION)
    assert_conflict(ExperimentPlan((base, candidate)), (execution("candidate-run", candidate),),
                    ConflictCode.WRONG_SLOT_SELECTION)
    assert_conflict(ExperimentPlan((base,)), (execution("candidate-run", candidate),),
                    ConflictCode.UNKNOWN_SLOT)


def test_missing_identity_and_inconsistent_metric_record_are_rejected():
    planned = slot()
    identity = execution("known", planned).identity
    with pytest.raises(ValueError, match="demand_id"):
        replace(identity, demand_id=" ")
    with pytest.raises(ValueError, match="seed"):
        replace(identity, seed=True)
    with pytest.raises(ValueError, match="run_id"):
        ExperimentRecord(planned.slot_id, identity, collect_metrics("different-id"))
    with pytest.raises(ValueError, match="诊断"):
        ExperimentRecord(planned.slot_id, identity)
