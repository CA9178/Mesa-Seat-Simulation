import json
import stat
import os
import subprocess
import sys
from dataclasses import replace

import pytest

from seat_sim.analysis.descriptive import MetricKey
from seat_sim.config import AbsenceSpec, DemandSpec, ExperimentConfig, ReservationDemandSpec, ScenarioConfig
from seat_sim.experiments import persistence as p, runner
from seat_sim.experiments.persistence import ExperimentStore, PersistenceError
from seat_sim.simulation.model import Arrival, ReservationSnapshot, ReservationDecision
from seat_sim.simulation.reservation import ReservationRules
from seat_sim.simulation.seat import SeatState


def config(strategies=("P0",), seeds=(1, 2)):
    scenes = tuple(ScenarioConfig(
        "shared", strategy, 1, 1, 4, 8, DemandSpec(arrivals=[Arrival("1", 1, 2, 3)]),
        AbsenceSpec(1, [(2, 1)]), "fixture", "test", "v1",
        holding_limit_minutes=1 if strategy in ("P1", "P3") else None,
        reservation_demand=ReservationDemandSpec(1, [(1, 1)], 0, 1, [(1, 1)]),
        reservation=ReservationRules(1, 1) if strategy in ("P2", "P3") else None,
    ) for strategy in strategies)
    key = MetricKey("utilization_rate", "main", "ratio", "V1.2")
    return ExperimentConfig("test", "pair", "test", scenes, seeds, (key,))


@pytest.fixture
def store(tmp_path):
    return ExperimentStore.create(tmp_path, config())


def test_round_trip_four_strategies(tmp_path):
    cfg = config(("P0", "P1", "P2", "P3"), (4,))
    store = ExperimentStore.create(tmp_path, cfg)
    assert store.load_batch().plan == runner.build_plan(cfg)
    batch = runner.run_batch(cfg)
    saved = store.save_batch(batch, 0)
    assert store.save_batch(batch, 0) == saved
    restored = ExperimentStore.open(tmp_path, cfg).load_batch()
    assert restored == batch
    assert runner.summarize_batch(batch) == runner.summarize_batch(restored)
    data = restored.outcomes[-1].data
    assert isinstance(data.intervals[0].snapshot, ReservationSnapshot)
    assert data.intervals[0].snapshot.seats[0].state is SeatState.RESERVED
    assert any(isinstance(e, ReservationDecision) for e in data.events)


def test_selection_history(store):
    m = store.resume()
    sid = m.plan.slots[0].slot_id
    old = m.plan.slots[0].selected_run_id
    retried = store.retry(sid)
    new = retried.attempts[-1].run_id
    assert old != new and retried.plan == m.plan
    with pytest.raises(PersistenceError):
        store.select_run(m.plan.slots[1].slot_id, new, "wrong")
    store.select_run(sid, new, "reviewed")
    restored = ExperimentStore.open(store.root)
    event = restored.inspect().selection_history[-1]
    assert (event.old_run_id, event.new_run_id, event.reason) == (old, new, "reviewed")
    assert len(restored.load_batch().outcomes) == 3
    assert restored.load_outcome(old) == store.load_outcome(old)
    assert restored.resume().plan.slots[0].selected_run_id == new


def test_conflict(store):
    m = store.resume()
    batch = store.load_batch()
    with pytest.raises(PersistenceError):
        ExperimentStore.create(store.root, config(seeds=(9,)))
    altered = replace(batch.outcomes[0], demand_digest="bad")
    with pytest.raises(PersistenceError):
        store.save_batch(replace(batch, outcomes=(altered, batch.outcomes[1])), m.revision)
    assert store.load_batch() == batch


def partial(store):
    first, second = store.inspect().pending_slots
    store.resume([first])
    saved = store.load_batch().outcomes[0]
    return saved, second


@pytest.mark.parametrize("point", ["sync", "link", "after_link", "replace", "after_replace"])
def test_crash_boundaries(store, monkeypatch, point):
    saved, second = partial(store)
    target = {"sync": "fsync", "link": "link", "after_link": "link"}.get(point, "replace")
    original = getattr(os, target)
    calls = []

    def fault(*args):
        # 第二槽预留和 RUNNING 清单成功后，故障发生在结果写入或最后的清单切换。
        if target == "fsync" and stat.S_ISDIR(os.fstat(args[0]).st_mode):
            return original(*args)
        calls.append(1)
        if len(calls) == (1 if target == "link" else 3):
            if point.startswith("after"):
                original(*args)
            raise OSError("crash")
        return original(*args)

    with monkeypatch.context() as patch:
        patch.setattr(os, target, fault)
        with pytest.raises(OSError, match="crash"):
            store.resume()
    reopened = ExperimentStore.open(store.root)
    assert reopened.load_batch().outcomes[0] == saved
    before = reopened.inspect()
    active = before.attempts[-1]
    if point in ("after_link", "replace"):
        assert active.status == "RUNNING" and reopened._path(active.run_id).exists()
    monkeypatch.setattr(runner, "run_one", lambda *a, **k: pytest.fail("unexpected rerun"))
    recovered = reopened.resume()
    assert reopened.recover() == recovered
    assert reopened.load_batch().outcomes[0] == saved
    if point in ("sync", "link"):
        assert recovered == before and active.status == "RUNNING"
        with pytest.raises(PersistenceError):
            reopened.retry(second)
    else:
        assert len(reopened.load_batch().outcomes) == 2
        assert recovered.plan.slots[1].selected_run_id == active.run_id


def test_manual_confirmation(store, monkeypatch):
    saved, second = partial(store)

    def interrupt(*a, **k):
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(runner, "run_one", interrupt)
        with pytest.raises(KeyboardInterrupt):
            store.resume()
    unknown = store.recover().attempts[-1]
    assert unknown.status == "RUNNING"
    store.acknowledge_interruption(unknown.run_id, "process terminated")
    assert store.resume().attempts[-1].status == "INTERRUPTED"
    m = store.retry(second)
    assert m.attempts[-1].run_id != unknown.run_id
    assert m.plan.slots[-1].selected_run_id == m.attempts[-1].run_id
    assert m.attempts[-2].reason == "process terminated"
    assert store.load_batch().outcomes[0] == saved
    assert store.save_batch(store.load_batch(), m.revision) == m


@pytest.mark.parametrize("damage", ["missing", "truncated", "digest", "schema", "unknown", "duplicate"])
def test_corruption_rejected(store, damage):
    m = store.resume()
    prior = store._path(m.attempts[0].run_id)
    old = prior.read_bytes()
    path = store._path(m.attempts[-1].run_id)
    if damage == "missing":
        path.unlink()
    elif damage == "digest":
        path.write_bytes(path.read_bytes() + b" ")
    else:
        path = store.root / "manifest.json"
        obj = json.loads(path.read_bytes())
        if damage == "schema":
            obj["schema_version"] = 99
        if damage == "unknown":
            obj["extra"] = 1
        raw = json.dumps(obj)
        if damage == "truncated":
            raw = raw[:20]
        if damage == "duplicate":
            raw = '{"kind":"manifest",' + raw[1:]
        path.write_text(raw, encoding="utf8")
    with pytest.raises((PersistenceError, FileNotFoundError)):
        ExperimentStore.open(store.root)
    assert prior.read_bytes() == old


def child(store, body):
    program = """import os, sys
from pathlib import Path
sys.path.insert(0, 'src')
from seat_sim.experiments.persistence import ExperimentStore, _writer
root = Path(sys.argv[1])
""" + body
    return subprocess.run([sys.executable, "-B", "-c", program, str(store.root)],
                          capture_output=True, check=False)


def test_process_exit_and_lock(store):
    saved, _ = partial(store)
    with p._writer(store.root):
        result = child(store, "ExperimentStore.open(root).resume()")
        assert result.returncode and b"PersistenceError" in result.stderr
    result = child(store, "with _writer(root): os._exit(7)")
    assert result.returncode == 7
    result = child(store, "ExperimentStore.open(root).resume()")
    assert result.returncode == 0, result.stderr
    reopened = ExperimentStore.open(store.root)
    assert reopened.load_batch().outcomes[0] == saved
    assert len(reopened.load_batch().outcomes) == 2


def test_failed_and_incomplete_no_auto_retry(tmp_path, monkeypatch):
    cfg = config(seeds=(1, 2, 3, 4))
    cfg = replace(cfg, scenarios=(replace(cfg.scenarios[0], L=0),))
    store = ExperimentStore.create(tmp_path, cfg)
    ids = store.inspect().pending_slots

    def fail(*args):
        raise RuntimeError("injected")

    store.resume(ids[:1])
    with monkeypatch.context() as patch:
        patch.setattr(runner.StudyRoomModel, "_record_minute", fail)
        store.resume(ids[1:2])
    with monkeypatch.context() as patch:
        patch.setattr(runner, "generate_demand", fail)
        store.resume(ids[2:3])
    restored = ExperimentStore.open(tmp_path)
    assert restored.inspect().pending_slots == ids[3:]
    assert [a.status for a in restored.inspect().attempts] == ["INCOMPLETE", "FAILED", "FAILED"]
    assert restored.load_batch().records[2].metrics is None
    assert restored.load_batch().outcomes[2].diagnostics
    assert restored.resume(ids[:3]) == restored.inspect()
    assert len(restored.load_batch().records) == 3


def test_safe_file_names_and_stale_revision(store):
    first = store.inspect().plan.slots[0]
    out = runner.run_one(store.config.scenarios[0], first, run_id="../bad/name")
    plan = replace(store.inspect().plan, slots=(replace(first, selected_run_id="../bad/name"),
                                               store.inspect().plan.slots[1]))
    batch = runner.BatchResult(store.config, plan, (out,))
    with pytest.raises(PersistenceError):
        store.save_batch(batch, 2)
    store.save_batch(batch, 0)
    assert store.load_outcome("../bad/name") == out
    assert store._path("../bad/name").parent == store.root / "attempts"


def test_digest_conflict_even_with_valid_file_checksum(store):
    saved, second = partial(store)
    slot = store.inspect().plan.slots[1]
    other = runner.run_one(store.config.scenarios[0], slot)
    bad = replace(other, demand_digest="0" * 64)
    plan = replace(store.inspect().plan, slots=(store.inspect().plan.slots[0],
                   replace(slot, selected_run_id=other.record.identity.run_id)))
    with pytest.raises(PersistenceError, match="摘要"):
        store.save_batch(runner.BatchResult(store.config, plan, (saved, bad)), store.inspect().revision)
    assert store.load_batch().outcomes == (saved,)


def test_half_written_attempt(store, monkeypatch):
    saved, sid = partial(store)
    create = p.tempfile.NamedTemporaryFile

    def temp(**kwargs):
        f = create(**kwargs)
        if kwargs["dir"] == store.root / "attempts":
            write = f.write

            def partial_write(raw):
                write(raw[:len(raw) // 2])
                raise OSError("partial write")

            f.write = partial_write
        return f

    with monkeypatch.context() as patch:
        patch.setattr(p.tempfile, "NamedTemporaryFile", temp)
        with pytest.raises(OSError, match="partial write") as error:
            store.resume()
    m = ExperimentStore.open(store.root).recover()
    assert m.attempts[-1].status == "RUNNING"
    assert m.attempts[-1].slot_id == sid
    assert error.value.outcome.record.identity.run_id == m.attempts[-1].run_id
    assert not store._path(m.attempts[-1].run_id).exists()
    assert store.load_batch().outcomes == (saved,)


def test_multiple_selection_changes_are_append_only(store):
    m = store.resume()
    slot = m.plan.slots[0]
    retry = store.retry(slot.slot_id)
    alternate = retry.attempts[-1].run_id
    store.select_run(slot.slot_id, alternate, "review")
    store.select_run(slot.slot_id, slot.selected_run_id, "restore")
    history = ExperimentStore.open(store.root).inspect().selection_history
    assert history[:-2] == m.selection_history
    assert [(e.old_run_id, e.new_run_id) for e in history[-2:]] == [
        (slot.selected_run_id, alternate), (alternate, slot.selected_run_id)
    ]


def test_unindexed_import_is_idempotent(store, monkeypatch):
    saved, sid = partial(store)
    existing = store.load_batch()
    other = runner.run_one(store.config.scenarios[0], existing.plan.slots[1])
    plan = replace(existing.plan, slots=(existing.plan.slots[0],
                   replace(existing.plan.slots[1], selected_run_id=other.record.identity.run_id)))
    batch = runner.BatchResult(store.config, plan, (saved, other))
    revision = store.inspect().revision
    with monkeypatch.context() as patch:
        def fail(*args):
            raise OSError("manifest")
        patch.setattr(os, "replace", fail)
        with pytest.raises(OSError):
            store.save_batch(batch, revision)
    assert store.recover().pending_slots == (sid,)
    assert store.load_batch() == existing
    store.save_batch(batch, revision)
    assert store.load_batch() == batch
