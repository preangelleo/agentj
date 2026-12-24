"""P552 (FEEDBACK #325 ②): which argv is a headless harness run — `claude -p …` / `claude --print …`, `codex exec …` with
allowlisted flags only. busy_native.parse uses it to admit a native `codex exec` launch. Standard library only.
"""
from __future__ import annotations

HARNESSES = ("claude", "codex")


CLAUDE_FLAGS = {"-p": False, "--print": False, "--dangerously-skip-permissions": False, "--permission-mode": True,
                "--output-format": True, "--input-format": True, "--model": True, "--fallback-model": True,
                "--max-turns": True, "--verbose": False, "--add-dir": True, "--allowedTools": True, "--allowed-tools": True,
                "--disallowedTools": True, "--disallowed-tools": True, "--append-system-prompt": True,
                "--include-partial-messages": False}
CODEX_FLAGS = {"--full-auto": False, "--dangerously-bypass-approvals-and-sandbox": False, "--yolo": False, "-C": True,
               "--cd": True, "-o": True, "--output-last-message": True, "-m": True, "--model": True,
               "--skip-git-repo-check": False, "--json": False, "-s": True, "--sandbox": True, "--color": True,
               "--add-dir": True, "--ephemeral": False}


def _flags_ok(args: list, allowed: dict) -> bool:
    i = 0
    while i < len(args):
        a = args[i]
        if a == "-" or not a.startswith("-"):
            i += 1                                  # the prompt (or `-` = read it from stdin)
            continue
        name, eq, _ = a.partition("=")
        if name not in allowed or (eq and not allowed[name]):
            return False
        i += 1 if eq or not allowed[name] else 2
    return True


def _harness(argv: list) -> str | None:
    """`claude -p …` / `codex exec …` with allowlisted flags only (bare names on PATH: a path could be any program)."""
    if not argv or argv[0] not in HARNESSES:
        return None
    if argv[0] == "claude":
        if len(argv) < 2 or not argv[1].startswith("-") or not any(a in ("-p", "--print") for a in argv[1:]):
            return None                             # `claude mcp … -p`, `claude update` …: a subcommand is not a run
        return "claude" if _flags_ok(argv[1:], CLAUDE_FLAGS) else None
    i = 1
    while i < len(argv) and argv[i].startswith("-"):
        i += 1
    if i >= len(argv) or argv[i] not in ("exec", "e") or i + 1 < len(argv) and argv[i + 1] in ("resume", "review", "help"):
        return None
    return "codex" if _flags_ok(argv[1:i], CODEX_FLAGS) and _flags_ok(argv[i + 1:], CODEX_FLAGS) else None
