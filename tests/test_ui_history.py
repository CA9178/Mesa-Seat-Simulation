import json
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from seat_sim.experiments.ui_history import delete_ui_run


def _store(path):
    (path / "attempts").mkdir(parents=True)
    (path / "config.json").write_text(json.dumps({"payload": {"experiment_id": path.name}}))
    (path / "manifest.json").write_text("{}")
    return path


def test_protected_paths(tmp_path):
    root = tmp_path / "ui_runs"
    run = _store(root / "ui-S1-20261230045721")
    main = _store(tmp_path / "main")
    for name, allowed in [(run.name, set()), ("../main", {"../main"}), ("main", {"main"})]:
        with pytest.raises(ValueError):
            delete_ui_run(root, name, allowed)
    (run / "notes.txt").touch()
    with pytest.raises(ValueError):
        delete_ui_run(root, run.name, {run.name})
    assert main.exists() and run.exists()


def test_history_controls(tmp_path, monkeypatch):
    monkeypatch.setenv("HISTORY_ADMIN_TOKEN", "test-admin")
    root = tmp_path / "ui_runs"
    runs = [_store(root / f"ui-S1-2026123004572{i}") for i in range(5)]
    main = _store(tmp_path / "main")
    project = Path(__file__).resolve().parents[1]
    at = AppTest.from_string(f"""
import sys
from pathlib import Path
sys.path.insert(0, {str(project)!r})
import app
from unittest.mock import patch
with patch.object(app, 'RESULTS_ROOT', Path({str(tmp_path)!r})), patch.object(app, 'APP_HISTORY_ROOT', Path({str(root)!r})):
    app._render_history_tab()
""", default_timeout=30)
    at.session_state["owned_ui_runs"] = {p.name for p in runs[1:]}
    at.run()
    assert not at.exception
    at.selectbox[0].select("交互运行 / " + runs[1].name).run()
    at.button(key="history_delete").click().run()
    at.button(key="history_cancel").click().run()
    assert runs[1].exists()
    at.button(key="history_delete").click().run()
    at.button(key="history_confirm").click().run()
    assert not runs[1].exists()
    at.multiselect(key="history_multi").set_value([p.name for p in runs[2:4]]).run()
    at.button(key="history_batch").click().run()
    at.button(key="history_confirm").click().run()
    assert not any(p.exists() for p in runs[2:4])
    at.text_input(key="history_password").set_value("wrong").run()
    at.button(key="history_clear").click().run()
    at.button(key="history_confirm").click().run()
    assert not runs[4].exists() and runs[0].exists()
    at.text_input(key="history_password").set_value("test-admin").run()
    at.button(key="history_clear").click().run()
    later = _store(root / "ui-S2-20261230045721000123")
    at.button(key="history_confirm").click().run()
    assert not at.exception
    assert later.exists() and main.exists() and not runs[0].exists()
