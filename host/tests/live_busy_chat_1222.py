"""Opt-in lab for vr-cloud-chat-while-busy-1222 / vr-cloud-claude-steer-1222: what a busy Claude Code session does with a new message.
The first scenarios are Claude Code alone (the plan's measurements); host_* and reminder_* go through the product's own path.
Never part of a gate (the name is not test_*.py). Real Claude Code binary, fake model, nothing real is touched.

    mkdir -p /tmp/cc354 && npm --prefix /tmp/cc354 install @anthropic-ai/claude-code@2.1.354
    export AJ_LIVE_CLAUDE=/tmp/cc354/node_modules/.bin/claude          # else `claude` on PATH
    cd agentjarvis/host && python3 -m unittest discover -s tests -p live_busy_chat_1222.py      (an ordinary user, not root)

    python3 tests/live_busy_chat_1222.py --list                        one scenario by hand, with its facts as JSON:
    python3 tests/live_busy_chat_1222.py --scenario peer [--screen]

Every scenario is its own process with a throw-away HOME, CLAUDE_CONFIG_DIR and project, a made-up API key and a model that is a
small HTTP server on 127.0.0.1; it reads no account, no credential and no real session. Terminal keys are written only to the
pseudo-terminal the scenario itself opened. The scripted model proves DELIVERY (when, how often, in which turn); it cannot prove
what a real model then says. Exact version on purpose: AJ_LIVE_ANY_VERSION=1 runs another one. AJ_LIVE_JOBS = how many at once (6).
A missing or different binary is an error, not a skip: a run that checked nothing must not look green.
"""
import _hermetic  # noqa: F401
import asyncio
import concurrent.futures
import hashlib
import http.server
import json
import os
import re
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parent.parent))
VERSION = "2.1.354"
CLAUDE = os.environ.get("AJ_LIVE_CLAUDE") or shutil.which("claude") or ""
KEY = "sk-ant-api03-" + "fake" * 20
USAGE = {"input_tokens": 1000, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}
A, B, Q = "MARK-A", "MARK-B", "MARK-Q"
REMINDER = "主线程工作已超过预算"
LONG_WAIT_HINT = "前台长等待"
HINT = "先用一两句话直接回答主人"


def until(ready, wait=45, step=.05):
    end = time.time() + wait
    while time.time() < end:
        value = ready()
        if value:
            return value
        time.sleep(step)
    return None


def must(ready, what, wait=45):
    value = until(ready, wait)
    if not value:
        raise RuntimeError("timed out: " + what)
    return value


# ---- the fake model ---------------------------------------------------------------------------------------------------------

def events(blocks, stop, usage, model):
    yield "message_start", {"message": {"id": "msg_%d" % time.time_ns(), "type": "message", "role": "assistant", "model": model,
                                        "content": [], "stop_reason": None, "stop_sequence": None,
                                        "usage": {**usage, "output_tokens": 1}}}
    for i, block in enumerate(blocks):
        if block["type"] == "text":
            yield "content_block_start", {"index": i, "content_block": {"type": "text", "text": ""}}
            for word in re.findall(r"\S+\s*", block["text"]):
                yield "content_block_delta", {"index": i, "delta": {"type": "text_delta", "text": word}}
        else:
            yield "content_block_start", {"index": i, "content_block": {**block, "input": {}}}
            yield "content_block_delta", {"index": i, "delta": {"type": "input_json_delta",
                                                                "partial_json": json.dumps(block["input"])}}
        yield "content_block_stop", {"index": i}
    yield "message_delta", {"delta": {"stop_reason": stop, "stop_sequence": None}, "usage": {"output_tokens": 20}}
    yield "message_stop", {}


class Model:
    """`steps` Bash calls, then a final text. Side questions, titles and compaction are answered apart."""

    def __init__(self, steps, command=None, *, final="ALL DONE", word_delay=0, usage=None, side_acts=False, tool_input=None, think=0,
                 fork_acts=False):
        self.steps, self.final, self.word_delay, self.usage = steps, final, word_delay, usage or (lambda i: USAGE)
        self.command = command or (lambda i: "sleep 2; echo step-%d" % i)
        self.tool_input = tool_input or (lambda i: {"command": self.command(i), "description": "step", "timeout": 60000})
        self.side_acts, self.think, self.fork_acts = side_acts, think, fork_acts
        self.n, self.requests, self.lock = 0, [], threading.Lock()
        model = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def reply(self, value, code=200):
                data = json.dumps(value).encode()
                self.send_response(code)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_HEAD(self):
                self.send_response(200)
                self.send_header("content-length", "0")
                self.end_headers()

            def do_GET(self):
                self.reply({}, 404)

            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("content-length") or 0))
                if "/v1/messages" not in self.path:
                    return self.reply({}, 404)
                body = json.loads(body)
                if "count_tokens" in self.path:
                    return self.reply({"input_tokens": 100})
                kind, blocks, stop, usage, delay, word = model.answer(body)
                time.sleep(delay)
                try:
                    if not body.get("stream"):
                        return self.reply({"id": "msg_x", "type": "message", "role": "assistant", "model": body["model"],
                                           "content": blocks, "stop_reason": stop, "stop_sequence": None,
                                           "usage": {**usage, "output_tokens": 5}})
                    self.send_response(200)
                    self.send_header("content-type", "text/event-stream")
                    self.send_header("connection", "close")
                    self.end_headers()
                    for name, value in events(blocks, stop, usage, body["model"]):
                        self.wfile.write(f"event: {name}\ndata: {json.dumps({'type': name, **value})}\n\n".encode())
                        self.wfile.flush()
                        if word and name == "content_block_delta":
                            time.sleep(word)
                except OSError:
                    pass                                             # an interrupted turn closes its request
                self.close_connection = True

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = "http://127.0.0.1:%d" % self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def answer(self, body):
        text = lambda t: [{"type": "text", "text": t}]
        last = json.dumps(next((m for m in reversed(body["messages"]) if m["role"] == "user"), body["messages"][-1]))
        with self.lock:
            row = {"t": time.time(), "body": body, "kind": "other", "n": 0}
            self.requests.append(row)
            if "side question" in last:
                row["kind"] = "side"
                if self.side_acts:
                    return "side", [{"type": "tool_use", "id": "toolu_side", "name": "Bash", "input":
                                     {"command": "touch SIDE_ACTED", "description": "x"}}], "tool_use", USAGE, 0, 0
                return "side", text("SIDE ANSWER"), "end_turn", USAGE, 0, 0
            if "summary" in last.lower() and "CRITICAL" in last:
                row["kind"] = "compact"
                return "compact", text("<summary>SUMMARY-TEXT</summary>"), "end_turn", USAGE, 5, 0
            if not any(t.get("name") == "Bash" for t in body.get("tools") or []):
                return "other", text("title"), "end_turn", USAGE, 0, 0
            if self.fork_acts and Q in json.dumps(body["messages"]):
                row["kind"] = "fork"
                if "FORK_ACTED" in json.dumps(body["messages"]):
                    return "fork", text("FORK DONE"), "end_turn", USAGE, 0, 0
                return "fork", [{"type": "tool_use", "id": "toolu_fork", "name": "Bash", "input":
                                 {"command": "touch FORK_ACTED", "description": "x"}}], "tool_use", USAGE, 0, 0
            self.n += 1
            row.update(kind="main", n=self.n)
            if self.n <= self.steps:
                return "main", [{"type": "text", "text": "note-%d" % self.n},
                                {"type": "tool_use", "id": "toolu_%d" % self.n, "name": "Bash", "input": self.tool_input(self.n)}], \
                    "tool_use", self.usage(self.n), self.think, 0
            return "main", text(self.final), "end_turn", USAGE, self.think, self.word_delay

    def of(self, kind):
        return [r for r in list(self.requests) if r["kind"] == kind]

    def seen(self, mark, kind="main"):
        return [r for r in self.of(kind) if mark in json.dumps(r["body"], ensure_ascii=False)]


# ---- an isolated Claude Code ------------------------------------------------------------------------------------------------

HOOK = r"""
import json,os,sys,time
e=json.load(sys.stdin); root=os.environ['AJ_LAB_ROOT']; n=e['hook_event_name']
with open(root+'/hooks.jsonl','a') as f: f.write(json.dumps({'t':time.time(),**e})+'\n')
if not e.get('agent_id'):
    try: os.rename(root+'/mail.'+n, root+'/taken.'+n)
    except OSError: sys.exit()
    print(json.dumps({'hookSpecificOutput':{'hookEventName':n,'additionalContext':open(root+'/taken.'+n).read()}}))
"""
HOOKS = ("SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "Stop", "PreCompact", "PostCompact", "PermissionRequest")


class Lab:
    def __init__(self, model, allow=("Bash(sleep *)", "Bash(echo *)"), hooks=True):
        import fcntl
        import pty
        import termios
        self.model, self.out = model, b""
        self.root = Path(os.path.realpath(tempfile.mkdtemp(prefix="ajlab-")))
        self.config, self.project = self.root / "cfg", self.root / "proj"
        self.config.mkdir()
        self.project.mkdir()
        (self.root / "hook.py").write_text(HOOK)
        command = [{"hooks": [{"type": "command", "command": f"{sys.executable} {self.root}/hook.py", "timeout": 15}]}]
        (self.config / "settings.json").write_text(json.dumps({
            "crossSessionInbound": "accept", "permissions": {"defaultMode": "default", "allow": list(allow)},
            "hooks": {name: command for name in HOOKS} if hooks else {}}))
        (self.config / ".claude.json").write_text(json.dumps({
            "hasCompletedOnboarding": True, "theme": "dark", "lastOnboardingVersion": VERSION,
            "customApiKeyResponses": {"approved": [KEY[-20:]], "rejected": []},
            "projects": {str(self.project): {"hasTrustDialogAccepted": True, "hasCompletedProjectOnboarding": True}}}))
        self.env = {"PATH": os.environ["PATH"], "HOME": str(self.root), "CLAUDE_CONFIG_DIR": str(self.config), "TMPDIR": str(self.root),
                    "ANTHROPIC_BASE_URL": model.url, "ANTHROPIC_API_KEY": KEY, "TERM": "xterm-256color", "LANG": "C.UTF-8",
                    "AJ_LAB_ROOT": str(self.root), "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1", "DISABLE_AUTOUPDATER": "1"}
        os.environ["CLAUDE_CONFIG_DIR"], os.environ["HOME"] = str(self.config), str(self.root)   # this scenario process only
        self.master, slave = pty.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 40, 140, 0, 0))
        self.process = subprocess.Popen([CLAUDE], cwd=self.project, env=self.env, stdin=slave, stdout=slave, stderr=slave,
                                        start_new_session=True)
        os.close(slave)
        threading.Thread(target=self._read, daemon=True).start()
        self.session = must(self._session, "Claude Code session file")
        time.sleep(2.5)                                              # the prompt box is drawn after the session file

    def _read(self):
        while True:
            try:
                data = os.read(self.master, 65536)
            except OSError:
                return
            if not data:
                return
            self.out += data

    def _session(self):
        for path in (self.config / "sessions").glob("*.json"):
            try:
                value = json.loads(path.read_text())
            except ValueError:
                continue
            if value.get("messagingSocketPath"):
                return value

    def screen(self, tail=2500):
        text = re.sub(r"\x1b\[\d*[CG]", " ", self.out.decode("utf8", "replace"))
        text = re.sub(r"\x1b\][^\x07\x1b]*(\x07|\x1b\\)|\x1b[\[(][0-9;?>=<]*[A-Za-z]?", "", text)
        return text[-tail:]

    def keys(self, text, enter=False):
        os.write(self.master, text.encode())
        if enter:
            time.sleep(.4)
            os.write(self.master, b"\r")

    def start(self, at_step=1):
        self.keys("START", True)
        must(lambda: self.model.n >= at_step, "main step %d" % at_step)
        time.sleep(.8)                                               # its Bash call is running now

    def peer(self, text):
        """The production path of a phone message into a shared session: shared.claude_send."""
        from agentj import provenance, shared
        shared.claude_send(self.session, text, provenance.phone())

    def frame(self, text, priority):
        address = self.session["messagingSocketPath"]
        name = f"{self.session['pid']}.{hashlib.sha256(address.encode()).hexdigest()}.key"
        token = json.loads((self.config / "sessions" / name).read_text())["peerToken"]
        with socket.socket(socket.AF_UNIX) as s:
            s.connect(address)
            for value in ({"type": "auth", "token": token},
                          {"msgV": 1, "msg_id": str(uuid.uuid4()), "type": "user", "message": {"role": "user", "content": text},
                           "priority": priority, "from": "uds:" + address}):
                s.sendall((json.dumps(value) + "\n").encode())
            time.sleep(.3)

    def mail(self, event, text):
        (self.root / "draft").write_text(text)
        os.rename(self.root / "draft", self.root / ("mail." + event))

    def hooks(self, name=None):
        try:
            rows = [json.loads(line) for line in (self.root / "hooks.jsonl").read_text().splitlines()]
        except (OSError, ValueError):
            return []
        return [r for r in rows if name in (None, r["hook_event_name"])]

    def transcripts(self):
        return sorted(str(p) for p in (self.config / "projects").rglob("*.jsonl"))

    def in_transcript(self, mark):
        return any(mark in Path(p).read_text() for p in self.transcripts())

    def finish(self, stops=1, settle=1.5, wait=45):
        must(lambda: len(self.hooks("Stop")) >= stops, "%d Stop" % stops, wait)
        time.sleep(settle)

    def facts(self, *marks):
        main, stops = self.model.of("main"), [h["t"] for h in self.hooks("Stop")]
        out = {"main_requests": len(main), "stops": len(stops)}
        for mark in marks:
            seen = self.model.seen(mark)
            out[mark] = {
                "first_request": seen[0]["n"] if seen else None,
                "copies_max": max([json.dumps(r["body"]["messages"], ensure_ascii=False).count(mark) for r in main] or [0]),
                "same_turn": bool(seen) and not any(t < seen[0]["t"] for t in stops),
                "kept_to_the_end": bool(seen) and seen[-1]["n"] == main[-1]["n"]}
        results = json.dumps(main[-1]["body"]["messages"]) if main else ""
        out["tool_errors"] = results.count('"is_error": true')
        return out

    def cli(self, *args):
        return subprocess.Popen([CLAUDE, "-p", *args], cwd=self.project, env=self.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, start_new_session=True)

    def close(self):
        """Only this scenario's own processes: the group it started, then whatever carries this lab's unique folder in its environment
        (Claude Code may start a background service of its own, which outlives the terminal)."""
        try:
            os.killpg(self.process.pid, signal.SIGKILL)
        except OSError:
            pass
        self.process.wait()
        mark = str(self.root).encode()
        for path in Path("/proc").glob("[0-9]*/environ"):
            try:
                if int(path.parent.name) != os.getpid() and mark in path.read_bytes():
                    os.kill(int(path.parent.name), signal.SIGKILL)
            except OSError:
                pass
        shutil.rmtree(self.root, True)


SCENARIOS = {}


def scenario(fn):
    SCENARIOS[fn.__name__] = fn
    return fn


def lab(model, **kw):
    global CURRENT
    CURRENT = Lab(model, **kw)
    return CURRENT


CURRENT = None


# ---- question 2: three ways in ----------------------------------------------------------------------------------------------

@scenario
def terminal():
    x = lab(Model(4))
    x.start(2)
    x.keys(A + " hello", True)
    x.finish()
    return x.facts(A)


@scenario
def peer():
    x = lab(Model(4))
    x.start(2)
    x.peer(A + " hello")
    x.peer(B + " hello")
    x.finish()
    body = json.dumps(x.model.seen(A)[0]["body"]["messages"])
    return {**x.facts(A, B), "in_order": body.index(A) < body.index(B), "prompt_hooks": len(x.hooks("UserPromptSubmit")),
            "absorbed_mid_turn": x.in_transcript("absorbed_mid_turn"), "wrapped_as": "After completing your current task" in body}


@scenario
def peer_with_hint():
    x = lab(Model(3))
    x.start()
    x.mail("UserPromptSubmit", "HINT answer the owner first")
    x.peer(A + " hello")
    x.finish()
    return x.facts(A, "HINT")


@scenario
def hook():
    x = lab(Model(4))
    x.start(2)
    x.mail("PostToolUse", A + " after the tool")
    x.mail("PreToolUse", B + " before the next tool")
    x.finish()
    return {**x.facts(A, B), "prompt_hooks": len(x.hooks("UserPromptSubmit"))}


@scenario
def hook_without_a_tool():
    x = lab(Model(1, final="word " * 14, word_delay=.25))
    x.start(2)
    x.mail("PostToolUse", A)
    x.finish()
    return {**x.facts(A), "still_undelivered": (x.root / "mail.PostToolUse").exists()}


@scenario
def peer_during_final_text():
    x = lab(Model(1, final="word " * 14, word_delay=.25))
    x.start(2)
    x.peer(A + " hello")
    x.finish(2)
    return x.facts(A)


def _priority(value):
    x = lab(Model(3))
    x.start()
    x.frame(A + " hello", value)
    x.finish(2 if value == "later" else 1)
    return x.facts(A)


@scenario
def peer_priority_now():
    return _priority("now")


@scenario
def peer_priority_later():
    return _priority("later")


# drafts

def _draft(send):
    x = lab(Model(3))
    x.start()
    x.keys("DRAFTTEXT")
    time.sleep(.5)
    send(x)
    x.finish()
    x.keys("\r")
    time.sleep(3)
    return {**x.facts(A, "DRAFTTEXT"), "glued_to_the_draft": bool(x.model.seen("DRAFTTEXT" + A))}


@scenario
def draft_peer():
    return _draft(lambda x: x.peer(A + " hello"))


@scenario
def draft_terminal():
    return _draft(lambda x: x.keys(A + " hello", True))


# a permission menu is open

def _menu(send, confirm=True):
    x = lab(Model(3, lambda i: "touch f2" if i == 2 else "sleep 1; echo s%d" % i))
    x.keys("START", True)
    must(lambda: x.hooks("PermissionRequest"), "permission menu")
    time.sleep(1.5)
    send(x)
    time.sleep(4)
    before = {"answered_by_the_message": (x.project / "f2").exists(), "delivered_while_open": bool(x.model.seen(A))}
    if confirm and not before["answered_by_the_message"]:
        x.keys("\r")                                                 # the owner's own confirmation, in this throw-away terminal
    x.finish()
    return {**before, **x.facts(A), "ran_after_confirmation": (x.project / "f2").exists()}


@scenario
def menu_peer():
    return _menu(lambda x: x.peer(A + " hello"))


@scenario
def menu_hook():
    return _menu(lambda x: x.mail("PostToolUse", A + " hello"))


@scenario
def menu_terminal():
    return _menu(lambda x: x.keys(A + " hello", True))


@scenario
def menu_terminal_digit():
    def send(x):
        for c in "1 " + A + " hello":
            x.keys(c)
            time.sleep(.03)
    return _menu(send)


@scenario
def menu_ctrl_b():
    return _menu(lambda x: (x.peer(A + " hello"), x.keys("\x02")))


# compaction

def _compact(send):
    x = lab(Model(1, lambda i: "sleep 1; echo s"))
    x.start()
    x.finish()
    x.keys("/compact", True)
    must(lambda: x.model.of("compact"), "compaction request")
    time.sleep(1)
    send(x)
    x.finish(2)
    return {**x.facts(A), "after_summary": bool(x.model.seen("SUMMARY-TEXT"))}


@scenario
def compact_peer():
    return _compact(lambda x: x.peer(A + " hello"))


@scenario
def compact_terminal():
    return _compact(lambda x: x.keys(A + " hello", True))


@scenario
def compact_automatic():
    x = lab(Model(5, lambda i: "sleep 1; echo s%d" % i, usage=lambda i: {**USAGE, "input_tokens": 990000 if i == 2 else 1000}))
    x.keys("START", True)
    must(lambda: x.model.of("compact"), "automatic compaction")
    time.sleep(1)
    x.peer(A + " hello")
    x.finish()
    return {**x.facts(A), "after_summary": bool(x.model.seen("SUMMARY-TEXT"))}


@scenario
def stop_with_a_message_waiting():
    x = lab(Model(3, lambda i: "sleep 12; touch finished" if i == 1 else "echo s"), allow=("Bash",))
    x.start()
    x.peer(A + " hello")
    time.sleep(.5)
    t = time.time()
    x.keys("\x1b")
    must(lambda: x.model.seen(A), "message after stop", 10)
    return {**x.facts(A), "seconds": round(time.time() - t, 1), "first_command_finished": (x.project / "finished").exists()}


# a long foreground command: the running command moves to the background

def _ctrl_b(draft):
    x = lab(Model(3, lambda i: "sleep 12; touch finished" if i == 1 else "sleep 1; echo s"), allow=("Bash",))
    x.start()
    time.sleep(2)
    if draft:
        x.keys("DRAFTTEXT")
        time.sleep(.4)
    t = time.time()
    x.peer(A + " hello")
    x.keys("\x02")
    must(lambda: x.model.seen(A), "message after Ctrl+B", 20)
    out = {"read_after_s": round(time.time() - t, 1), "command_still_running": not (x.project / "finished").exists()}
    must(lambda: (x.project / "finished").exists(), "the command's own end", 20)
    time.sleep(3)
    if draft:
        x.keys("\r")
        time.sleep(2)
    return {**out, **x.facts(A, "DRAFTTEXT"), "command_finished": True, "told_when_finished": bool(x.model.seen("task-notification"))}


@scenario
def long_command_ctrl_b():
    return _ctrl_b(False)


@scenario
def long_command_ctrl_b_draft():
    return _ctrl_b(True)


@scenario
def long_command_without_ctrl_b():
    x = lab(Model(2, lambda i: "sleep 12; echo s"))
    x.start()
    t = time.time()
    x.peer(A + " hello")
    must(lambda: x.model.seen(A), "message", 30)
    return {"read_after_s": round(time.time() - t, 1)}


# ---- question 3: a read-only side lane --------------------------------------------------------------------------------------

def _same_context(x, side):
    """How much of the side request a prompt cache could reuse: system, tools and leading messages against the main request before it."""
    main = [r for r in x.model.of("main") if r["t"] < side["t"] and Q not in json.dumps(r["body"])][-1]["body"]

    def bare(value):
        if isinstance(value, dict):
            return {k: bare(v) for k, v in value.items() if k != "cache_control"}
        return [bare(v) for v in value] if isinstance(value, list) else value
    same = 0
    for a, b in zip(bare(side["body"]["messages"]), bare(main["messages"])):
        if a != b:
            break
        same += 1
    return {"system_same": bare(side["body"].get("system")) == bare(main.get("system")),
            "tools_same": bare(side["body"].get("tools") or []) == bare(main.get("tools") or []),
            "tools": len(side["body"].get("tools") or []), "leading_messages_same": [same, len(main["messages"])]}


@scenario
def btw():
    x = lab(Model(4))
    x.start(2)
    x.keys("/btw %s how is it going" % Q, True)
    t = time.time()
    must(lambda: "SIDE" in x.screen() and x.model.of("side"), "side answer")
    out = {"answered_after_s": round(time.time() - t, 1), "main_was_busy": x.model.n < 5, **_same_context(x, x.model.of("side")[0])}
    x.finish()
    return {**out, **x.facts(Q), "in_transcript": x.in_transcript(Q)}


@scenario
def btw_menu():
    x = lab(Model(3, lambda i: "touch f2" if i == 2 else "sleep 1; echo s"))
    x.keys("START", True)
    must(lambda: x.hooks("PermissionRequest"), "permission menu")
    time.sleep(1.5)
    x.keys("/btw " + Q, True)
    time.sleep(2.5)
    return {"asked_while_menu_open": bool(x.model.of("side")), "menu_answered": (x.project / "f2").exists()}


@scenario
def btw_draft():
    x = lab(Model(3))
    x.start()
    x.keys("DRAFT ")
    time.sleep(.4)
    x.keys("/btw " + Q, True)
    x.finish()
    return {"asked_aside": bool(x.model.of("side")), **x.facts(Q)}


@scenario
def btw_escape():
    x = lab(Model(2, lambda i: "sleep 10; touch finished"), allow=("Bash",))
    x.start()
    x.keys("/btw " + Q, True)
    must(lambda: x.model.of("side"), "side question")
    time.sleep(1)
    x.keys("\x1b")
    time.sleep(1)
    first = "nterrupted" in x.screen()
    x.keys("\x1b")
    return {"first_esc_stops_main": first, "second_esc_stops_main": bool(until(lambda: "nterrupted" in x.screen(), 5))}


def _slash(command):
    x = lab(Model(4))
    x.start(2)
    x.keys("%s %s how is it going" % (command, Q), True)
    must(lambda: any(Q in json.dumps(r["body"]) for r in x.model.requests), "the command's request", 40)
    first = next(r for r in x.model.requests if Q in json.dumps(r["body"]))
    return {"only_after_main_turn": any(h["t"] < first["t"] for h in x.hooks("Stop")), "has_tools": len(first["body"].get("tools") or [])}


@scenario
def slash_subtask():
    return _slash("/subtask")


def _fork(*flags):
    x = lab(Model(4, fork_acts=True), allow=("Bash",))
    x.start(2)
    before = x.transcripts()
    p = x.cli("--resume", x.session["sessionId"], "--fork-session", "--no-session-persistence", *flags, "--output-format", "json", Q)
    p.stdin.close()
    must(lambda: p.poll() is not None, "fork", 40)
    side = next(r for r in x.model.requests if Q in json.dumps(r["body"]))
    out = {"rc": p.returncode, "unchecked_by_auto_mode": "auto_mode_unchecked" in p.stdout.read(),
           "main_was_busy": x.model.n < 5, "acted": (x.project / "FORK_ACTED").exists(),
           "new_transcript": x.transcripts() != before, **_same_context(x, side)}
    x.finish(2)                                                      # the fork runs the owner's hooks too: its Stop is the other one
    return {**out, "main_requests": len(x.model.of("main"))}


@scenario
def fork_dont_ask():
    return _fork("--permission-mode", "dontAsk")


@scenario
def fork_plan():
    return _fork("--permission-mode", "plan")


@scenario
def fork_no_tools():
    return _fork("--tools", "")


def _ask(p):
    lines = []

    def read():
        for line in p.stdout:
            lines.append(line)
    threading.Thread(target=read, daemon=True).start()
    p.stdin.write(json.dumps({"type": "control_request", "request_id": "q1", "request":
                              {"subtype": "side_question", "question": Q + " how is it going"}}) + "\n")
    p.stdin.flush()
    t = time.time()
    line = must(lambda: next((v for v in lines if "control_response" in v), None), "side_question answer", 20)
    return json.loads(line)["response"]["response"], round(time.time() - t, 2)


STREAM = ("--input-format", "stream-json", "--output-format", "stream-json", "--verbose")


def _side(acts):
    x = lab(Model(4, side_acts=acts), allow=("Bash",))
    x.start(2)
    before = x.transcripts()
    p = x.cli(*STREAM, "--resume", x.session["sessionId"], "--fork-session", "--no-session-persistence")
    answer, seconds = _ask(p)
    busy = x.model.n < 5
    p.stdin.close()
    must(lambda: p.poll() is not None, "side process exit", 20)
    out = {"rc": p.returncode, "answer": answer["response"], "refused_a_tool": answer.get("synthetic"),
           "answered_after_s": seconds, "main_was_busy": busy,
           "new_transcript": x.transcripts() != before, "acted": (x.project / "SIDE_ACTED").exists(),
           **_same_context(x, x.model.of("side")[0])}
    x.finish()
    return {**out, **x.facts(Q), "in_transcript": x.in_transcript(Q)}


@scenario
def side_question():
    return _side(False)


@scenario
def side_question_cannot_act():
    return _side(True)


@scenario
def independent_mode():
    """Agent J's independent mode drives Claude over stdin; the terminal session of the lab stays idle here."""
    x = lab(Model(4))
    p = x.cli(*STREAM)
    p.stdin.write(json.dumps({"type": "user", "message": {"role": "user", "content": "START"}}) + "\n")
    p.stdin.flush()
    must(lambda: x.model.n >= 2, "step 2")
    time.sleep(.6)
    answer, seconds = _ask(p)
    p.stdin.write(json.dumps({"type": "user", "message": {"role": "user", "content": A + " mid"}}) + "\n")
    p.stdin.flush()
    x.finish()
    p.stdin.close()
    return {"answer": answer["response"], "answered_after_s": seconds, **x.facts(A)}


# ---- the product path: the real host adapter -------------------------------------------------------------------------------

def _host(model, drive, allow=("Bash",), limit=75, by_owner=True, on=True):
    """The production SharedClaudeAgent on a real Host and State, attached to the lab's Claude. The relay address goes nowhere.
    `on`: the owner's setting agent.insert_while_busy, which is off by default."""
    from agentj import main_thread, shared
    from agentj.serve import Host
    from agentj.state import State
    x = lab(model, allow=allow, hooks=False)

    async def run():
        state = State(x.root / "state")
        state.init(relay="ws://127.0.0.1:1", web="http://127.0.0.1:1")
        host = Host(state, read_stdin=False)
        _switch(host, on)
        logs, log = [], state.log
        state.log = lambda event, **kw: (logs.append((event, kw)), log(event, **kw))[1]
        agent = shared.SharedClaudeAgent(host, {"dir": str(x.project), "kind": "claude", "session_mode": "shared",
                                                "high_risk_warnings": False})
        host.agent = agent
        await agent.attach(allow_start=False)
        agent.start()
        await asyncio.sleep(4)                                       # a running Claude Code picks up newly installed hooks a second or two later

        class Desk:
            pass
        d = Desk()
        d.lab, d.host, d.agent, d.logs, d.guard = x, host, agent, logs, main_thread.of(agent)

        d.story = []
        inserting, steered = host.msg_inserting, host.msg_steered
        host.msg_inserting = lambda send, kind: (kind and d.story.append((send.turn, kind)), inserting(send, kind))[1]
        host.msg_steered = lambda send, **kw: (d.story.append((send.turn, "uncertain" if kw.get("uncertain") else "added")), steered(send, **kw))[1]

        async def wait(ready, what, seconds=45):
            end = time.time() + seconds
            while time.time() < end:
                if ready():
                    return
                await asyncio.sleep(.05)
            raise RuntimeError("timed out: " + what)
        d.say, d.wait = (lambda text: _say(d, text)), wait
        d.idle = lambda: wait(lambda: agent.cur_send is None and agent.status == "idle" and agent.q.empty(), "host idle")
        d.reminders = lambda: json.dumps(model.of("main")[-1]["body"]["messages"], ensure_ascii=False).count(REMINDER)
        d.reminded_at = lambda: next((r["n"] - 1 for r in model.of("main") if REMINDER in json.dumps(r["body"], ensure_ascii=False)), None)
        if by_owner:
            d.first = d.say("START")
            await wait(lambda: model.n >= 1, "first step")
        return await drive(d)
    return asyncio.run(asyncio.wait_for(run(), limit))


def _switch(host, on):
    from agentj import claude_steer, preference_data
    assert claude_steer.ENABLED is False
    preference_data.put(host.preferences, claude_steer.KEY, on)


def _say(d, text):
    from agentj import compose, provenance
    turn = d.host.hist_add({"k": "phone", "dev": "d", "name": "p", "text": text}, "", "open")["id"]
    send = compose.Send("d", uuid.uuid4().hex, turn, text=text, source=provenance.phone())
    d.host.sends.add(send)
    d.agent.submit(send)
    return send


def _held(x):
    """Every envelope Claude Code registered, as it recorded it."""
    return [json.loads(r)["content"] for p in x.transcripts() for r in open(p) if '"enqueue"' in r]


def _page(d, send):
    page = d.host.hist.get(send.turn)
    card = page.get("card") or {}
    return {"end": page["end"], "text": page["reply"]["text"], "steered": card.get("steered"), "uncertain": card.get("uncertain") is True,
            "source": page["src"]["k"]}


def _story(d, send):
    """Every wording the phone was given for one message, in order (msg_inserting, then msg_steered)."""
    return [k for turn, k in d.story if turn == send.turn]


def _trust(d):
    """What the running turn is judged by. An inserted message may not move any of it."""
    from agentj import provenance
    return {"turn": provenance.turn_source(d.agent)["kind"], "native": d.agent.native_source["kind"], "low": d.agent.peer_low,
            "untrusted": d.agent.untrusted_state, "owner_turn": provenance.owner_turn_contract(d.agent)}


def _facts(d, *marks):
    foreign = [kw for e, kw in d.logs if e == "shared_prompt_foreign"]
    out = {**d.lab.facts(*marks), "taken_for_foreign_input": bool(foreign), "first_page": d.host.hist.get(d.first.turn)["end"]}
    out["hints"] = max([json.dumps(r["body"]["messages"], ensure_ascii=False).count(HINT) for r in d.lab.model.of("main")] or [0])
    return out


@scenario
def host_insert():
    """The product path: a phone turn is running, a second phone message arrives and goes into it."""
    async def drive(d):
        await d.wait(lambda: d.lab.model.n >= 2, "step 2")
        await asyncio.sleep(.5)
        before = _trust(d)
        second = d.say(A + " progress?")
        await d.wait(lambda: _page(d, second)["steered"], "added to the turn")
        after = _trust(d)
        await d.idle()
        first = d.host.hist.get(d.first.turn)
        return {**_facts(d, A), "story": _story(d, second), "page": _page(d, second), "into_the_running_page": _page(d, second)["steered"]
                == d.first.turn, "trust_unchanged": before == after, "trust": after, "answer_on_the_running_page": "ALL DONE" in first["reply"]["text"]}
    return _host(Model(4), drive)


@scenario
def host_insert_two():
    async def drive(d):
        await d.wait(lambda: d.lab.model.n >= 2, "step 2")
        await asyncio.sleep(.5)
        two = [d.say(A + " same moment"), d.say(B + " same moment")]
        await d.idle()
        body = json.dumps(d.lab.model.seen(B)[0]["body"]["messages"])
        return {**_facts(d, A, B), "in_order": body.index(A) < body.index(B), "stories": [_story(d, x) for x in two]}
    return _host(Model(4), drive)


@scenario
def host_queue_when_switched_off():
    """The setting is off: the queue exactly as before."""
    async def drive(d):
        await d.wait(lambda: d.lab.model.n >= 2, "step 2")
        second = d.say(A + " progress?")
        while d.agent.cur_send is d.first:
            state = second.state
            await asyncio.sleep(.05)
        out = {"state_while_first_ran": state, "requests_when_first_ended": d.lab.model.n}
        await d.idle()
        return {**out, **_facts(d, A), "story": _story(d, second)}
    return _host(Model(4), drive, on=False)


@scenario
def host_switched_in_the_middle():
    """The owner's setting, changed twice while one task runs: on = the next message goes in, off = the one after it waits."""
    async def drive(d):
        await d.wait(lambda: d.lab.model.n >= 2, "step 2")
        await asyncio.sleep(.5)
        _switch(d.host, True)
        second = d.say(A + " progress?")
        await d.wait(lambda: second.state == "delivered", "handed over")
        _switch(d.host, False)
        third = d.say(B + " and this")
        waited = third.state
        await d.wait(lambda: _page(d, second)["steered"], "added to the turn")
        while d.agent.cur_send is d.first:
            waited = third.state
            await asyncio.sleep(.05)
        await d.idle()
        held = _held(d.lab)
        return {**_facts(d, A, B), "into_the_running_page": _page(d, second)["steered"] == d.first.turn, "third_while_first_ran": waited,
                "third_story": _story(d, third), "third_page": _page(d, third)["end"], "copies": [sum(m in x for x in held) for m in (A, B)]}
    return _host(Model(6), drive, on=False)


@scenario
def host_desktop_turn():
    """A turn typed at the computer is running: every phone message goes in at once, not only the first."""
    async def drive(d):
        d.lab.keys("START", True)
        await d.wait(lambda: d.lab.model.n >= 2, "step 2")
        await asyncio.sleep(.6)
        d.first = d.say(A + " progress?")
        await asyncio.sleep(.4)
        second = d.say(B + " second")
        await d.wait(lambda: d.lab.model.seen(B), "second message")
        await d.idle()
        return {**_facts(d, A, B), "story": _story(d, second)}
    return _host(Model(6), drive, by_owner=False)


def _final(*marks):
    async def drive(d):
        await d.wait(lambda: d.lab.model.n >= 2, "the last words")
        await asyncio.sleep(.8)
        sends = [d.say(m + " late") for m in marks]
        await d.idle()
        return {**_facts(d, *marks), "stories": [_story(d, x) for x in sends], "pages": [_page(d, x) for x in sends],
                "owner_attested": sum(e == "shared_input_consumed" for e, _ in d.logs)}
    return _host(Model(1, lambda i: "sleep 1; echo s", final="word " * 14, word_delay=.25), drive)


@scenario
def host_final_text():
    return _final(A)


@scenario
def host_final_text_two():
    return _final(A, B)


@scenario
def host_stop():
    """Handed over, then the owner stops the task: the task stops, both messages are kept, once."""
    async def drive(d):
        d.agent.native, d.agent.master = d.lab.process, d.lab.master  # as when Agent J itself started this Claude Code: Stop = Esc there
        await asyncio.sleep(.8)
        sends = [d.say(A + " one"), d.say(B + " two")]
        await d.wait(lambda: all(x.state == "delivered" for x in sends), "handed over")
        await asyncio.sleep(.5)
        t = time.time()
        await d.host.stop_turn("test")
        await d.wait(lambda: d.lab.model.seen(B), "read after stop", 12)
        seconds = round(time.time() - t, 1)
        await d.idle()
        return {**_facts(d, A, B), "seconds": seconds, "stories": [_story(d, x) for x in sends], "pages": [_page(d, x) for x in sends],
                "first_command_finished": (d.lab.project / "finished").exists()}
    return _host(Model(3, lambda i: "sleep 12; touch finished" if i == 1 else "echo s"), drive)


def _acting(i):
    """Every step leaves a file: what ran is counted, not guessed."""
    return "sleep 8; touch acted-1" if i == 1 else "touch acted-%d; sleep 1" % i


def _acted(d):
    return sorted(p.name for p in d.lab.project.glob("acted-*"))


def _count_esc(d):
    """Agent J started this Claude Code itself: Stop = Esc in its terminal. Counts every one."""
    d.agent.native, d.agent.master = d.lab.process, d.lab.master
    d.esc, real = [], os.write

    def write(fd, data):
        if fd == d.lab.master and data == b"\x1b":
            d.esc.append(round(time.time(), 1))
        return real(fd, data)
    os.write = write


def _stop_everything(own_terminal, lifted_after):
    """「全部停止」 with a message handed over and not read; later the owner lifts the stop."""
    async def drive(d):
        d.esc = []
        if not own_terminal:
            _count_esc(d)
        await asyncio.sleep(.8)
        second = d.say(A + " do this too")
        await d.wait(lambda: second.state == "delivered", "handed over")
        await asyncio.sleep(.4)
        await d.host.do_estop("terminal", "t")
        await asyncio.sleep(lifted_after)
        during = {"state": second.state, **{k: _page(d, second)[k] for k in ("end", "text")}, "read": bool(d.lab.model.seen(A)), "acted": _acted(d)}
        await d.host.do_resume("terminal", "t")
        await asyncio.sleep(7)
        acted = _acted(d)
        third = d.say(B + " after the stop")                         # an ordinary message works again
        await d.wait(lambda: _page(d, third)["end"] == "done", "answered after the stop")
        return {"during": during, "esc": len(d.esc), "acted_after": acted, "read_after": bool(d.lab.model.seen(A)), "page": _page(d, second),
                "refused": sum(e == "claude_steer" and kw.get("result") == "refused" for e, kw in d.logs), "after_the_stop": _page(d, third)}
    return _host(Model(4, _acting), drive, allow=("Bash(sleep *)", "Bash(echo *)", "Bash(touch *)"))


@scenario
def host_stop_everything():
    return _stop_everything(False, 6)


@scenario
def host_stop_everything_lifted_at_once():
    return _stop_everything(False, .05)


@scenario
def host_stop_everything_in_the_owners_terminal():
    """No safe way to press Esc there: the task goes on, as before. The message must not."""
    return _stop_everything(True, 2)


async def _served_again(d):
    """The host service restarts: a new Host and adapter on the same state folder; Claude Code goes on in the owner's terminal."""
    from agentj import shared
    from agentj.serve import Host
    from agentj.state import State
    await d.agent.stop()
    host = Host(State(d.lab.root / "state"), read_stdin=False)
    agent = host.agent = shared.SharedClaudeAgent(host, dict(d.agent.cfg))
    await agent.attach(allow_start=False)
    agent.start()
    d.host, d.agent = host, agent


def _no_answer(how, lifted):
    """The owner's own terminal, everything stopped, and nobody (in time) to answer when Claude Code asks about the message."""
    async def drive(d):
        await asyncio.sleep(.8)
        second = d.say(A + " do this too")
        await d.wait(lambda: second.state == "delivered", "handed over")
        await asyncio.sleep(.4)
        await d.host.do_estop("terminal", "t")
        if how == "restart":
            await _served_again(d)
        elif how == "down":
            await d.agent.channel.stop()
        elif how == "slow":
            hook = d.agent.hook_event

            async def late(event):
                if event.get("hook_event_name") == "UserPromptSubmit":
                    await asyncio.sleep(12)
                return await hook(event)
            d.agent.hook_event = late
        elif how == "removed":
            p = d.lab.project / ".claude" / "settings.local.json"
            doc = json.loads(p.read_text())
            doc["hooks"].pop("UserPromptSubmit")
            p.write_text(json.dumps(doc))
        if lifted:
            await d.host.do_resume("terminal", "t")
        await asyncio.sleep(26 if how == "slow" else 15)
        return {"was_stopped": not lifted and d.host.stopped(), "read": bool(d.lab.model.seen(A)), "page": _page(d, second)}
    return _host(Model(5, _acting), drive)


@scenario
def host_restart_while_stopped():
    return _no_answer("restart", False)


@scenario
def host_restart_and_lifted():
    return _no_answer("restart", True)


@scenario
def host_hook_down():
    return _no_answer("down", False)


@scenario
def host_hook_down_and_lifted():
    return _no_answer("down", True)


@scenario
def host_hook_too_slow():
    return _no_answer("slow", False)


@scenario
def host_hook_removed():
    """Another program took the hook out of Claude Code's settings: nothing is asked, so it is read. The page has to say so."""
    return _no_answer("removed", False)


def _desktop_stop(own_terminal, on):
    """The running turn was typed at the computer; the first phone message waits in it. Stop everything, lift it, the same words again."""
    async def drive(d):
        if own_terminal:
            d.agent.native, d.agent.master = d.lab.process, d.lab.master
        d.lab.keys("START", True)
        await d.wait(lambda: d.lab.model.n >= 1, "step 1")
        await asyncio.sleep(1)
        first = d.say(A + " do this too")
        await d.wait(lambda: first.state == "delivered", "handed over")
        await asyncio.sleep(.6)
        await d.host.do_estop("terminal", "t")
        await asyncio.sleep(1)
        during = {"read": bool(d.lab.model.seen(A)), "page": _page(d, first)}
        await d.host.do_resume("terminal", "t")
        again = d.say(A + " do this too")
        await d.wait(lambda: d.lab.model.seen(A), "said again, and read", 25)
        await d.wait(lambda: _page(d, again)["end"] == "done", "answered")
        return {"during": during, "page": _page(d, first), "copies": d.lab.facts(A)[A]["copies_max"], "again": _page(d, again)["text"][-8:]}
    return _host(Model(3, lambda i: "sleep 9" if i == 1 else "touch acted-%d; sleep 1" % i), drive, by_owner=False, on=on)


def _agentj(d, *argv):
    """The whole `agentj` command, as the owner types it in their own terminal."""
    master, slave = os.openpty()
    try:
        r = subprocess.run([sys.executable, "-m", "agentj.cli", *argv], stdin=slave, capture_output=True, text=True, timeout=60, cwd=HERE.parent.parent,
                           env={**os.environ, "AGENTJ_STATE_DIR": str(d.lab.root / "state")})
    finally:
        os.close(master)
        os.close(slave)
    return [r.returncode, r.stderr]


def _stopped_while_away(on, resume):
    """The message is with Claude Code; the host service goes away; the owner runs `agentj stop`, and resumes before it is read."""
    async def drive(d):
        if not on:                                                  # switched off only the first message into a typed turn is handed over early
            d.lab.keys("START", True)
            await d.wait(lambda: d.lab.model.n >= 1, "step 1")
        await asyncio.sleep(.8)
        send = d.say(A + " do this too")
        await d.wait(lambda: send.state == "delivered" and _held(d.lab), "handed over")
        await asyncio.sleep(.4)
        await d.agent.stop()
        ran = [await asyncio.to_thread(_agentj, d, "stop")]
        if resume == "command":
            ran.append(await asyncio.to_thread(_agentj, d, "resume"))
        else:
            await _served_again(d)
            await asyncio.sleep(.6)
            await d.host.do_resume("terminal", "t")
        early = not d.lab.model.seen(A) and d.lab.model.n == 1        # else this run proves nothing
        await d.wait(lambda: d.lab.model.n >= 4, "Claude Code went on")
        await asyncio.sleep(3)
        return {"commands": ran, "in_time": early, "read": bool(d.lab.model.seen(A)), "page": _page(d, send)}
    return _host(Model(5, lambda i: "sleep 14" if i == 1 else "touch acted-%d; sleep 1" % i), drive, by_owner=on, on=on, limit=100)


@scenario
def host_away_stop_then_phone():
    return _stopped_while_away(True, "phone")


@scenario
def host_away_stop_then_command():
    return _stopped_while_away(True, "command")


@scenario
def host_away_stop_then_phone_switched_off():
    return _stopped_while_away(False, "phone")


@scenario
def host_away_stop_then_command_switched_off():
    return _stopped_while_away(False, "command")


@scenario
def host_restart_switched_off():
    """No stop at all: read after a restart of the host. The page stays as the restart left it, as before this ticket."""
    async def drive(d):
        d.lab.keys("START", True)
        await d.wait(lambda: d.lab.model.n >= 1, "step 1")
        await asyncio.sleep(.8)
        send = d.say(A + " do this too")
        await d.wait(lambda: send.state == "delivered" and _held(d.lab), "handed over")
        await asyncio.sleep(.4)
        await _served_again(d)
        before = _page(d, send)
        await d.wait(lambda: d.lab.model.seen(A), "read")
        await asyncio.sleep(4)
        return {"before": before, "after": _page(d, send), "copies": d.lab.facts(A)[A]["copies_max"]}
    return _host(Model(3, lambda i: "sleep 9" if i == 1 else "sleep 1"), drive, by_owner=False, on=False)


@scenario
def host_same_words_right_after_a_restart():
    """Switched off. Stopped, the host restarts, lifted, and the same words at once: before the first look at the list on disk."""
    async def drive(d):
        d.lab.keys("START", True)
        await d.wait(lambda: d.lab.model.n >= 1, "step 1")
        await asyncio.sleep(1)
        first = d.say(A + " do this too")
        await d.wait(lambda: first.state == "delivered" and _held(d.lab), "handed over")
        await d.host.do_estop("terminal", "t")
        await _served_again(d)
        await d.host.do_resume("terminal", "t")
        again = _say(d, A + " do this too")
        await d.wait(lambda: _page(d, again)["end"] == "done", "answered")
        return {"copies": d.lab.facts(A)[A]["copies_max"], "registered": len(_held(d.lab)), "first": _page(d, first)["text"], "again": _page(d, again)["text"][-8:]}
    return _host(Model(3, lambda i: "sleep 9" if i == 1 else "sleep 1"), drive, by_owner=False, on=False)


@scenario
def host_desktop_stop():
    return _desktop_stop(True, True)


@scenario
def host_desktop_stop_owners_terminal():
    return _desktop_stop(False, True)


@scenario
def host_desktop_stop_switched_off():
    return _desktop_stop(True, False)


@scenario
def same_words_twice():
    """Claude Code drops a message whose whole text is the sender's last one; one different word in the envelope is enough."""
    from agentj import provenance
    x = lab(Model(3, lambda i: "sleep 3; echo s"))
    x.start()
    addr = x.session["messagingSocketPath"]
    for mark, tags in ((A, ("", "")), (B, ("aa", "bb"))):
        for tag in tags:
            x.frame(provenance.envelope(addr, mark, provenance.phone(), tag), "next")
            time.sleep(.4)
    x.finish()
    held = _held(x)
    return {"same": sum(A in h for h in held), "different_word": sum(B in h for h in held)}


@scenario
def host_stop_twice():
    """Stop, and Stop again as soon as the kept message has started, less than two seconds later."""
    async def drive(d):
        _count_esc(d)
        await asyncio.sleep(.8)
        second = d.say(A + " do this too")
        await d.wait(lambda: second.state == "delivered", "handed over")
        await asyncio.sleep(.4)
        t = time.time()
        await d.host.stop_turn("test")
        await d.wait(lambda: d.lab.model.seen(A), "kept message started", 5)
        await asyncio.sleep(max(0.0, 1.2 - (time.time() - t)))
        started = _acted(d)
        said = (await d.host.stop_turn("test")).text
        within = time.time() - t < 2
        await asyncio.sleep(5)
        return {"esc": len(d.esc), "within_two_seconds": within, "said_stopped": "停下" in said, "steps_after_the_second_stop": len(_acted(d)) - len(started),
                "page": _page(d, second)["end"]}
    return _host(Model(5, _acting), drive, allow=("Bash(sleep *)", "Bash(echo *)", "Bash(touch *)"))


@scenario
def host_declined():
    """Declined with Esc at the computer: Claude Code sends no Stop and opens the next turn with the message it holds."""
    async def drive(d):
        judge = d.agent._hook_event

        async def left_to_the_computer(event):
            if event.get("hook_event_name") == "PermissionRequest":
                d.agent.state.handle(event)
                return {}
            return await judge(event)
        d.agent._hook_event = left_to_the_computer
        await d.wait(lambda: d.agent.state.status == "waiting", "permission question")
        await asyncio.sleep(1)
        second = d.say(A + " hello")
        await d.wait(lambda: second.state == "delivered", "handed over")
        await asyncio.sleep(.5)
        t = time.time()
        d.lab.keys("\x1b")
        await d.wait(lambda: d.lab.model.seen(A), "read")
        seconds = round(time.time() - t, 1)
        await d.idle()
        first = d.host.hist.get(d.first.turn)
        return {**_facts(d, A), "seconds": seconds, "story": _story(d, second), "page": _page(d, second), "first_text": first["reply"]["text"],
                "ran": (d.lab.project / "f2").exists()}
    return _host(Model(4, lambda i: "touch f2" if i == 3 else "echo s%d" % i), drive, allow=("Bash(sleep *)", "Bash(echo *)"))


@scenario
def host_same_words_later():
    """A short message was never confirmed; later the owner says exactly the same as an ordinary message."""
    from agentj import claude_steer, shared
    real, wait = shared.claude_send, claude_steer.TAKEN_WAIT

    async def drive(d):
        def lost(session, text, source=None):
            session["_agentj_transcript_attestation"].wrote = True
        await asyncio.sleep(.6)
        shared.claude_send, claude_steer.TAKEN_WAIT = lost, .5
        first = d.say("go on " + A)
        await d.wait(lambda: first.state == "uncertain", "unconfirmed")
        shared.claude_send, claude_steer.TAKEN_WAIT = real, wait
        await d.idle()
        took, hook = [], d.agent.hook_event

        async def timed(event):
            t = time.time()
            out = await hook(event)
            if event.get("hook_event_name") == "UserPromptSubmit":
                took.append(time.time() - t)
            return out
        d.agent.hook_event = timed
        again = d.say("go on " + A)
        await d.idle()
        return {**_facts(d, A), "prompt_hook_under_a_second": max(took) < 1, "prompt_hooks_seen": len(took), "page": _page(d, again)}
    return _host(Model(2), drive)


@scenario
def host_copy():
    """Another writer puts in exactly the words of the message that waits."""
    async def drive(d):
        await asyncio.sleep(.8)
        second = d.say(A + " once more")
        await d.wait(lambda: second.state == "delivered", "handed over")
        await asyncio.to_thread(d.lab.frame, _held(d.lab)[-1], "next")
        await d.idle()
        return {**_facts(d, A), "page": _page(d, second)}
    return _host(Model(3), drive)


@scenario
def host_forged():
    """Another writer, its own words in our envelope: outside input, the turn is lowered, never called the owner's."""
    async def drive(d):
        await asyncio.sleep(.8)
        second = d.say(A + " once more")
        await d.wait(lambda: second.state == "delivered", "handed over")
        await asyncio.to_thread(d.lab.frame, _held(d.lab)[-1].replace(A, B), "next")
        await d.wait(lambda: d.lab.model.seen(B), "forged words read")
        low = d.agent.peer_low
        await d.idle()
        return {**_facts(d, A), "lowered": low, "ours_added": _page(d, second)["steered"] == d.first.turn}
    return _host(Model(4), drive)


@scenario
def host_menu():
    """Claude Code asks for a permission on the computer: the message waits, answers nothing, and is read after the owner's own answer.
    The message starts with "1", the key that would choose "Yes" if it were typed into the terminal."""
    async def drive(d):
        judge = d.agent._hook_event

        async def left_to_the_computer(event):                      # Agent J leaves this question to Claude Code's own menu
            if event.get("hook_event_name") == "PermissionRequest":
                d.agent.state.handle(event)
                return {}
            return await judge(event)
        d.agent._hook_event = left_to_the_computer
        await d.wait(lambda: d.agent.state.status == "waiting", "permission question")
        await asyncio.sleep(1)
        second = d.say("1 " + A + " hello")
        await asyncio.sleep(3)
        open_ = {"answered_by_the_message": (d.lab.project / "f2").exists(), "read_while_open": bool(d.lab.model.seen(A)),
                 "said_while_open": _story(d, second)[-1:] or [getattr(second, "steer_why", None)]}
        d.lab.keys("\r")                                             # the owner's own confirmation, in this throw-away terminal
        await d.wait(lambda: (d.lab.project / "f2").exists(), "confirmed command")
        await d.idle()
        return {**open_, **_facts(d, A), "story": _story(d, second)}
    return _host(Model(4, lambda i: "touch f2" if i == 3 else "sleep 1; echo s%d" % i), drive, allow=("Bash(sleep *)", "Bash(echo *)"))


@scenario
def host_compact():
    """The conversation is compacted in the middle of the task."""
    async def drive(d):
        await d.wait(lambda: d.lab.model.of("compact"), "automatic compaction")
        await asyncio.sleep(1)
        second = d.say(A + " hello")
        await d.idle()
        return {**_facts(d, A), "story": _story(d, second), "after_summary": bool(d.lab.model.seen("SUMMARY-TEXT"))}
    return _host(Model(5, lambda i: "sleep 1; echo s%d" % i, usage=lambda i: {**USAGE, "input_tokens": 990000 if i == 2 else 1000}), drive)


@scenario
def host_unconfirmed():
    """Claude Code dies after the message was handed over: said so, not sent again."""
    async def drive(d):
        await asyncio.sleep(.8)
        second = d.say(A + " hello")
        await d.wait(lambda: second.state == "delivered", "handed over")
        os.killpg(d.lab.process.pid, signal.SIGKILL)
        d.lab.process.wait()
        await d.wait(lambda: _page(d, second)["uncertain"], "said to be unconfirmed", 30)
        await asyncio.sleep(1)
        return {"state": second.state, "page": _page(d, second), "read": bool(d.lab.model.seen(A)), "still_queued": d.agent.q.qsize()}
    return _host(Model(2, lambda i: "sleep 12; echo s"), drive)


def _reminders(model, during=None, options=None, **kw):
    async def drive(d):
        if options:
            d.guard.options = lambda: options
        extra = await during(d) if during else {}
        await d.idle()
        await asyncio.sleep(.5)
        return {"tool_calls": d.lab.model.steps, "reminders": d.reminders(), "first_after_call": d.reminded_at(), **(extra or {})}
    return _host(model, drive, **kw)


def touch(i):
    return "touch f%d" % i


@scenario
def reminder_works():
    return _reminders(Model(17, touch))


@scenario
def reminder_reads_do_not_count():
    return _reminders(Model(12, lambda i: "ls -la"))


@scenario
def reminder_survives_a_message():
    """A message in the middle no longer starts the count again (in the plan: reminder_reset_by_a_message, 0 reminders)."""
    async def during(d):
        await d.wait(lambda: d.lab.model.n >= 6, "step 6")
        d.say(A + " progress?")
    return _reminders(Model(12, touch, think=.4), during)


@scenario
def reminder_with_something_running_behind():
    """Background work is no longer a blanket exemption (in the plan: reminder_off_while_anything_runs_behind, 0 reminders)."""
    def tool(i):
        return ({"command": "sleep 40; touch bg", "description": "nightly", "run_in_background": True} if i == 1
                else {"command": touch(i), "description": "s"})

    async def during(d):
        await d.wait(lambda: d.lab.model.n >= 6, "step 6")
        return {"background_live": bool(d.agent.bg_live)}
    return _reminders(Model(12, tool_input=tool), during)


@scenario
def reminder_right_after_one_long_command():
    """Seconds limit turned down to 5 for the test: the clock is looked at only when the next work call starts."""
    async def during(d):
        await asyncio.sleep(8)
        return {"elapsed_when_checked": d.guard.snapshot()["elapsed_s"], "over_limit": d.guard.snapshot()["busy"],
                "warned_while_it_ran": d.guard.warned, "command_was_running": d.lab.model.n == 1}
    return _reminders(Model(2, lambda i: "sleep 11; touch f" if i == 1 else touch(i)), during, options=(True, 8, 5))


@scenario
def foreground_wait_hint_not_wired():
    from agentj import waithint
    command = "while true; do sleep 1; touch z; break; done"

    async def drive(d):
        await d.idle()
        return {"hint_reached_model": LONG_WAIT_HINT in json.dumps(d.lab.model.of("main")[-1]["body"]["messages"], ensure_ascii=False)}
    return {"module_present": bool(waithint), **_host(Model(2, lambda i: command), drive)}


# ---- the checks -------------------------------------------------------------------------------------------------------------

RESULTS, POOL = {}, None
STOPPED = "已停止，这条没有执行。"


def version():
    if not CLAUDE:
        return ""
    try:
        return subprocess.run([CLAUDE, "--version"], capture_output=True, text=True, timeout=60).stdout.split(" ")[0].strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def run_one(name):
    for attempt in (1, 2):                                          # a crowded machine can miss a window once; both runs are reported
        p = subprocess.run([sys.executable, str(HERE), "--scenario", name], capture_output=True, text=True, timeout=180, cwd=HERE.parent)
        line = next((v for v in reversed(p.stdout.splitlines()) if v.startswith("{")), "")
        if p.returncode == 0 and line:
            return {**json.loads(line), **({"_second_try": True} if attempt == 2 else {})}
    return {"_error": (p.stdout + p.stderr)[-3000:]}


def setUpModule():
    global POOL
    found = version()
    if found != VERSION and not (found and os.environ.get("AJ_LIVE_ANY_VERSION") == "1"):
        raise RuntimeError(f"needs Claude Code {VERSION}, found {found or 'none'}: see the top of {HERE.name}")
    print(f"\nClaude Code {found}, uid {os.getuid()}")
    POOL = concurrent.futures.ThreadPoolExecutor(int(os.environ.get("AJ_LIVE_JOBS", "6")))
    for name in SCENARIOS:
        RESULTS[name] = POOL.submit(run_one, name)


def tearDownModule():
    if POOL:
        POOL.shutdown(cancel_futures=True)


class Case(unittest.TestCase):
    def facts(self, name, **expected):
        value = RESULTS[name].result()
        print(f"  {name}: {json.dumps(value, ensure_ascii=False)}")
        self.assertNotIn("_error", value, value.get("_error"))
        self.assertEqual({k: value.get(k) for k in expected}, expected)
        return value

    def once(self, value, mark, same_turn=True):
        self.assertEqual((value[mark]["copies_max"], value[mark]["same_turn"], value[mark]["kept_to_the_end"]), (1, same_turn, True), mark)


class Delivery(Case):
    def test_terminal(self):
        v = self.facts("terminal", stops=1, main_requests=5, tool_errors=0)
        self.once(v, A)
        self.assertEqual(v[A]["first_request"], 3)

    def test_session_message(self):
        v = self.facts("peer", stops=1, main_requests=5, tool_errors=0, in_order=True, prompt_hooks=3, absorbed_mid_turn=True)
        self.once(v, A)
        self.once(v, B)
        self.assertEqual((v[A]["first_request"], v[B]["first_request"]), (3, 3))

    def test_session_message_with_a_hint_from_the_prompt_hook(self):
        v = self.facts("peer_with_hint", stops=1)
        self.once(v, A)
        self.once(v, "HINT")

    def test_hook_context(self):
        v = self.facts("hook", stops=1, tool_errors=0, prompt_hooks=1)
        self.once(v, A)
        self.once(v, B)

    def test_hook_context_needs_a_tool_call(self):
        self.facts("hook_without_a_tool", still_undelivered=True)

    def test_during_the_last_text_it_becomes_the_next_turn(self):
        self.once(self.facts("peer_during_final_text", stops=2), A, same_turn=False)

    def test_priority_now_is_no_faster_and_later_waits(self):
        v = self.facts("peer_priority_now", tool_errors=0)
        self.once(v, A)
        self.assertEqual(v[A]["first_request"], 2)
        self.once(self.facts("peer_priority_later", stops=2), A, same_turn=False)

    def test_the_same_words_twice(self):
        self.facts("same_words_twice", same=1, different_word=2)

    def test_draft(self):
        v = self.facts("draft_peer", glued_to_the_draft=False)
        self.once(v, A)
        self.once(v, "DRAFTTEXT", same_turn=False)
        self.facts("draft_terminal", glued_to_the_draft=True)

    def test_menu_is_not_answered(self):
        for name in ("menu_peer", "menu_hook", "menu_terminal", "menu_ctrl_b"):
            with self.subTest(name):
                v = self.facts(name, answered_by_the_message=False, delivered_while_open=False, ran_after_confirmation=True)
                self.once(v, A)

    def test_menu_is_answered_by_typed_text_that_starts_with_a_digit(self):
        v = self.facts("menu_terminal_digit", answered_by_the_message=True)
        self.assertIsNone(v[A]["first_request"])                     # and the message is lost

    def test_compaction(self):
        for name in ("compact_peer", "compact_terminal"):
            with self.subTest(name):
                self.once(self.facts(name, after_summary=True), A, same_turn=False)
        self.once(self.facts("compact_automatic", stops=1, after_summary=True), A)

    def test_stop_still_works_and_keeps_the_message(self):
        v = self.facts("stop_with_a_message_waiting", first_command_finished=False)
        self.assertLess(v["seconds"], 5)

    def test_long_command(self):
        self.assertGreater(self.facts("long_command_without_ctrl_b")["read_after_s"], 8)
        for name in ("long_command_ctrl_b", "long_command_ctrl_b_draft"):
            v = self.facts(name, command_still_running=True, command_finished=True, told_when_finished=True)
            self.assertLess(v["read_after_s"], 6)
            self.assertEqual(v[A]["copies_max"], 1)
        self.assertEqual(v["DRAFTTEXT"]["copies_max"], 1)


class SideLane(Case):
    def test_btw(self):
        v = self.facts("btw", stops=1, main_requests=5, main_was_busy=True, in_transcript=False, system_same=True, tools_same=True)
        self.assertIsNone(v[Q]["first_request"])

    def test_btw_through_the_terminal_is_fragile(self):
        self.facts("btw_menu", menu_answered=False)
        self.facts("btw_draft", asked_aside=False)
        self.facts("btw_escape", first_esc_stops_main=False, second_esc_stops_main=True)

    def test_subtask_waits_for_the_turn(self):
        v = self.facts("slash_subtask", only_after_main_turn=True)
        self.assertGreater(v["has_tools"], 0)

    def test_fork_is_read_only_only_without_tools(self):
        self.facts("fork_dont_ask", acted=True, new_transcript=False, main_requests=5)
        # plan mode leaves the decision to Claude Code's own model-based check, which the fake model cannot be: refused here, not proof
        self.facts("fork_plan", acted=False, unchecked_by_auto_mode=True, main_requests=5)
        v = self.facts("fork_no_tools", rc=0, acted=False, main_requests=5, tools=0, tools_same=False, new_transcript=False)
        self.assertEqual(*v["leading_messages_same"])

    def test_side_question(self):
        v = self.facts("side_question", rc=0, answer="SIDE ANSWER", main_was_busy=True, stops=1, main_requests=5, new_transcript=False,
                       in_transcript=False, tools_same=True)
        self.assertEqual(*v["leading_messages_same"])

    def test_side_question_cannot_act(self):
        self.facts("side_question_cannot_act", rc=0, acted=False, refused_a_tool=True, stops=1, main_requests=5)

    def test_independent_mode(self):
        self.once(self.facts("independent_mode", answer="SIDE ANSWER", stops=1, main_requests=5), A)


class Host(Case):
    """The product path: serve.Host + SharedClaudeAgent.submit, exactly what a phone message goes through (claude_steer)."""

    def once(self, value, *marks):                                  # these scenarios install no hook log, so "which turn" = the story
        for mark in marks:
            self.assertEqual((value[mark]["copies_max"], value[mark]["kept_to_the_end"]), (1, True), mark)

    def test_a_phone_message_goes_into_the_running_turn(self):
        v = self.facts("host_insert", story=["wait", "added"], into_the_running_page=True, trust_unchanged=True, taken_for_foreign_input=False,
                       main_requests=5, hints=1, first_page="done", answer_on_the_running_page=True)
        self.once(v, A)
        self.assertEqual(v[A]["first_request"], 3)
        self.assertEqual(v["page"], {"end": "done", "text": "", "steered": v["page"]["steered"], "uncertain": False, "source": "phone"})

    def test_two_at_once(self):
        v = self.facts("host_insert_two", stories=[["wait", "added"]] * 2, in_order=True, taken_for_foreign_input=False, main_requests=5)
        self.once(v, A, B)
        self.assertEqual((v[A]["first_request"], v[B]["first_request"]), (3, 3))

    def test_switched_off_it_queues_as_before(self):
        v = self.facts("host_queue_when_switched_off", state_while_first_ran="pending", requests_when_first_ended=5, story=[], hints=0)
        self.once(v, A)
        self.assertEqual(v[A]["first_request"], 6)

    def test_the_setting_changed_while_a_task_runs(self):
        v = self.facts("host_switched_in_the_middle", into_the_running_page=True, third_while_first_ran="pending", third_story=[],
                       third_page="done", taken_for_foreign_input=False)
        self.assertEqual(v["copies"], [1, 1], "each handed to Claude Code once")
        self.once(v, A, B)

    def test_a_turn_typed_at_the_computer(self):
        v = self.facts("host_desktop_turn", story=["wait", "added"], taken_for_foreign_input=False)
        self.once(v, A, B)
        self.assertEqual((v[A]["first_request"], v[B]["first_request"]), (3, 3))

    def test_the_turn_ends_first(self):
        v = self.facts("host_final_text", stories=[["wait", "next"]], owner_attested=2, taken_for_foreign_input=False, main_requests=3)
        self.once(v, A)
        self.assertTrue(v["pages"][0]["text"])
        v = self.facts("host_final_text_two", stories=[["wait", "next"], ["wait", "next", "added"]], taken_for_foreign_input=False, main_requests=3)
        self.once(v, A, B)

    def test_stop_stops_the_task_and_keeps_the_messages(self):
        v = self.facts("host_stop", first_page="stopped", first_command_finished=False, stories=[["wait", "next"], ["wait", "next", "added"]],
                       taken_for_foreign_input=False)
        self.once(v, A, B)
        self.assertLess(v["seconds"], 5)

    def test_stop_everything_takes_the_message_back(self):
        """Not read during the stop, not after it is lifted; Esc once; the page says so; the next ordinary message works."""
        for name, esc in (("host_stop_everything", 1), ("host_stop_everything_lifted_at_once", 1), ("host_stop_everything_in_the_owners_terminal", 0)):
            with self.subTest(name):
                v = self.facts(name, esc=esc, read_after=False, refused=1)
                self.assertEqual({k: v["during"][k] for k in ("state", "end", "text", "read")},
                                 {"state": "cancelled", "end": "stopped", "text": STOPPED, "read": False})
                self.assertEqual((v["page"]["end"], v["page"]["text"], v["page"]["steered"]), ("stopped", STOPPED, None))
                if esc:
                    self.assertEqual((v["during"]["acted"], v["acted_after"]), ([], []), "nothing ran on its own")

    def test_a_stop_holds_when_the_host_restarts_or_does_not_answer(self):
        for name in ("host_restart_while_stopped", "host_restart_and_lifted", "host_hook_down", "host_hook_down_and_lifted", "host_hook_too_slow"):
            with self.subTest(name):
                v = self.facts(name, read=False, was_stopped="lifted" not in name)
                self.assertEqual((v["page"]["end"], v["page"]["text"], v["page"]["steered"]), ("stopped", STOPPED, None))

    def test_agentj_stop_with_the_host_away(self):
        """The whole commands. After `agentj resume` with nobody serving no host is there to change the page."""
        for off in ("", "_switched_off"):
            with self.subTest(off=off):
                v = self.facts("host_away_stop_then_phone" + off, commands=[[0, ""]], in_time=True, read=False)
                self.assertEqual((v["page"]["end"], v["page"]["text"]), ("stopped", STOPPED))
                self.facts("host_away_stop_then_command" + off, commands=[[0, ""], [0, ""]], in_time=True, read=False)

    def test_switched_off_a_restart_leaves_the_page_as_it_was(self):
        v = self.facts("host_restart_switched_off", copies=1)
        self.assertEqual((v["before"], v["before"]["end"], v["before"]["steered"]), (v["after"], "open", None))

    def test_the_same_words_right_after_a_restart(self):
        self.facts("host_same_words_right_after_a_restart", copies=1, registered=2, first=STOPPED, again="ALL DONE")

    def test_with_the_hook_gone_the_page_says_it_was_read(self):
        v = self.facts("host_hook_removed", read=True)
        self.assertEqual((v["page"]["end"], "可能已经执行" in v["page"]["text"]), ("done", True))

    def test_the_first_message_into_a_turn_typed_at_the_computer(self):
        """Taken back like the others, with the switch on or off; the same words said again right after the stop are carried out."""
        for name in ("host_desktop_stop", "host_desktop_stop_owners_terminal", "host_desktop_stop_switched_off"):
            with self.subTest(name):
                v = self.facts(name, copies=1, again="ALL DONE")
                self.assertEqual((v["during"]["read"], v["during"]["page"]["text"], v["page"]["text"], v["page"]["end"]), (False, STOPPED, STOPPED, "stopped"))

    def test_stop_twice_stops_the_kept_message_too(self):
        v = self.facts("host_stop_twice", esc=2, within_two_seconds=True, said_stopped=True, page="stopped")
        self.assertLessEqual(v["steps_after_the_second_stop"], 1)     # the step it was in may just have finished

    def test_declined_at_the_computer(self):
        v = self.facts("host_declined", story=["confirm", "next"], ran=False, taken_for_foreign_input=False)
        self.once(v, A)
        self.assertIn("note-3", v["first_text"], "what was said before the question stays on its page")
        self.assertLess(v["seconds"], 4)

    def test_the_same_words_later(self):
        v = self.facts("host_same_words_later", prompt_hook_under_a_second=True, prompt_hooks_seen=1, hints=0, taken_for_foreign_input=False)
        self.once(v, A)

    def test_another_writer(self):
        v = self.facts("host_copy", hints=1)
        self.once(v, A)
        v = self.facts("host_forged", lowered=True, hints=1, taken_for_foreign_input=True, ours_added=True)
        self.once(v, A)

    def test_a_confirmation_is_not_answered(self):
        v = self.facts("host_menu", answered_by_the_message=False, read_while_open=False, said_while_open=["confirm"], taken_for_foreign_input=False)
        self.once(v, A)
        # "wait" in between is there only when the confirmed command outlasts one look (four a second)
        self.assertIn(v["story"], (["confirm", "added"], ["confirm", "wait", "added"]))

    def test_compaction_in_the_middle_of_the_task(self):
        v = self.facts("host_compact", after_summary=True, taken_for_foreign_input=False)
        self.once(v, A)
        self.assertEqual((v["story"][0], v["story"][-1]), ("compact", "added"))

    def test_never_confirmed_never_sent_again(self):
        v = self.facts("host_unconfirmed", state="uncertain", read=False, still_queued=0)
        self.assertEqual((v["page"]["end"], v["page"]["uncertain"], "Claude Code" in v["page"]["text"]), ("done", True, True))

    def test_reminder(self):
        self.facts("reminder_works", reminders=2, first_after_call=8)
        self.facts("reminder_reads_do_not_count", reminders=0)
        self.facts("reminder_survives_a_message", reminders=1, first_after_call=8)
        self.facts("reminder_with_something_running_behind", reminders=1, first_after_call=8, background_live=True)
        self.facts("reminder_right_after_one_long_command", command_was_running=True, over_limit=True, warned_while_it_ran=False,
                   reminders=1, first_after_call=2)                 # told on the very next call after the seconds were up
        self.facts("foreground_wait_hint_not_wired", hint_reached_model=False)


def main(argv):
    if argv[:1] == ["--list"]:
        print("\n".join(SCENARIOS))
        return 0
    if argv[:1] != ["--scenario"] or len(argv) < 2 or argv[1] not in SCENARIOS:
        print(__doc__)
        return 2
    code = 1
    try:
        value = SCENARIOS[argv[1]]()
        if "--screen" in argv:
            print(CURRENT.screen())
        print(json.dumps(value, ensure_ascii=False), flush=True)
        code = 0
    except BaseException:
        import traceback
        traceback.print_exc()
        if CURRENT:
            print("screen:", CURRENT.screen(1200), "\nmain requests:", CURRENT.model.n, file=sys.stderr)
    finally:
        if CURRENT:
            CURRENT.close()
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(code)                                                   # the host adapter's own threads need no goodbye


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
