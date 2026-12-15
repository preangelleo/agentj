"""Ticket st_4PTr (co-aa0545): one unattended upgrade of an OLD host, end to end, in a fake HOME (driven by
test_4ptr_legacy_upgrade_e2e). Never imported by a test module: run as a script with PYTHONPATH = one release's host dir.

  old <scenario.json>       the old release's own scheduler (`auto_update.due`) and updater (`auto_update.run`); its
                            `service install --deferred <new>` starts this script again as `worker` on the candidate tree
  worker <scenario.json>    the candidate's own recovery worker (`service_recovery.run`) on the macOS path, with launchd
                            and the old serve as stand-ins (see FakeServe); a virtual clock, so 600 s waits take no time

Stand-ins (Linux cannot run launchd): launchctl bootstrap, the signed app wrapper, plist side jobs; the installer; the
release download (a local zip + its signature check); the live serve's control socket. Everything that decides — when
to install, the job file, the idle gate, the restart, the receipt, the rollback and its report — is the release's code."""
import json
import os
import subprocess
import sys
import time

ROLE, SCENARIO = sys.argv[1], json.loads(open(sys.argv[2], encoding="utf-8").read())


class Clock:
    """monotonic/sleep for the candidate worker: a 600 s wait costs no wall time."""

    def __init__(self):
        self.t = 1000.0

    def monotonic(self):
        return self.t

    def sleep(self, s):
        self.t += max(float(s), 0.001)


if ROLE == "worker":
    _clock = Clock()
    time.monotonic, time.sleep = _clock.monotonic, _clock.sleep    # before agentj binds sleep=time.sleep defaults

from unittest.mock import patch  # noqa: E402

import agentj  # noqa: E402
from agentj import __version__  # noqa: E402

# the venv may carry an editable agentj of another checkout: only the release tree named by PYTHONPATH may answer
assert os.path.realpath(agentj.__file__).startswith(os.path.realpath(os.environ["PYTHONPATH"]) + os.sep), agentj.__file__
from agentj.state import State  # noqa: E402


class FakeServe:
    """The live serve on the control socket. Until launchd restarts it, it is the OLD release answering like the
    customer's host: idle (no turn, card, task), its generic busy false, its maintenance gate busy because the board has
    restart-surviving work (pre-R-0102), its upgrade impact empty. After the restart it is the candidate, idle."""

    def __init__(self, old):
        self.old, self.version, self.restarted = old, old["version"], False

    def __call__(self, st, req, timeout=None):
        cmd, purpose = req.get("cmd"), req.get("purpose")
        o = self.old
        if cmd == "busy_list" and o.get("touch_on_list") is not None:
            o["touch_on_list"] -= 1
            if o["touch_on_list"] == 0:      # the owner opens the phone mid-hold: the old serve persists phone_at
                from agentj import auto_update
                rec = auto_update.read(st)
                rec["phone_at"] = time.time()
                auto_update.write(st, rec)
        if self.restarted:
            if cmd == "status":
                return {"ok": True, "version": self.version, "agent_status": "idle", "asks": 0, "task_running": None}
            return {"ok": True, "ready": True, **({"purpose": purpose} if purpose else {})}
        if cmd == "upgrade_ready" and purpose == "maintenance" and o.get("purpose_aware", True):
            return {"ok": True, "ready": o["maint_ready"], "purpose": "maintenance",
                    **({"scheduled": False} if req.get("commit") else {})}
        if cmd == "upgrade_ready":
            return {"ok": True, "ready": o["generic"]}
        if cmd == "status":
            s = {"ok": True, "agent_status": "idle", "asks": 0, "task_running": None}
            return {**s, "version": o["version"]} if o.get("status_version", True) else s
        if cmd == "upgrade_impact":
            return {"ok": True, "items": o.get("impact", [])}
        if cmd == "busy_list":
            return {"ok": True, "busy": {"t": "busy", "tasks": [{"id": f"w{i}"} for i in range(o["tasks"])]}}
        if cmd == "auto_update_ready":
            return {"ok": True, "ready": True}
        return {"ok": False, "error": "unknown"}


def worker():
    from agentj import cli, fence, macapp, names, service, service_recovery
    from types import SimpleNamespace
    serve = FakeServe(dict(SCENARIO["serve"], **({"touch_on_list": 5} if SCENARIO.get("phone_touch_in_worker") else {})))
    target = SCENARIO["target"]
    bootstrapped = []

    def bootstrap(n, path):
        bootstrapped.append(n)
        _clock.sleep(SCENARIO.get("restart_s", 3))
        serve.restarted, serve.version = True, target
        return subprocess.CompletedProcess(["launchctl"], 0, "", "")

    def wrap(argv, log=None):
        _clock.sleep(SCENARIO.get("wrap_s", 2))     # the signed app's `--version` probe
        return argv, {}

    rc = []

    def launch(st, argv, *, label=None):
        # Stand in for the service manager, including its worker label. The CLI still decides whether to wait.
        assert argv[-4:] == ["service", "install", "--recovery-worker", target]
        with patch.dict(os.environ, AGENTJ_JOB_LABEL=label or "net.agentj.recovery." + "b" * 32):
            rc.append(service_recovery.run(st, target))

    with patch.object(names, "ctl_call", serve), \
            patch.object(fence, "inside", return_value=False), \
            patch.object(service_recovery, "launch_job", side_effect=launch), \
            patch.object(service, "platform", return_value="macos"), \
            patch.object(service, "status", return_value={"installed": True, "active": "active"}), \
            patch.object(service, "prepare_binary_env", return_value=({}, [])), \
            patch.object(service, "remember_binary_selection"), \
            patch.object(service, "remove_legacy", return_value=None), \
            patch.object(service, "launchd_disabled", return_value=False), \
            patch.object(service, "_bootstrap", side_effect=bootstrap), \
            patch.object(service, "sweep_jobs", return_value=[]), \
            patch.object(service, "_register_pair_protocol"), \
            patch.object(service, "_browser_note"), \
            patch.object(service, "_rescue_note"), \
            patch.object(service, "migrate_calendar_jobs", return_value=[]), \
            patch.object(service_recovery, "restart_siblings", return_value=[]), \
            patch.object(macapp, "wrap", side_effect=wrap):
        try:
            cli.cmd_service(SimpleNamespace(mode="install", deferred=target))
            code = 0
        except SystemExit as e:
            if not isinstance(e.code, int):
                raise
            code = e.code
    out = {"rc": rc[0], "cli_rc": code, "bootstrapped": bootstrapped, "receipt": service_recovery.read(State()),
           "waited_s": round(_clock.t - 1000.0, 1)}
    with open(SCENARIO["worker_out"], "a", encoding="utf-8") as f:
        f.write(json.dumps(out) + "\n")
    raise SystemExit(code)


def old():
    """The old release: its scheduler picks the lane exactly as on the customer's host, then its updater runs."""
    import zipfile
    import hashlib
    import importlib
    from agentj import auto_update, update, upgrade_diag, service, service_recovery, minisign, names
    st = State()
    st.init(relay="ws://127.0.0.1:1")
    target, frm = SCENARIO["target"], __version__
    now = time.time()
    # what the daily check left behind: a newer version is known (update.json); the phone has been quiet for 2 h
    st.write_private(update._rec_path(st), json.dumps({"checked": int(now), "latest": target}).encode())
    rec = auto_update.read(st)
    rec["phone_at"] = now - SCENARIO.get("phone_quiet_s", 7200)
    auto_update.write(st, rec)
    lane = None
    if SCENARIO.get("lane") == "scheduler":
        slot = (lambda n: 0) if SCENARIO.get("night_slot") else (lambda n: n - 1)   # the random night second: 03:00 or the last
        go = auto_update.due(st, now=now, newer=auto_update.newer_known(st), rand=slot)
        lane = (auto_update.read(st).get("schedule") or {}).get("lane")
        if not go:
            print(json.dumps({"scheduled": False, "decision": auto_update.read(st).get("decision")}))
            return
    wheels = os.path.join(SCENARIO["home"], "wheels")
    os.makedirs(wheels, exist_ok=True)

    def cache(st_, version, require_signature=True, **_):
        p = os.path.join(wheels, f"agentj-{version}-py3-none-any.whl")
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("agentj/release-summary.json", json.dumps({"version": version}))
        data = open(p, "rb").read()
        with open(p[:-4] + ".verified.json", "w") as f:
            json.dump({"sha256": hashlib.sha256(data).hexdigest(), "signature": "stand-in"}, f)
        return p

    def signed(data, sig, keys):
        return f"agentj-host/v1 version={target} sha256={hashlib.sha256(data).hexdigest()}"

    def pin(data, version, root, **_):
        return auto_update.Pinned((None, version, hashlib.sha256(data).hexdigest(),
                                   __import__("pathlib").Path(wheels) / f"agentj-{version}-py3-none-any.whl"))

    deferred = []
    env = dict(os.environ, PYTHONPATH=SCENARIO["candidate_host"], AGENTJ_JOB_LABEL="net.agentj.autoupdate." + "a" * 32)

    def runner(argv, *a, **k):
        back = auto_update.read(st, auto_update.JOB).get("phase") == "rollback"
        if "--version" in argv:
            return subprocess.CompletedProcess(argv, 0, f"agentj {frm if back else target}", "")
        if "--deferred" in argv:
            v = argv[-1]
            deferred.append(v)
            if v == target:          # the candidate's own `service install --deferred` → its recovery worker
                r = subprocess.run([sys.executable, os.path.abspath(__file__), "worker", sys.argv[2]], env=env,
                                   capture_output=True, text=True, timeout=300)
                return subprocess.CompletedProcess(argv, r.returncode, r.stdout, r.stderr)
            else:                    # the rollback: the old release's own worker meets the same busy old serve
                service_recovery.record(st, "failed", v, "maintenance_busy")
            return subprocess.CompletedProcess(argv, 0, "", "")
        if "doctor" in argv:
            return subprocess.CompletedProcess(argv, 0, '{"checks":[{"id":"version","status":"ok"}]}', "")
        return subprocess.CompletedProcess(argv, 0, "", "")        # uv tool install --force <wheel>

    info = {"kind": "uv", "where": "/fake", "legacy": False}
    install = lambda i, w: [["uv", "tool", "install", "--force", str(w)]]  # noqa: E731
    seams = [(update, "market_managed", {"return_value": False}), (update, "install_kind", {"return_value": info}),
             (update, "new_argv", {"return_value": ["agentj"]}), (auto_update, "validate_install_kind", {}),
             (minisign, "verify", {"side_effect": signed}), (auto_update, "install_commands", {"side_effect": install}),
             (auto_update, "recovery_commands", {"side_effect": install}), (auto_update, "pin_artifact", {"side_effect": pin}),
             (service, "platform", {"return_value": "macos"}),
             (service, "status", {"return_value": {"installed": True, "active": "active"}}),
             (service_recovery, "process_version", {"return_value": frm})]
    try:
        seams.append((importlib.import_module("agentj.upgrade_owner"), "blocked", {"return_value": None}))
    except ImportError:
        pass
    # a seam an older release does not have is simply not part of its path
    patches = [patch.object(o, n, **kw) for o, n, kw in seams if hasattr(o, n)]
    p277 = []

    def preview(st, res, **kw):
        # Render exactly what the old _diagnose handed to P277. Keep all outbound reporting disabled.
        p277.append(upgrade_diag.body(res, kw.get("kind")))
        return {"status": "off"}

    if frm == "0.31.3":
        patches.append(patch.object(upgrade_diag, "report", side_effect=preview))
    patches.append(patch.object(names, "ctl_call", FakeServe(SCENARIO["serve"])))
    for p in patches:
        p.start()
    try:
        result = auto_update.run(st, check_fn=lambda: {"status": "newer", "latest": target}, cache=cache, runner=runner)
    finally:
        for p in reversed(patches):
            p.stop()
    job = auto_update.read(st, auto_update.JOB)
    print(json.dumps({"scheduled": True, "lane": lane, "when": job.get("when"), "from": frm,
                      "result": {k: (result or {}).get(k) for k in ("result", "reason", "detail")},
                      "p277": p277[-1] if p277 else None,
                      "deferred": deferred, "last_upgrade": upgrade_diag.read(st)}, default=str))


if __name__ == "__main__":
    {"old": old, "worker": worker}[ROLE]()
