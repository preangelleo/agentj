"""Loopback-only supervisor and provider signaling for the native goal switch journey."""
import json
import os
from pathlib import Path
import runpy
import socket
import sys
import time
import uuid

root = Path(os.environ["AJ_GOAL_SWITCH_FIXTURE"])
source = Path(__file__).resolve().parents[1]
assert root.name.startswith("rtaj-") and root.parent == Path("/tmp")
assert Path(os.environ["AGENTJ_STATE_DIR"]).parent == root
assert {name for _, name in socket.if_nameindex()} == {"lo"}
sys.path[:0] = [str(source), str(source / "tests")]

from agentj import service, service_recovery, switch_harness
from agentj.agent import ClaudeAgent
from agentj.bots import native, provider


def request(name, data):
    partial = root / (name + ".partial")
    partial.write_text(json.dumps(data))
    partial.replace(root / name)


def launch(st, argv, *, purpose, extra_env=None, **kwargs):
    assert purpose == "switch" and argv[:2] == service.agentj_argv()
    request("job.request", {"args": argv[2:], "env": extra_env or {}})


def restart():
    token = uuid.uuid4().hex
    request("restart.request", token)
    deadline = time.monotonic() + 60
    ack = root / "restart.ack"
    while time.monotonic() < deadline:
        if ack.is_file() and ack.read_text() == token:
            return {"active": "active"}
        time.sleep(.05)
    raise RuntimeError("private fixture restart timed out")


service.agentj_argv = lambda: [sys.executable, str(Path(__file__).resolve())]
service.status = lambda *a, **kw: {"installed": True, "active": "active"}
service.restart = restart
service_recovery.launch_job = launch
switch_harness.receipt_path = lambda name=switch_harness.RECEIPT: root / name

load, run = provider._load, native.run


def load_for_probe(path):
    cfg = load(path)
    entry = cfg.get("model_providers", {}).get("fixture") if isinstance(cfg, dict) else None
    if entry and entry["base_url"].startswith("http://127.0.0.1:"):
        entry["base_url"] = entry["base_url"].replace("http:", "https:", 1)
    return cfg


def run_probe(argv, *args, **kwargs):
    return run([arg.replace("https://127.0.0.1:", "http://127.0.0.1:") for arg in argv], *args, **kwargs)


provider._load = load_for_probe
native.run = run_probe
on_event = ClaudeAgent.on_event


def subscription_rejection(self, event):
    send = self.cur_send
    if (event.get("type") == "result" and event.get("is_error") is True and "429" in event.get("result", "")
            and send and getattr(send, "goal_step", (None, None))[1] == 1):
        on_event(self, {"type": "rate_limit_event", "rate_limit_info": {
            "status": "rejected", "rateLimitType": "five_hour", "resetsAt": int(time.time()) + 3600}})
        event["result"] = "You've hit your session limit · resets in 1 hour"
        (root / "injected-quota").touch()
    return on_event(self, event)


ClaudeAgent.on_event = subscription_rejection
runpy.run_path(str(source / "tests" / "wiredump.py"), run_name="__main__")
