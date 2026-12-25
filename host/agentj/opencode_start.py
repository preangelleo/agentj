"""P326: the switch gate's start probe for OpenCode: the start serve will make, before anything changes.
- our own server: `opencode serve` in the Agent's folder and isolation; up when it prints its address and answers; no session;
- the owner's (`agent.shared_opencode_port`): it takes the service's password and has the pinned session.
{"secs"[, "reason"]}; None = not measured (no folder, no isolation here).
"""
from __future__ import annotations

from . import resource_policy

import asyncio
import contextlib
import os
import re
import secrets
import selectors
import signal
import socket
import subprocess
import sys
import tempfile
import time

OC_SESSION = re.compile(r"ses[A-Za-z0-9_-]+")
_LISTEN = re.compile(rb"listening on http://127\.0\.0\.1:(\d+)")


def _prefs():
    from . import preferences
    try:
        return preferences.validate(preferences.read()[1])
    except Exception:  # noqa: BLE001 — the defaults, like the service with an unreadable file
        return preferences.defaults()


async def _answers(client, pin: str | None = None, model=None, directory=None, metadata=None) -> str | None:
    """None = the server is usable; else a reason code."""
    from .agent_opencode import HTTPError
    try:
        st, info = await client.request("GET", "/api/info", timeout=10)
        if st == 401:
            return "owner_password"
        if st == 200 and isinstance(info, dict) and str(info.get("version", "")).lstrip("v").startswith("2"):
            if metadata is not None and re.fullmatch(r'v?2\.\d{1,5}\.\d{1,5}',str(info['version'])):
                metadata['external_version'] = info['version'].lstrip('v')
            if pin is not None:
                if not OC_SESSION.fullmatch(pin):
                    return "owner_session"
                status, native = await client.request("GET", f"/api/session/{pin}", timeout=10)
                data = native.get("data") if isinstance(native,dict) else None
                if status != 200 or not isinstance(data,dict) or data.get("id") != pin:
                    return "owner_session"
                if directory and os.path.realpath((data.get("location") or {}).get("directory") or "") != os.path.realpath(directory):
                    return "owner_folder"
                actual = data.get("model") or {}
                if model and not isinstance(actual,dict) or model and [actual.get("providerID"),actual.get("id")] != model.split("/",1):
                    return "owner_model_unconfirmed"
            return None
        if pin is None:
            st, path = await client.request("GET", "/path", timeout=10)
            return None if st == 200 and isinstance(path, dict) else "start_failed"
        if not OC_SESSION.fullmatch(pin):
            return "owner_session"
        st, s = await client.request("GET", f"/session/{pin}", timeout=10)
        if st == 401:
            return "owner_password"
        if st != 200 or not isinstance(s, dict) or s.get("id") != pin:
            return "owner_session"
        return "owner_folder" if directory and os.path.realpath(s.get("directory") or "") != os.path.realpath(directory) else None
    except (OSError, HTTPError, ValueError, asyncio.TimeoutError):
        return "owner_unreachable" if pin is not None else "start_failed"


async def owner_model(client, model, timeout):
    """The external server authenticates the provider. No transcript, tools or project instructions enter a stateless generation."""
    from .agent_opencode import HTTPError, split_model
    from .opencode_free import PROMPT
    sel = split_model(model)
    if not sel:
        return "bad_model"
    try:
        code, result = await client.request("POST", "/api/experimental/generate/text",
             {"model": {"id": sel["modelID"], "providerID": sel["providerID"]}, "prompt": PROMPT}, timeout=timeout)
    except (HTTPError, OSError, ValueError, asyncio.TimeoutError):
        return "owner_unreachable"
    result = result if isinstance(result, dict) else {}
    if code == 200:
        data = result.get("data")
        return None if isinstance(data, dict) and isinstance(data.get("text"), str) and data["text"].strip() else "owner_model_unconfirmed"
    if code == 401:
        return "owner_password"
    if result.get("_tag") == "ProviderRequestError" and result.get("providerID") == sel["providerID"]:
        return {"authentication":"owner_provider_key", "rate_limit":"rate_limited"}.get(result.get("reason"), "call_failed")
    if result.get("_tag") in ("ModelNotFoundError", "ProviderNotFoundError"):
        return "model_missing"
    return "owner_model_unconfirmed"


def _owner(cfg: dict, port, limit=60) -> dict:
    from .agent_opencode import Client
    if type(port) is not int or not 1 <= port <= 65535:
        return {"secs": 0, "reason": "owner_unreachable"}
    t0 = time.monotonic()
    client = Client(port, os.environ.get("OPENCODE_SERVER_PASSWORD", ""), os.environ.get("OPENCODE_SERVER_USERNAME", "opencode"))
    meta = {}
    why = asyncio.run(_answers(client, str(cfg.get("shared_session_id") or ""),cfg.get("model"),cfg.get("dir"),meta))
    if not why and cfg.get("model"):
        why = asyncio.run(owner_model(client, cfg["model"], limit))
    why = {"owner_folder": "owner_session"}.get(why, why)
    return {**meta, "secs": round(time.monotonic() - t0, 1), **({"reason": why} if why else {})}


def _exe(cfg):
    from .agent import _bin
    pin = cfg.get("opencode_binary")
    return pin["path"] if pin else _bin("AGENTJ_OPENCODE_BIN", "opencode")


def hook_passes(st, cfg) -> bool:
    """The plugin's own call, in the same fence, reaches Agent J (or could not be tried)."""
    from . import fence, shared_hook
    with contextlib.suppress(OSError, ValueError), tempfile.TemporaryDirectory(prefix="control-", dir=st.perm_dir) as d, socket.socket(socket.AF_UNIX) as s:
        path = str(shared_hook.channel_path(d, "opencode"))
        s.bind(path)
        s.listen()
        s.settimeout(.2)
        argv = [sys.executable, shared_hook.__file__, path]
        if cfg.get("fence", True):
            argv = fence.wrap(st, argv, cfg["dir"], allow_docker=cfg.get("docker", False))
        with subprocess.Popen(argv, cwd=cfg["dir"], env=fence.launch_environment(kind="opencode"), stdin=subprocess.PIPE,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as p:
            try:
                with contextlib.suppress(OSError):
                    p.stdin.write(b'{"hook_event_name":"SharedGuardReady"}')
                    p.stdin.close()
                ended = None
                for _ in range(100):
                    with contextlib.suppress(TimeoutError):
                        s.accept()[0].close()
                        return True
                    if ended is not None:
                        break
                    ended = p.poll()
                return False
            finally:
                p.kill()
    return True


def trouble(st, cfg) -> tuple:
    """doctor: the next start, tried now → (startup_help.WHY or None, path)."""
    from . import main_opencode_hook, shared_hook
    from .harness import opencode_v2, selected_version
    exe, d = _exe(cfg), cfg["dir"]
    if not exe:
        return "missing", d
    if opencode_v2(selected_version("opencode", exe)) and (at := main_opencode_hook.left(d, shared_hook.channel_path(st.perm_dir, "opencode"))):
        return "plugin", at[0].parents[1]
    if cfg.get("fence", True) and not hook_passes(st, cfg):
        return "fence", d
    api = []
    got = start_probe(st, cfg, 40, api=api) or {}
    return "api" if api else {"start_timeout": "slow", "start_failed": "exited"}.get(got.get("reason")), d


def start_probe(st, cfg: dict, limit: float = 150, *, clock=time.monotonic, api=None) -> dict | None:
    from . import olares_probe
    if olares_probe.required():
        return olares_probe.run('start', 'opencode', cfg.get('model'), limit, cfg=cfg)
    d = str(cfg.get("dir") or "")
    if not os.path.isdir(d):
        return None
    shared = cfg.get("session_mode") == "shared"
    port = cfg.get("shared_opencode_port")
    if shared and port:
        return _owner(cfg, port, limit)
    from . import fence, proxy
    from .agent_opencode import Client, free_port, opencode_env
    from .provider_runtime import fresh_environment
    from . import opencode_binary
    pin = cfg.get('opencode_binary')
    if pin is not None and not opencode_binary.valid(pin):
        return {'secs':0,'reason':'binary_changed'}
    exe = _exe(cfg)
    if not exe:
        return {"secs": 0, "reason": "start_failed"}
    port, password = free_port(), secrets.token_urlsafe(32)
    argv = [exe, "serve", "--hostname", "127.0.0.1", "--port", str(port)]
    try:
        if pin:
            argv = opencode_binary.argv(pin,argv[1:])
        env = opencode_env(proxy.environment(fresh_environment(os.environ), _prefs()), password)
        from . import ark_connect, opencode_free
        if not ark_connect.chosen(cfg.get("model")):
            env.pop("ARK_AGENT_PLAN_API_KEY",None)
        else:
            try:
                env = ark_connect.runtime(env, d, cfg["model"])
                env.pop("OPENCODE_CONFIG_DIR",None)
                env.pop("OPENCODE_CONFIG",None)
            except (opencode_free.ProbeError,ValueError,OSError):
                return {"secs":0,"reason":"ark_route_conflict"}
        if cfg.get("fence", True):
            if fence.problem(st, d):
                return None
            argv = fence.wrap(st, argv, d, allow_docker=cfg.get("docker", False))
        else:
            argv = fence.ro_wrap(st, argv, d, allow_docker=cfg.get("docker", False))
        env = fence.launch_environment(env, cfg.get("docker", False), "opencode")
        p = subprocess.Popen(resource_policy.work_argv(argv), cwd=d, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, start_new_session=True)
    except (OSError, ValueError):
        return {"secs": 0, "reason": "start_failed"}
    t0, buf, out = clock(), b"", {}
    try:
        with selectors.DefaultSelector() as sel:
            sel.register(p.stdout, selectors.EVENT_READ)
            listening = None
            while listening is None:
                left = t0 + limit - clock()
                if left <= 0:
                    out["reason"] = "start_timeout"
                    return out
                if sel.select(min(1.0, left)):
                    raw = os.read(p.stdout.fileno(), 65536)
                    if not raw:
                        out["reason"] = "start_failed"
                        return out
                    buf = (buf + raw)[-8192:]
                    m = _LISTEN.search(buf)
                    if m:
                        listening = int(m.group(1))
        if listening != port:
            out["reason"] = "start_failed"
            return out
        why = asyncio.run(_answers(Client(port, password)))
        if why:
            out["reason"] = why
            if api is not None:
                api.append(why)
        return out
    finally:
        out["secs"] = round(clock() - t0, 1)
        with contextlib.suppress(OSError):
            os.killpg(p.pid, signal.SIGKILL)
        p.wait()
        p.stdout.close()
