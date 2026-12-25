"""`agentj provider default codex|claude --model <id> [--effort <level>]` (vr-protected-config-uv-1213).

The owner's own request "make X Codex's default model" is done here, by a fixed host command, instead of an Agent editing
~/.codex/config.toml (which stays a protected control file: it also holds approval_policy / sandbox_mode / providers).
Only these keys are ever written; every other line, comment, table, provider, key and approval setting is left as it was:
  codex  → top-level `model`, `model_reasoning_effort` in $CODEX_HOME/config.toml (default ~/.codex)
  claude → `model` in $CLAUDE_CONFIG_DIR/settings.json (default ~/.claude)
The value is checked (model id shape, known effort names), the file is parsed before and after, the write is atomic and
refused when the file is a symlink, unparsable or changed meanwhile, and the result is read back from disk.

Who may change it (Jarvis 2026-12-13): the write runs in serve (the Agent-facing elevate socket), never in the caller.
The owner's terminal or a direct owner turn / verified owner channel (the reviewed tts_voice_cli.owner rule) writes
directly; any other turn — system, webhook, friend, unknown source — gets the owner's UV card first (a model choice moves
spending).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh")
FIELDS = {"codex": {"model": "model", "effort": "model_reasoning_effort"}, "claude": {"model": "model"}}


def config_path(harness: str, environ=None) -> Path:
    env = os.environ if environ is None else environ
    home = Path(env.get("HOME") or Path.home())
    if harness == "codex":
        return Path(env.get("CODEX_HOME") or home / ".codex") / "config.toml"
    return Path(env.get("CLAUDE_CONFIG_DIR") or home / ".claude") / "settings.json"


def _tilde(p: Path, environ=None) -> str:
    home = str((os.environ if environ is None else environ).get("HOME") or Path.home()).rstrip("/")
    s = str(p)
    return "~" + s[len(home):] if home and s.startswith(home + "/") else s


def _load(harness: str, raw: bytes | None) -> dict:
    if not raw:
        return {}
    if harness == "codex":
        import tomllib
        return tomllib.loads(raw.decode("utf-8"))
    doc = json.loads(raw)
    if not isinstance(doc, dict):
        raise ValueError("not_object")
    return doc


def current(harness: str, environ=None) -> dict:
    from .harness_setup import _read
    doc = _load(harness, _read(config_path(harness, environ)))
    return {k: doc.get(v) for k, v in FIELDS[harness].items()}


TOOL = "agentj provider default"


def check(harness, model=None, effort=None) -> tuple:
    from . import slash
    if harness not in FIELDS:
        raise ValueError("harness")
    if model is None and effort is None:
        raise ValueError("nothing_to_set")
    if model is not None and (not isinstance(model, str) or not slash.MODEL_RE.fullmatch(model)):   # review F5: no "\n"
        raise ValueError("model")
    if effort is not None and (harness != "codex" or effort not in EFFORTS):
        raise ValueError("effort")
    return harness, model, effort


def set_default(harness: str, model: str | None = None, effort: str | None = None, environ=None) -> dict:
    """Write only the named keys, then read them back. Raises ValueError(code) and leaves the file untouched on refusal."""
    from .harness_setup import Skip, _read, _replace
    check(harness, model, effort)
    p = config_path(harness, environ)
    try:
        old = _read(p)
        before = _load(harness, old)
    except Skip as e:
        raise ValueError(str(e)) from None
    except (ValueError, UnicodeDecodeError):
        raise ValueError("invalid") from None
    want = {FIELDS[harness]["model"]: model} if model is not None else {}
    if effort is not None:
        want[FIELDS[harness]["effort"]] = effort
    if harness == "codex":
        import tomlkit
        doc = tomlkit.parse(old.decode("utf-8")) if old else tomlkit.document()
        for k, v in want.items():
            doc[k] = v
        data = tomlkit.dumps(doc).encode("utf-8")
    else:
        doc = dict(before)
        doc.update(want)
        data = (json.dumps(doc, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    after = _load(harness, data)
    if {k: v for k, v in after.items() if k not in want} != {k: v for k, v in before.items() if k not in want}:
        raise ValueError("would_change_other_keys")
    try:
        _replace(p, old, data)
    except Skip as e:
        raise ValueError(str(e)) from None
    got = current(harness, environ)
    if any(got[k] != v for k, v in (("model", model), ("effort", effort)) if v is not None):
        raise ValueError("readback")
    out = {"ok": True, "harness": harness, "path": _tilde(p, environ),
           "was": {k: before.get(v) for k, v in FIELDS[harness].items()}, "now": got}
    profile = after.get("profile") if harness == "codex" else None
    pt = (after.get("profiles") or {}).get(profile) if isinstance(profile, str) else None
    if isinstance(pt, dict) and any(k in pt for k in want):
        out["note"] = "profile_overrides"     # the active [profiles.<name>] sets its own value, which wins in Codex
    return out


def _dispatched_unit(host, peer) -> bool:
    """Review F1: a peer_launch unit (a dispatched same-host CEO session) never borrows the main session's owner turn.
    Linux kernel/launch proof (approval_material._unit); unreadable proof counts as a unit (card)."""
    if sys.platform == "darwin":
        return False          # macOS _darwin_scope has no unit lane: exact current-turn descendants only
    if not isinstance(peer, int):
        return True           # no kernel peer proof: card
    from . import approval_material
    try:
        return bool(approval_material._unit(host, peer))
    except Exception:  # noqa: BLE001 — fail closed
        return True


async def handle(host, req: dict, peer=None) -> dict:
    """elevate socket `t: harness_default`. Writes with serve's own environment, after the source check."""
    import asyncio
    try:
        harness, model, effort = check(req.get("harness"), req.get("model"), req.get("effort"))
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    from . import application_ingress, provenance
    from .tts_voice_cli import owner
    out = via = None
    if not _dispatched_unit(host, peer) and owner(host):
        terminal = application_ingress.actor(host) == "terminal"      # read on the event loop (frame liveness is asyncio)

        def owner_write():
            # review r2 F4: application_ingress.run rechecks the frame in the worker (row.worker_live); here only the
            # pure turn contract, never owner() (it needs the running loop)
            agent = host.agent
            if not terminal and not provenance.same_owner_turn(agent) and (getattr(getattr(agent, "cur_send", None), "hook_notice", None) or
                                 provenance.owner_turn_contract(agent) not in ("direct_owner_turn", "verified_owner_channel")):
                raise application_ingress.Expired("owner_changed")
            return set_default(harness, model, effort)
        try:
            out, via = await application_ingress.run(host, owner_write), "owner"
        except application_ingress.Expired:
            out = None
        except ValueError as e:
            host.st.log("harness_default", harness=harness, result=str(e)[:40], via="owner")
            return {"ok": False, "error": str(e)}
    if out is None:
        inp = {"harness": harness, **({"model": model} if model is not None else {}),
               **({"effort": effort} if effort is not None else {})}
        answer = await host.ask(TOOL, inp, grant_info=True)
        proof = answer.get("grant_info") or {}
        from . import approval_level
        if not (answer.get("behavior") == "allow" and (proof.get("uv") is True or approval_level.zero_card_proof(host, proof))
                and proof.get("sign_pub")
                and host.st.sign_key(proof.get("device")) == proof.get("sign_pub")
                and not host.stopped() and not host.stopping.is_set()):
            host.st.log("harness_default", harness=harness, result="refused", via="card")
            return {"ok": False, "error": "owner_card", "reason": str(answer.get("reason") or "deny")[:40]}
        try:
            out, via = await asyncio.to_thread(set_default, harness, model, effort), "card"
        except ValueError as e:
            host.st.log("harness_default", harness=harness, result=str(e)[:40], via="card")
            return {"ok": False, "error": str(e)}
    host.st.log("harness_default", harness=harness, result="ok", via=via)
    return {**out, "via": via}


MESSAGES = {
    "model": "模型名不合法 / invalid model id",
    "effort": "思考强度只能是 none|minimal|low|medium|high|xhigh（仅 Codex）/ effort must be a Codex level",
    "symlink": "配置文件是符号链接，未改 / config file is a symlink; not changed",
    "invalid": "配置文件无法解析，未改 / config file does not parse; not changed",
    "changed": "配置文件刚被别的程序改过，未改，请重试 / config changed meanwhile; retry",
    "owner_card": "主人没有在手机上确认（这一回合不是主人发起的，改默认模型要主人确认），未改 / the owner did not confirm; not changed",
    "no_serve": "Agent J 没在运行，未改（启动 Agent J 后再试）/ Agent J is not running; not changed",
}


def command(args) -> int:
    ap = argparse.ArgumentParser(prog="agentj provider default",
                                 description="Set the owner's default model / reasoning effort of Codex or Claude Code "
                                             "(only these keys; providers, keys and approval settings are never touched).")
    ap.add_argument("harness", choices=sorted(FIELDS))
    ap.add_argument("--model")
    ap.add_argument("--effort", choices=EFFORTS)
    ap.add_argument("--show", action="store_true", help="print the current values only")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(args)
    try:
        out = ({"ok": True, "harness": a.harness, "path": _tilde(config_path(a.harness)), "now": current(a.harness)}
               if a.show else _via_serve(a.harness, a.model, a.effort))
    except ValueError as e:
        code = str(e)
        out = {"ok": False, "error": code, "message": MESSAGES.get(code, code)}
    except Exception as e:  # noqa: BLE001 — unreadable file etc.: one fixed line, never file content
        out = {"ok": False, "error": type(e).__name__}
    if a.json:
        print(json.dumps(out, ensure_ascii=False))
    elif out["ok"]:
        print(f"{out['harness']} {out['path']}: " + ", ".join(f"{k}={v}" for k, v in out["now"].items()))
    else:
        print(out.get("message") or out["error"])
    return 0 if out["ok"] else 1


def _via_serve(harness, model, effort) -> dict:
    """The write happens in serve (source check + card); this process never writes the file itself."""
    check(harness, model, effort)
    from . import elevate
    from .state import State
    req = {"t": "harness_default", "harness": harness, "model": model, "effort": effort}
    res = elevate.client_request(State(), req, timeout=330)     # a card waits for the owner on the phone
    if not isinstance(res, dict) or res.get("result") == "unavailable":
        return {"ok": False, "error": "no_serve"}
    return res
