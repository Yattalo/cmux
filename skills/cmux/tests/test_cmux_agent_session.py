from __future__ import annotations

import importlib.util
import json
import subprocess
from pathlib import Path
from unittest.mock import patch


SCRIPT = Path(__file__).parents[1] / "scripts" / "cmux_agent_session.py"
SPEC = importlib.util.spec_from_file_location("cmux_agent_session", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(MODULE)


def completed(payload: object, returncode: int = 0, stderr: str = ""):
    stdout = payload if isinstance(payload, str) else json.dumps(payload)
    return subprocess.CompletedProcess([], returncode, stdout, stderr)


def topology_runner(created: bool = False):
    calls: list[list[str]] = []

    def run(argv):
        calls.append(list(argv))
        if argv[-1] == "ping":
            return completed("PONG")
        if "list-workspaces" in argv:
            return completed({"workspaces": [{"id": "UUID-1", "ref": "workspace:8"}]})
        if "list-panes" in argv:
            return completed({"panes": [{"ref": "pane:9", "focused": True}]})
        if "new-surface" in argv and created:
            return completed({"workspace_ref": "workspace:8", "pane_ref": "pane:9", "surface_ref": "surface:12", "type": "agentSession"})
        raise AssertionError(argv)

    return run, calls


def test_dry_run_resolves_exact_workspace_without_mutation(tmp_path, capsys):
    runner, calls = topology_runner()
    with patch.object(MODULE.shutil, "which", side_effect=lambda name: f"/bin/{name}"):
        code = MODULE.main(["--workspace", "UUID-1", "--provider", "opencode", "--cwd", str(tmp_path)], runner)
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["success"] is True
    assert payload["applied"] is False
    assert payload["workspace_ref"] == "workspace:8"
    assert not any("new-surface" in call for call in calls)


def test_apply_creates_verified_native_agent_surface(tmp_path, capsys):
    runner, calls = topology_runner(created=True)
    with patch.object(MODULE.shutil, "which", side_effect=lambda name: f"/bin/{name}"):
        code = MODULE.main(["--workspace", "UUID-1", "--provider", "opencode", "--cwd", str(tmp_path), "--apply"], runner)
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["applied"] is True
    assert payload["surface_ref"] == "surface:12"
    assert payload["surface_type"] == "agent-session"
    assert payload["surface_type_raw"] == "agentSession"
    create = next(call for call in calls if "new-surface" in call)
    assert create[create.index("--type") + 1] == "agent-session"
    assert create[create.index("--provider") + 1] == "opencode"


def test_unknown_workspace_is_distinct_failure(tmp_path, capsys):
    runner, _ = topology_runner()
    with patch.object(MODULE.shutil, "which", side_effect=lambda name: f"/bin/{name}"):
        code = MODULE.main(["--workspace", "MISSING", "--provider", "opencode", "--cwd", str(tmp_path)], runner)
    assert code == MODULE.EXIT_WORKSPACE
    payload = json.loads(capsys.readouterr().out)
    assert payload["success"] is False
    assert payload["error"] == "target_not_resolved"
