#!/usr/bin/env python3
"""INTENT: Create and verify a native CMUX agent session in an exact workspace.

SCOPE: Reads CMUX workspace/pane topology and a local working-directory path;
writes CMUX state only when --apply is supplied. It never edits project files,
provider configuration, credentials, or hooks.
REVERSIBILITY: REVERSIBLE by closing the returned surface in CMUX.
USAGE: cmux_agent_session.py --workspace <uuid|ref> --provider opencode \
  --cwd <path> [--pane <ref>] [--focus] [--apply]
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Sequence


EXIT_TRANSPORT = 20
EXIT_WORKSPACE = 21
EXIT_CWD = 22
EXIT_PROVIDER = 23
EXIT_CREATE = 24
EXIT_VERIFY = 25

PROVIDER_BINARIES = {
    "codex": "codex",
    "claude": "claude",
    "opencode": "opencode",
}

Runner = Callable[[Sequence[str]], subprocess.CompletedProcess[str]]


def run_command(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(argv, text=True, capture_output=True, check=False)


def emit(payload: dict[str, Any], exit_code: int = 0) -> int:
    print(json.dumps(payload, ensure_ascii=False, sort_keys=True))
    return exit_code


def fail(code: int, error: str, detail: str, hint: str) -> int:
    print(f"ERROR [{error}]: {detail}. {hint}", file=sys.stderr)
    return emit(
        {"success": False, "error": error, "detail": detail, "hint": hint},
        code,
    )


def decode_json(result: subprocess.CompletedProcess[str], operation: str) -> Any:
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or f"{operation} exit {result.returncode}")
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"{operation} returned invalid JSON: {exc}") from exc


def resolve_workspace(cmux: str, target: str, runner: Runner) -> dict[str, Any]:
    data = decode_json(
        runner([cmux, "--json", "--id-format", "both", "list-workspaces"]),
        "list-workspaces",
    )
    workspaces = data.get("workspaces", []) if isinstance(data, dict) else []
    matches = [
        row for row in workspaces
        if target in {row.get("id"), row.get("ref")}
    ]
    if len(matches) != 1:
        raise LookupError(f"workspace {target!r}: {len(matches)} exact matches")
    return matches[0]


def resolve_pane(cmux: str, workspace: str, requested: str | None, runner: Runner) -> str:
    data = decode_json(
        runner([cmux, "--json", "list-panes", "--workspace", workspace]),
        "list-panes",
    )
    panes = data.get("panes", []) if isinstance(data, dict) else []
    if requested:
        matches = [row for row in panes if requested == row.get("ref")]
        if len(matches) != 1:
            raise LookupError(f"pane {requested!r}: {len(matches)} exact matches")
        return requested
    focused = [row for row in panes if row.get("focused")]
    selected = focused or [row for row in panes if row.get("selected_surface_ref")]
    candidates = selected or panes
    if not candidates:
        raise LookupError("workspace has no pane")
    return str(candidates[0]["ref"])


def build_create_command(
    cmux: str,
    workspace: str,
    pane: str,
    provider: str,
    cwd: Path,
    focus: bool,
) -> list[str]:
    return [
        cmux,
        "--json",
        "new-surface",
        "--type",
        "agent-session",
        "--provider",
        provider,
        "--renderer",
        "react",
        "--workspace",
        workspace,
        "--pane",
        pane,
        "--working-directory",
        str(cwd),
        "--focus",
        "true" if focus else "false",
    ]


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", required=True, help="Exact workspace UUID or workspace:N ref")
    parser.add_argument("--provider", choices=sorted(PROVIDER_BINARIES), required=True)
    parser.add_argument("--cwd", required=True, type=Path)
    parser.add_argument("--pane", help="Exact pane:N ref; defaults to the active pane")
    parser.add_argument("--focus", action="store_true", help="Focus the new surface")
    parser.add_argument("--apply", action="store_true", help="Create the surface; default is dry-run")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None, runner: Runner = run_command) -> int:
    args = parse_args(argv)
    cmux = shutil.which("cmux")
    if not cmux:
        return fail(EXIT_TRANSPORT, "cmux_not_found", "cmux is not on PATH", "Install or expose the CMUX CLI")

    ping = runner([cmux, "ping"])
    if ping.returncode != 0:
        return fail(EXIT_TRANSPORT, "cmux_unreachable", ping.stderr.strip() or "ping failed", "Open CMUX and verify socket automation")

    cwd = args.cwd.expanduser().resolve()
    if not cwd.is_dir():
        return fail(EXIT_CWD, "cwd_invalid", str(cwd), "Pass an existing project directory")

    binary = PROVIDER_BINARIES[args.provider]
    if not shutil.which(binary):
        return fail(EXIT_PROVIDER, "provider_binary_missing", binary, f"Install {binary} or choose another provider")

    try:
        workspace = resolve_workspace(cmux, args.workspace, runner)
        workspace_ref = str(workspace["ref"])
        pane_ref = resolve_pane(cmux, workspace_ref, args.pane, runner)
    except RuntimeError as exc:
        return fail(EXIT_TRANSPORT, "topology_read_failed", str(exc), "Run cmux-diagnostics --include-context")
    except LookupError as exc:
        return fail(EXIT_WORKSPACE, "target_not_resolved", str(exc), "Use an exact workspace UUID/ref and pane ref")

    command = build_create_command(cmux, workspace_ref, pane_ref, args.provider, cwd, args.focus)
    if not args.apply:
        print("DRY-RUN: native agent surface validated; no CMUX state changed.", file=sys.stderr)
        return emit({
            "success": True,
            "applied": False,
            "operation": "create_agent_session",
            "workspace_id": workspace.get("id"),
            "workspace_ref": workspace_ref,
            "pane_ref": pane_ref,
            "provider": args.provider,
            "cwd": str(cwd),
            "command": command,
        })

    print(f"CREATE: {args.provider} agent-session in {workspace_ref}/{pane_ref}", file=sys.stderr)
    result = runner(command)
    try:
        created = decode_json(result, "new-surface")
    except RuntimeError as exc:
        return fail(EXIT_CREATE, "surface_create_failed", str(exc), "Inspect cmux capabilities and provider integration")

    surface_ref = created.get("surface_ref") if isinstance(created, dict) else None
    raw_surface_type = created.get("type") if isinstance(created, dict) else None
    if not surface_ref or raw_surface_type not in {"agent-session", "agentSession"}:
        return fail(EXIT_VERIFY, "surface_not_verified", repr(created), "Close any partial surface and retry after cmux update")

    print(f"CREATED: {surface_ref} ({args.provider})", file=sys.stderr)
    return emit({
        "success": True,
        "applied": True,
        "operation": "create_agent_session",
        "workspace_id": workspace.get("id"),
        "workspace_ref": workspace_ref,
        "pane_ref": created.get("pane_ref", pane_ref),
        "surface_ref": surface_ref,
        "surface_type": "agent-session",
        "surface_type_raw": raw_surface_type,
        "provider": args.provider,
        "cwd": str(cwd),
    })


if __name__ == "__main__":
    raise SystemExit(main())
