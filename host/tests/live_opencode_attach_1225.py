"""Opt-in lab for vr-opencode-shared-trap-1225: Agent J attached to the owner's own OpenCode v2 server, and the way back.
Never part of a gate (the name is not test_*.py). Real OpenCode 2.x, a model that is a small HTTP server on 127.0.0.1, a
throw-away HOME; it reads no account, no credential and no real session.

    AJ_LIVE_OPENCODE=/path/to/opencode python3 tests/live_opencode_attach_1225.py [--host <agentjarvis/host of another tree>] [case ...]

One "service" = one child process of this file with the environment a background service has (no key exported in a terminal);
`agentj service restart` is that child ended and started again. Every line it prints is what the phone shows.
"""
import asyncio
import base64
import contextlib
import json
import os
import pathlib
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = pathlib.Path(__file__).resolve()
HOST = pathlib.Path(sys.argv[sys.argv.index("--host") + 1]).resolve() if "--host" in sys.argv else HERE.parents[1]
OC = os.environ.get("AJ_LIVE_OPENCODE") or shutil.which("opencode") or ""
MODEL, KEY = "deepseek/deepseek-chat", "made-up-lab-key"


def free():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Model(BaseHTTPRequestHandler):
    """OpenAI-compatible; 401 without the lab key, so a missing key looks as it does at the real provider."""
    def log_message(self, *a): pass

    def do_POST(self):
        d = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.headers.get("Authorization") != "Bearer " + KEY:
            raw, kind, code = b'{"error":{"message":"Authentication Fails (governor)"}}', "application/json", 401
        else:
            said = [m for m in d.get("messages", []) if m.get("role") == "user"][-1]["content"]
            said = said if isinstance(said, str) else " ".join(p.get("text", "") for p in said)
            base = {"id": "lab", "object": "chat.completion.chunk", "created": 1, "model": "lab"}
            rows = [{**base, "choices": [{"index": 0, "delta": {"role": "assistant", "content": "MODEL-REPLY to " + said.strip()[:40]}, "finish_reason": None}]},
                    {**base, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7}}]
            raw, kind, code = ("".join("data: " + json.dumps(r) + "\n\n" for r in rows) + "data: [DONE]\n\n").encode(), "text/event-stream", 200
        with contextlib.suppress(OSError):
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)


# ---------------------------------------------------------------- the service child
def service():
    sys.path[:0] = [str(HOST), str(HOST / "tests")]
    if os.environ.get("AJ_LAB_PYTHON"):
        sys.executable = os.environ["AJ_LAB_PYTHON"]      # what the plugin runs the hook with
    from test_l1 import Phone, _host, _ready
    from agentj.state import State
    st = State()
    if not st.exists():
        st.init(relay="ws://127.0.0.1:1")
    sent = []
    host = _host(st, sent)
    host.agent_cfg.update(st.agent_config())            # the fixture forces independent; the settings file decides here
    ph = Phone(st)

    def lines():
        return [o["text"] for _, o in sent if o.get("t") == "msg" and o.get("from") in ("agent", "notice")]

    async def go():
        run = asyncio.create_task(host.run())
        while host.agent is None:
            await asyncio.sleep(.02)
        s, n = _ready(host, ph), 0
        loop = asyncio.get_running_loop()
        print(json.dumps({"up": True}), flush=True)
        while line := await loop.run_in_executor(None, sys.stdin.readline):
            req, t0, seen, asked = json.loads(line), time.monotonic(), len(lines()), len([1 for _, o in sent if o.get("t") == "ask"])
            out = {}
            if "say" in req:
                n += 1
                await host._app(s, {"t": "msg", "id": f"{n:016x}", "text": req["say"], "ts": 0})
                while time.monotonic() - t0 < 90:
                    await asyncio.sleep(.05)
                    if len(lines()) > seen and host.agent.status in ("idle", "down"):
                        break
                await asyncio.sleep(.5)
                out["phone"] = lines()[seen:]
                out["cards"] = [json.dumps(o, ensure_ascii=False)[:900] for _, o in sent if o.get("t") in ("ask", "question")][asked:]
            elif "slash" in req:
                r = await host.agent.command(req["slash"], "")
                out["phone"] = [r.text]
                out["kind"] = r.kind
            elif "ready" in req:
                out = {**host.agent.readiness(), "adapter": type(host.agent).__name__}
            print(json.dumps({**out, "secs": round(time.monotonic() - t0, 1), "status": host.agent.status}, ensure_ascii=False), flush=True)
        host.stopping.set()
        await run
    asyncio.run(go())


# ---------------------------------------------------------------- the lab
class Lab:
    def __init__(self, name):
        self.name, self.home = name, pathlib.Path(tempfile.mkdtemp(prefix="ocl-", dir="/tmp"))
        self.rows, self.children = [], []
        self.model = ThreadingHTTPServer(("127.0.0.1", 0), Model)
        threading.Thread(target=self.model.serve_forever, daemon=True).start()
        (self.home / "coding").mkdir()
        conf = self.home / ".config/opencode"
        conf.mkdir(parents=True)
        (conf / "opencode.json").write_text(json.dumps({"model": MODEL, "provider": {"deepseek": {
            "npm": "@ai-sdk/openai-compatible", "name": "DeepSeek", "options": {"baseURL": f"http://127.0.0.1:{self.model.server_port}/v1"},
            "models": {"deepseek-chat": {"name": "DeepSeek V4.1 Flash"}}}}}))
        self.env = {"HOME": str(self.home), "PATH": os.environ["PATH"], "LANG": "C.UTF-8", "TMPDIR": "/tmp",
                    "XDG_CONFIG_HOME": str(self.home / ".config"), "XDG_DATA_HOME": str(self.home / ".local/share"),
                    "AGENTJ_STATE_DIR": str(self.home / "state"), "AGENTJ_OPENCODE_BIN": OC, "AJ_LIVE_OPENCODE": OC,
                    "AGENTJ_SKILL_LINK": "off", "PYTHONPATH": str(HOST)}
        self.port, self.extra = free(), {}
        subprocess.run([sys.executable, "-c", "import sys, pathlib; from agentj.state import State; State().init(relay='ws://127.0.0.1:1')"],
                       env=self.env, check=True, timeout=60)
        self.oc("service", "set", "port", str(self.port))

    def note(self, what, got):
        self.rows.append((what, got))
        print(f"[{self.name}] {what}: {json.dumps(got, ensure_ascii=False)}", flush=True)

    def oc(self, *args, key=False):
        r = subprocess.run([OC, *args], env={**self.env, **({"DEEPSEEK_API_KEY": KEY} if key else {})}, cwd=self.home,
                           capture_output=True, text=True, timeout=90)
        return (r.stdout + r.stderr).strip()

    def own_server(self, key=True):
        """What the owner's TUI runs behind it: `opencode serve --service`, with the key exported in the owner's terminal."""
        self.oc("service", "start", key=key)
        self.reg = json.loads((self.home / ".local/state/opencode/service.json").read_text())
        self.port = int(self.reg["url"].rsplit(":", 1)[1])

    def api(self, method, path, body=None):
        req = urllib.request.Request(self.reg["url"] + path, method=method, data=None if body is None else json.dumps(body).encode(),
                                     headers={"content-type": "application/json", "authorization": "Basic " +
                                              base64.b64encode(("opencode:" + self.reg["password"]).encode()).decode()})
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read()
        return json.loads(raw) if raw else None

    def connect_key(self):
        """What /connect in the TUI does; the server knows its integrations a moment after the folder is first opened."""
        for _ in range(60):
            try:
                return self.api("POST", "/api/integration/deepseek/connect/key", {"key": KEY})
            except urllib.error.HTTPError as e:
                if e.code != 404:
                    raise
                time.sleep(.5)
        raise RuntimeError("the server never listed deepseek")

    def session(self, directory):
        return self.api("POST", "/api/session", {"title": "Greeting", "location": {"directory": str(directory)},
                                                 "model": {"id": "deepseek-chat", "providerID": "deepseek"}})["data"]["id"]

    def agentj(self, *args):
        r = subprocess.run([sys.executable, "-c", "from agentj.cli import main; main()", *args], env=self.env, cwd=self.home, capture_output=True, text=True, timeout=90)
        text = r.stdout.strip() or r.stderr.strip()[-600:]
        self.note("$ agentj " + " ".join(str(a).replace(str(self.home), "~") for a in args), {"exit": r.returncode, "out": text[:700].replace(str(self.home), "~")})
        if r.returncode:
            raise RuntimeError("agentj " + args[0] + " failed")
        return r

    def up(self, **extra):
        self.child = subprocess.Popen([sys.executable, str(HERE), "--host", str(HOST), "--service"], env={**self.env, **extra},
                                      cwd=self.home, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=open(self.home / "service.err", "a"), text=True)
        self.children.append(self.child)
        self._line()

    def _line(self):
        while True:
            line = self.child.stdout.readline()
            if not line:
                raise RuntimeError("service ended: " + (self.home / "service.err").read_text()[-1500:])
            with contextlib.suppress(ValueError):
                d = json.loads(line)
                if isinstance(d, dict) and ("up" in d or "secs" in d):
                    return d

    def ask(self, **req):
        self.child.stdin.write(json.dumps(req) + "\n")
        self.child.stdin.flush()
        got = self._line()
        self.note(" ".join(f"{k} {v}" for k, v in req.items()), got)
        return got

    def shell(self, line):
        bin_ = self.home / "bin"
        bin_.mkdir(exist_ok=True)
        (bin_ / "agentj").write_text(f"#!/bin/sh\nexec {sys.executable} -c 'from agentj.cli import main; main()' \"$@\"\n")
        (bin_ / "agentj").chmod(0o700)
        return subprocess.run(["bash", "-c", line], env={**self.env, "PATH": f"{bin_}:{self.env['PATH']}"}, cwd=self.home, capture_output=True, text=True, timeout=90)

    def doctor(self):
        r = subprocess.run([sys.executable, "-c", "import json; from agentj import doctor; from agentj.state import State; print(json.dumps(doctor.check_agent(State()), ensure_ascii=False))"],
                           env=self.env, cwd=self.home, capture_output=True, text=True, timeout=60)
        self.note("agentj doctor, the agent row", json.loads(r.stdout) if r.returncode == 0 else r.stderr[-400:])

    def down(self):
        self.child.stdin.close()
        self.child.wait(30)

    def close(self):
        for c in self.children:
            if c.poll() is None:
                c.kill()
        with contextlib.suppress(Exception):
            self.oc("service", "stop")
        self.model.shutdown()
        for f in ("host.log",):
            p = self.home / "state" / f
            if p.exists():
                keep = [x for x in p.read_text().splitlines() if re.search(r"attach|agent_(on|start|not_ready|prepare)|shared_pin|opencode|fence", x)]
                print(f"[{self.name}] host.log:\n  " + "\n  ".join(x.replace(str(self.home), "~")[:260] for x in keep[-14:]), flush=True)
        shutil.rmtree(self.home, ignore_errors=True)


def attached(lab, directory):
    """The students' settings: shared, the folder of the open TUI, its port, its session, its password in the service."""
    lab.agentj("agent", "opencode", "--dir", str(lab.home / "coding"), "--model", MODEL)
    lab.own_server()
    sid = lab.session(directory)
    for k, v in (("session_mode", "shared"), ("working_root", str(directory)), ("shared_opencode_port", str(lab.port)), ("shared_session_id", sid)):
        lab.agentj("config", "set", "agent." + k, v)
    lab.sid, lab.extra = sid, {"OPENCODE_SERVER_PASSWORD": lab.reg["password"]}
    return sid


def back(lab, reset=False):
    """The line sent to the students on 12-25, as it was sent; `reset` adds `agentj agent reset`."""
    lab.agentj("config", "set", "agent.working_root", str(lab.home / "coding"))
    lab.agentj("config", "set", "agent.session_mode", "independent")
    lab.agentj("config", "unset", "agent.shared_opencode_port")
    lab.agentj("config", "unset", "agent.shared_session_id")
    if reset:
        lab.agentj("agent", "reset")


def case_reset(lab, directory=None, reset=True):
    """The way back alone: is the phone answered, and in whose conversation?"""
    sid = attached(lab, directory or lab.home)
    lab.up(**lab.extra)
    lab.ask(say="one")
    lab.down()
    back(lab, reset)
    lab.up(**lab.extra)                                  # the password stays in the plist / unit: it must not matter
    lab.ask(say="after the way back")
    lab.note("the phone's conversation is the terminal's one", json.loads((lab.home / "state/agent.json").read_text()).get("opencode") == sid)
    lab.ask(slash="model")
    lab.down()


LINE = ("rm -rf ~/.opencode/plugins/agentj-dispatch; agentj config set agent.working_root ~/coding; agentj config set agent.session_mode independent; "
        "agentj config unset agent.shared_opencode_port; agentj config unset agent.shared_session_id; agentj agent reset")


def terminal(lab, sid, text):
    """The owner types in their own terminal session: does their own OpenCode still answer?"""
    lab.api("POST", f"/api/session/{sid}/prompt", {"text": text})
    said = ""
    for _ in range(60):
        time.sleep(.25)
        said = json.dumps(lab.api("GET", f"/api/session/{sid}/message"), ensure_ascii=False)
        if "MODEL-REPLY to " + text in said or '"error"' in said:
            break
    lab.note("typed in the terminal: " + text, {"answered": "MODEL-REPLY to " + text in said, "tail": said[-260:]})


def case_terminal(lab):
    """The owner's own OpenCode while Agent J is attached, while it is stopped, and after the way back (OpenCode never restarted)."""
    sid = attached(lab, lab.home)
    terminal(lab, sid, "alpha before")
    lab.up(**lab.extra)
    lab.ask(say="one")
    # the folder was opened before the plugin existed; a restarted OpenCode loads it
    lab.oc("service", "stop")
    lab.own_server()
    lab.ask(say="two")
    terminal(lab, sid, "beta attached")
    lab.down()
    terminal(lab, sid, "gamma stopped")
    lab.agentj("config", "set", "agent.working_root", str(lab.home / "coding"))
    lab.agentj("config", "set", "agent.session_mode", "independent")
    lab.up(DEEPSEEK_API_KEY=KEY, **lab.extra)
    lab.ask(say="three independent")
    terminal(lab, sid, "delta after the way back")
    lab.down()


def case_own(lab, directory=None):
    """0.33.5: attached; OpenCode comes back on another port with another password; the phone says so with one line; that line,
    as the phone shows it, is pasted into a shell and the next message is answered. doctor is asked at every step."""
    attached(lab, directory or lab.home)
    lab.connect_key()
    lab.up(**lab.extra)
    lab.ask(say="one")
    lab.down()
    lab.env.update(lab.extra)
    lab.doctor()
    lab.up(**lab.extra)
    lab.note("agentj service restart", "service started again, OpenCode untouched")
    lab.ask(say="two")
    lab.oc("service", "stop")
    lab.oc("service", "set", "port", str(free()))
    lab.own_server()
    got = lab.ask(say="three, OpenCode has another port")
    lab.down()
    lab.doctor()
    line = re.search(r"```sh\n(.*?)\n```", got["phone"][-1], re.S).group(1)
    r = lab.shell(line.replace(" && agentj service restart", ""))
    lab.note("$ " + line, {"exit": r.returncode, "ok lines": r.stdout.count('"ok": true'), "stderr": r.stderr[-300:]})
    lab.up(**lab.extra)
    lab.ask(say="four, after the line")
    lab.note("the phone's conversation", (json.loads((lab.home / "state/agent.json").read_text()).get("opencode"), "terminal's", lab.sid))
    lab.ask(slash="model")
    lab.down()
    lab.doctor()


def case_own2(lab):
    """The same when the terminal was already in ~/coding."""
    case_own(lab, lab.home / "coding")


def case_line(lab, directory=None):
    """The corrected line, pasted into a shell word for word (`agentj service restart` = the service child started again). The key is
    where /connect puts it: in OpenCode, not in the service."""
    attached(lab, directory or lab.home)
    lab.connect_key()
    lab.up(**lab.extra)
    lab.ask(say="one")
    lab.down()
    r = lab.shell(LINE)
    lab.note("$ " + LINE, {"exit": r.returncode, "ok lines": r.stdout.count('"ok": true'), "stderr": r.stderr[-300:]})
    lab.up(**lab.extra)
    lab.ask(say="after the line")
    lab.note("the phone's conversation", (json.loads((lab.home / "state/agent.json").read_text()).get("opencode"), "terminal's", lab.sid))
    lab.ask(slash="model")
    lab.down()


def case_line2(lab):
    """The same line when the terminal was already in ~/coding."""
    case_line(lab, lab.home / "coding")


def case_samefolder(lab):
    """The way back without touching working_root: Agent J stays in the terminal's folder."""
    attached(lab, lab.home)
    lab.up(**lab.extra)
    lab.ask(say="one")
    lab.down()
    lab.agentj("config", "set", "agent.session_mode", "independent")
    lab.agentj("config", "unset", "agent.shared_opencode_port")
    lab.agentj("config", "unset", "agent.shared_session_id")
    lab.agentj("agent", "reset")
    lab.up(DEEPSEEK_API_KEY=KEY, **lab.extra)
    lab.ask(say="after the way back")
    lab.down()


def case_samedir(lab):
    """The terminal was already in ~/coding; the line as it was sent."""
    case_reset(lab, lab.home / "coding", False)


def case_student(lab):
    sid = attached(lab, lab.home)
    lab.up(**lab.extra)
    lab.ask(say="one")
    lab.ask(ready=1)
    lab.ask(slash="model")
    lab.down()
    lab.up(**lab.extra)
    lab.note("agentj service restart", "service started again, OpenCode untouched")
    lab.ask(say="two")
    lab.ask(ready=1)
    lab.down()
    back(lab)
    lab.up(**lab.extra)                                  # the password stays in the plist / unit: it must not matter
    got = lab.ask(say="three")
    lab.ask(ready=1)
    now = json.loads((lab.home / "state/agent.json").read_text()).get("opencode")
    lab.note("the phone's conversation is the terminal's one", now == sid)
    lab.down()
    return got


def case_moved(lab):
    """Attached, then the OpenCode server comes back on another port, with another password."""
    attached(lab, lab.home)
    lab.up(**lab.extra)
    lab.ask(say="one")
    lab.oc("service", "stop")
    lab.oc("service", "set", "port", str(free()))
    lab.own_server()
    lab.ask(say="two, other port")
    lab.down()
    lab.agentj("config", "set", "agent.shared_opencode_port", str(lab.port))
    lab.up(OPENCODE_SERVER_PASSWORD="an-old-password")
    lab.ask(say="three, other password")
    lab.down()


def case_key(lab):
    """Independent session; the DeepSeek key only in the terminal, then the ways that do reach the background service."""
    lab.agentj("agent", "opencode", "--dir", str(lab.home / "coding"), "--model", MODEL)
    lab.agentj("config", "unset", "agent.shared_opencode_port")          # never set
    lab.agentj("config", "unset", "agent.shared_session_id")
    lab.up()
    lab.ask(say="key only in the terminal")
    lab.down()
    lab.up(DEEPSEEK_API_KEY=KEY)
    lab.ask(say="key in the service environment")
    lab.down()
    lab.own_server(key=False)
    lab.session(lab.home / "coding")
    print("integrations", json.dumps(lab.api("GET", "/api/integration"))[:1500], lab.oc("models")[-300:], lab.oc("auth", "list")[-300:], flush=True)
    doc = lab.api("GET", "/openapi.json") if False else {}
    lab.connect_key()
    lab.up()
    lab.ask(say="key stored in OpenCode")
    lab.down()


# ---- vr-oc-fence-prepare-1225: isolation on, and what an earlier Agent J may have left where OpenCode looks for plugins
def isolated(lab, on=True):
    lab.agentj("agent", "opencode", "--dir", str(lab.home / "coding"), "--model", MODEL)
    lab.agentj("config", "set", "agent.session_mode", "independent")
    isolation(lab, on)


def isolation(lab, on):
    """The phone's switch, as it is stored (the command asks a paired phone, which the lab has not)."""
    code = ("import json; from agentj import isolation as i, preferences as p; from agentj.state import State, _write_private; v = %r; p.ensure(); "
            "p.path().write_text(p.edit(p.path().read_text(), i.KEY, v)); _write_private(i.choice_path(State()), json.dumps(i.record(v)).encode())" % on)
    subprocess.run([sys.executable, "-c", code], env=lab.env, check=True, timeout=60)


def left(lab, rel, v1=False):
    """The file an Agent J wrote for a channel that is closed now. rel = the folder that holds `plugins/`."""
    code = ("import sys; from agentj import main_opencode_hook as a, shared_opencode_hook as b; "
            "(b if sys.argv[3] else a).install(sys.argv[1], sys.argv[2])")
    d = pathlib.Path(tempfile.mkdtemp(prefix="left-", dir=lab.home))
    subprocess.run([sys.executable, "-c", code, str(d), str(lab.home / "state/agentperm/shared-opencode.sock"), "1" if v1 else ""],
                   env=lab.env, check=True, timeout=60)
    to = lab.home / rel / "plugins"
    to.mkdir(parents=True, exist_ok=True)
    for x in (d / ".opencode/plugins").iterdir():
        shutil.move(str(x), str(to / x.name))
    shutil.rmtree(d)
    lab.note("left behind", [str(x.relative_to(lab.home)) for x in to.rglob("*.js")])


def start_row(lab):
    """The doctor row of a host that has one (0.33.5)."""
    r = subprocess.run([sys.executable, "-c", "import json; from agentj import doctor; from agentj.state import State; print(json.dumps(doctor.check_opencode(State()), ensure_ascii=False))"],
                       env=lab.env, cwd=lab.home, capture_output=True, text=True, timeout=90)
    lab.note("agentj doctor, the OpenCode row", json.loads(r.stdout) if r.returncode == 0 else "none")


def settings(lab):
    return (lab.home / ".config/agentj/config.json5").read_bytes()


def fenced_say(lab, on=True, again=True):
    start_row(lab)
    before = settings(lab)
    lab.up(DEEPSEEK_API_KEY=KEY)
    got = lab.ask(say="hello")
    lab.ask(ready=1)
    lab.down()
    if again:                                            # and the same after `agentj service restart`
        lab.up(DEEPSEEK_API_KEY=KEY)
        lab.ask(say="hello again")
        lab.down()
    lab.note("the settings afterwards", "unchanged" if settings(lab) == before else "CHANGED")
    return got


def case_fence(lab, on=True):
    isolated(lab, on)
    fenced_say(lab)


def case_fenceown(lab):
    """The owner's own OpenCode server runs outside the fence, on the same database, while ours starts inside it."""
    isolated(lab)
    lab.own_server()
    lab.session(lab.home)
    fenced_say(lab)


def case_fenceline(lab):
    """Attached, the line of 12-25, isolation on: the student's computer."""
    attached(lab, lab.home)
    lab.connect_key()
    isolation(lab, True)
    lab.up(**lab.extra)
    lab.ask(say="one")
    lab.down()
    r = lab.shell(LINE)
    lab.note("$ " + LINE, {"exit": r.returncode, "ok lines": r.stdout.count('"ok": true'), "stderr": r.stderr[-300:]})
    lab.up(**lab.extra)
    lab.ask(say="after the line")
    lab.down()


def case_fencelive(lab):
    """The line while the attached service still runs, which is how it is pasted; the service restarts afterwards."""
    attached(lab, lab.home)
    lab.connect_key()
    isolation(lab, True)
    lab.up(**lab.extra)
    lab.ask(say="one")
    r = lab.shell(LINE)
    lab.note("$ " + LINE, {"exit": r.returncode, "ok lines": r.stdout.count('"ok": true'), "stderr": r.stderr[-300:]})
    lab.ask(say="before the restart")
    lab.down()
    lab.note("plugins now", [str(x.relative_to(lab.home)) for x in lab.home.rglob("plugins/**/*.js") if "node_modules" not in str(x)])
    lab.up(**lab.extra)
    lab.ask(say="after the restart")
    lab.down()


def case_macfence(lab):
    """A stand-in for the macOS fence, not a Mac: the hook gets no answer about the processes above it (`deny process-info*`).
    The Linux fence also numbers processes anew (OpenCode is 1, the walk up ends there); a Mac does not, hence the made-up parent.
    Real OpenCode, real plugin, real hook script; everything else is the Linux fence."""
    isolated(lab)
    shim, wrap = lab.home / "python-lab", lab.home / "hidden.py"
    wrap.write_text("""import builtins, os, runpy, sys
os.getppid = lambda: 4242
real = builtins.open
def closed(p, *a, **k):
    if str(p).startswith('/proc/'):
        raise FileNotFoundError(p)
    return real(p, *a, **k)
builtins.open = closed
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name='__main__')
""")
    shim.write_text(f"""#!/bin/sh
case "$1" in */shared_hook.py) exec {sys.executable} {wrap} "$@";; esac
exec {sys.executable} "$@"
""")
    shim.chmod(0o700)
    lab.env["AJ_LAB_PYTHON"] = str(shim)
    fenced_say(lab)


def case_foreign(lab):
    """Another Agent J's plugin in the home folder: the phone and doctor name it; its line, pasted, is enough."""
    isolated(lab)
    left(lab, ".opencode")
    f = next((lab.home / ".opencode/plugins").rglob("index.js"))
    f.write_text(f.read_text().replace(str(lab.home / "state"), str(lab.home / "seat2")))
    start_row(lab)
    lab.up(DEEPSEEK_API_KEY=KEY)
    got = lab.ask(say="hello")
    lab.down()
    line = re.search(r"```sh\n(.*?)\n```", got["phone"][-1], re.S)
    if line:
        r = lab.shell(line.group(1).replace(" && agentj service restart", ""))
        lab.note("$ " + line.group(1).replace(str(lab.home), "~"), {"exit": r.returncode, "stderr": r.stderr[-300:]})
    lab.up(DEEPSEEK_API_KEY=KEY)
    lab.ask(say="after the line")
    lab.down()


def case_norestart(lab):
    """0.33.4: the left plugin removed while the service runs. Is the next message enough, without a restart?"""
    isolated(lab)
    left(lab, ".opencode")
    lab.up(DEEPSEEK_API_KEY=KEY)
    lab.ask(say="hello")
    lab.shell("rm -rf ~/.opencode/plugins/agentj-dispatch")
    lab.ask(say="after the removal")
    lab.down()


def _left(rel, v1, on):
    def case(lab):
        isolated(lab, on)
        left(lab, rel, v1)
        fenced_say(lab, again=False)
    return case


for _on in (True, False):
    for _name, _rel, _v1 in (("home", ".opencode", False), ("conf", ".config/opencode", False), ("home1", ".opencode", True),
                             ("conf1", ".config/opencode", True), ("work1", "coding/.opencode", True)):
        globals()[f"case_{'f' if _on else 'u'}left{_name}"] = _left(_rel, _v1, _on)


CASES = {k[5:]: v for k, v in list(globals().items()) if k.startswith("case_")}


def main():
    args = [a for i, a in enumerate(sys.argv[1:], 1) if not a.startswith("--") and sys.argv[i - 1] != "--host"]
    if not OC:
        sys.exit("no OpenCode: set AJ_LIVE_OPENCODE")
    print("OpenCode", subprocess.run([OC, "--version"], capture_output=True, text=True).stdout.strip(), "· host", HOST, flush=True)
    bad = []

    room = threading.Semaphore(int(os.environ.get("AJ_LAB_JOBS", "4")))      # free ports are guessed: too many at once collide

    def one(name):
        with room:
            run(name)

    def run(name):
        lab = Lab(name)
        try:
            CASES[name](lab)
        except Exception as e:  # noqa: BLE001 — every case reports, none hides another
            bad.append(name)
            print(f"[{name}] STOPPED {type(e).__name__}: {e}", flush=True)
        finally:
            lab.close()
    jobs = [threading.Thread(target=one, args=(n,)) for n in (args or CASES)]
    [j.start() for j in jobs]
    [j.join() for j in jobs]
    sys.exit(bool(bad))


if __name__ == "__main__":
    service() if "--service" in sys.argv else main()
