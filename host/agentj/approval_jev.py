"""Small helpers shared by the harness adapters: a no-redirect POST transport, the last owner prompt and assistant
plan read from a Claude Code transcript (shown on a relayed native card), and the `cd <cwd> && …` form of a command."""
from __future__ import annotations

import contextlib
import json
import os
import shlex

MAX_TEXT = 1500


def urllib_transport(url: str, headers: dict, body: bytes, timeout: float) -> tuple[int, bytes]:
    import urllib.error
    import urllib.request

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args):
            return None
    req = urllib.request.Request(url, data=body, method="POST", headers=headers)
    try:
        with urllib.request.build_opener(NoRedirect).open(req, timeout=timeout) as r:
            return r.status, r.read(65537)
    except urllib.error.HTTPError as e:
        return e.code, b""


def transcript_context(path, limit: int = 512 * 1024) -> dict:
    """Claude Code transcript (JSONL) → {"owner": the last real user prompt, "plan": the assistant's text after it}.
    Only a .jsonl under ~/.claude/projects is read (the path comes from the hook event); anything else → {}."""
    try:
        from pathlib import Path
        p = Path(str(path)).expanduser().resolve()
        root = (Path.home() / ".claude" / "projects").resolve()
        if p.suffix != ".jsonl" or root not in p.parents or not p.is_file():
            return {}
        with open(p, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - limit))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except (OSError, ValueError):
        return {}
    plan: list[str] = []
    for line in reversed(lines):
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        msg = ev.get("message") if isinstance(ev, dict) else None
        if not isinstance(msg, dict):
            continue
        content = msg.get("content")
        if msg.get("role") == "assistant" and isinstance(content, list):
            texts = [b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"]
            if any(t.strip() for t in texts):
                plan.insert(0, "\n".join(texts))
        elif msg.get("role") == "user" and not ev.get("isMeta"):
            if isinstance(content, str) and content.strip():
                return {"owner": content, "plan": "\n".join(plan)[-MAX_TEXT:]}
            if isinstance(content, list):
                texts = [b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"]
                if any(t.strip() for t in texts) and not any(isinstance(b, dict) and b.get("type") == "tool_result"
                                                             for b in content):
                    return {"owner": "\n".join(texts), "plan": "\n".join(plan)[-MAX_TEXT:]}
    return {"plan": "\n".join(plan)[-MAX_TEXT:]} if plan else {}


def with_cwd(command: str, cwd, home: str | None) -> str:
    """P198 (P164 G): the command as the card and goal.tier read it when the harness reports the folder it runs in (Codex's
    request `cwd`, OpenCode's bash `workdir`) and that is not the Agent folder: `cd <cwd> && <command>` — what really runs,
    so a relative path (`git rm old.log`) is matched against the goal grant where it is deleted. Anything odd → unchanged."""
    if not isinstance(command, str) or not isinstance(cwd, str) or not os.path.isabs(cwd) or "\n" in cwd or "\x00" in cwd:
        return command
    with contextlib.suppress(OSError, ValueError, TypeError):
        if home and os.path.realpath(cwd) == os.path.realpath(home):
            return command
        return "cd " + shlex.quote(cwd) + " && " + command
    return command
