"""Live check, run by hand (not discovered as test_*): the phone's model / effort switch in Agent J's own terminal, with a
real Claude Code on a scratch HOME and a local fake API. No account, no login, nothing leaves 127.0.0.1.

    env -i PATH="$PATH" HOME="$(mktemp -d)" python3 tests/live_own_terminal_1222.py <claude binary> [<claude binary> …]

For every binary: switch to Opus 5.6, Sonnet 5.6 and Opus 5.5 (by the phone's list), then by typed full id with an effort;
after each, send one message and compare the model of the request that reached the API; the owner's default model must be the
same bytes before and after. Then: busy, the terminal ending in the middle, and serve restarting in the middle.
"""
import _hermetic  # noqa: F401,I001
import asyncio
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock, patch

from agentj import card_turn, claude_statusline, compose, native_advisory, shared, shared_pty, shared_report_history, shared_modelswitch as ms

KEY = "sk-ant-local-fake-0000000000000000000000"
IDS = {"opus-5.6": "claude-opus-5-6", "sonnet-5.6": "claude-sonnet-5-6", "opus-5.5": "claude-opus-5-5"}


class Api(BaseHTTPRequestHandler):
    seen, hold = [], 0.0
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def out(self, body, kind="application/json", code=200):
        self.send_response(code); self.send_header("content-type", kind); self.send_header("content-length", str(len(body)))
        self.end_headers(); self.wfile.write(body)

    def do_HEAD(self):
        self.out(b"")

    def do_GET(self):
        self.out(b"{}", code=404)

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("content-length") or 0))
        if "/v1/messages" not in self.path:
            return self.out(b"{}", code=404)
        d = json.loads(raw)
        if "count_tokens" in self.path:
            return self.out(b'{"input_tokens":10}')
        said = d.get("messages") or []              # what is new in this request: everything after the last answer
        at = max((i + 1 for i, m in enumerate(said) if m.get("role") == "assistant"), default=0)
        text = json.dumps(said[at:], ensure_ascii=False)
        Api.seen.append({"model": d.get("model"), "effort": (d.get("output_config") or {}).get("effort"), "text": text,
                         "side": not d.get("tools")})
        if "SLOW" in text:
            time.sleep(Api.hold)
        msg = {"id": "msg_1", "type": "message", "role": "assistant", "model": d.get("model"), "content": [], "stop_reason": None,
               "stop_sequence": None, "usage": {"input_tokens": 10, "output_tokens": 1}}
        if not d.get("stream"):
            return self.out(json.dumps({**msg, "content": [{"type": "text", "text": "OK"}], "stop_reason": "end_turn"}).encode())
        ev = [("message_start", {"message": msg}), ("content_block_start", {"index": 0, "content_block": {"type": "text", "text": ""}}),
              ("content_block_delta", {"index": 0, "delta": {"type": "text_delta", "text": "OK"}}), ("content_block_stop", {"index": 0}),
              ("message_delta", {"delta": {"stop_reason": "end_turn", "stop_sequence": None}, "usage": {"output_tokens": 2}}), ("message_stop", {})]
        self.out("".join(f"event: {k}\ndata: {json.dumps({'type': k, **v})}\n\n" for k, v in ev).encode(), "text/event-stream")


class Rig:
    def __init__(self, root, exe, port, default="haiku"):
        Api.seen.clear()                        # the binaries of one command use the same words: never read the last one's requests
        self.root, self.work, self.conf, self.state = root, root / "work", root / "claude", root / "state"
        for p in (self.work, self.conf, self.state):
            p.mkdir(mode=0o700, exist_ok=True)
        os.environ.update(CLAUDE_CONFIG_DIR=str(self.conf), AGENTJ_CLAUDE_BIN=str(exe), ANTHROPIC_API_KEY=KEY, LANG="C.UTF-8",
                          ANTHROPIC_BASE_URL=f"http://127.0.0.1:{port}", CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1", DISABLE_AUTOUPDATER="1")
        self.settings = self.conf / "settings.json"
        self.settings.write_text(json.dumps({"theme": "dark", **({"model": default} if default else {})}, indent=2) + "\n")
        (self.conf / ".claude.json").write_text(json.dumps({"hasCompletedOnboarding": True, "theme": "dark", "customApiKeyResponses":
            {"approved": [KEY[-20:]], "rejected": []}, "projects": {str(self.work.resolve()): {"hasTrustDialogAccepted": True,
                                                                                       "hasCompletedProjectOnboarding": True}}}))
        self.logs, self.cards, self.sessions = [], [], {}
        self.control = socket.socket(socket.AF_UNIX); self.control.bind(str(self.state / "control.sock")); self.control.listen()
        os.environ["PYTHONPATH"] = str(Path(shared.__file__).resolve().parents[1])
        claude_statusline.set_enabled(True, self.state, self.work)

    def agent(self):
        host = Mock(); host.lang = "zh"; host.preferences = {}; host.stopped.return_value = False; host.stopping = asyncio.Event()
        host.st.root = host.st.perm_dir = self.state
        host.st.write_private.side_effect = lambda p, b: Path(p).write_bytes(b)
        host.st.log.side_effect = lambda *a, **k: self.logs.append((*a, k))
        host.busy = None; shared_report_history.attach = lambda a: None
        host.read_stdin = False                 # the service's terminal: its own helper process, it outlives serve
        host.st.agent_session.side_effect = self.sessions.get
        host.st.set_agent_session.side_effect = self.sessions.__setitem__
        # The owner at the phone: the first answer of the card ("Yes, switch to …"). Pairing and signatures are not what is checked.
        host._approvers.return_value = ["phone"]; host.st.sign_key.return_value = "key"
        card_turn.capture = lambda *a, **k: Mock(revoked=0)
        card_turn.live, card_turn.revocations = lambda *a, **k: True, lambda *a, **k: 0

        async def question(qs, gone=None, meta=None, **k):
            self.cards.append(qs[0])
            meta.update(id="q", device="phone")
            return "answer", [[1]]
        host.question = question
        a = shared.SharedClaudeAgent(host, {"kind": "claude", "dir": str(self.work), "session_mode": "shared", "language": "zh",
                                            "_workflow_ceo": True, "shared_identity": False})
        a.cfg.pop("_workflow_ceo")
        host.agent = a
        return a

    def default(self):
        return json.loads(self.settings.read_text()).get("model")


async def until(ok, seconds=60, what=""):
    end = time.monotonic() + seconds
    while not ok():
        assert time.monotonic() < end, "timed out: " + what
        await asyncio.sleep(.1)


def asked(word):
    """The model that was asked to answer `word`: the request whose newest message it is. Later requests carry it in their
    history, and titles are asked of another model."""
    return next((r["model"] for r in Api.seen if word in r["text"] and not r.get("side")), None)


async def say(a, word):
    """One message through the session's own terminal, until the turn is over."""
    os.write(a.master, f"say {word}".encode()); await asyncio.sleep(.3); os.write(a.master, b"\r")
    await until(lambda: asked(word), 30, "the request of " + word)
    await until(lambda: a.state.status == "idle" and (native_advisory.registry(a) or {}).get("status") == "idle", 30, "turn end")
    return asked(word)


async def phone(a, word):
    """The same from the phone: the agent's own turn, which goes in through the session's message socket."""
    a.cur_send = compose.Send("phone", "", 1, "say " + word, source={"kind": "phone", "role": "owner"})
    await asyncio.wait_for(a.turn("say " + word), 90)
    await until(lambda: asked(word), 30, "the request of " + word)
    return asked(word)


async def ready(a, drawn=True):
    """`drawn=False`: just taken over again, where the kept screen may still lack Claude Code's prompt."""
    await until(lambda: a.session is not None and native_advisory.owned(a)
                and (not drawn or ms.input_text(a.menu_desk.surface.text()) is not None)
                and (native_advisory.registry(a) or {}).get("status") == "idle", 60, "the terminal")


async def settle(a, model, why):
    """A queued switch followed to its end; a "Switch model?" card (answered above) until the session has the model."""
    if why == "queued":
        await until(lambda: a.model_pending is None and (a._pending_task is None or a._pending_task.done()), 40, "the queued switch")
    await until(lambda: a.cur_model() == model and a.menu_desk.current is None and not a.native_lock.locked(), 40, f"{model} ({why})")


async def main(exe, parts):
    version = subprocess.run([exe, "--version"], capture_output=True, text=True).stdout.strip()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Api); srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    with tempfile.TemporaryDirectory(prefix="aj-live-", dir="/tmp", ignore_cleanup_errors=True) as t:
        rig = Rig(Path(t), exe, srv.server_port)
        before = rig.default()
        typed = "opus-5.6" if tuple(map(int, version.split()[0].split("."))) < (2, 1, 354) else "opus-5.5"     # not in its picker

        def check(name, got, want):
            print(f"{version:24} {'ok  ' if got == want else 'FAIL'} {name}: {got}" + ("" if got == want else f" (want {want})"), flush=True)
            Rig.bad = getattr(Rig, "bad", 0) + (got != want)
        def fresh():
            rig.sessions.clear()                # a new conversation: nothing cached, so Claude Code asks nothing
            return rig.agent()
        if "switch" in parts:
            a = rig.agent(); a.start()
            try:
                await ready(a)
                await say(a, "word-first")
                await a.refresh_models()
                check("list", sorted(IDS.keys() - {m["id"] for m in a.models_cache}), [])
                for n, (mid, full) in enumerate(IDS.items()):
                    why = await a.model_set({"model": mid, "effort": None})
                    await settle(a, mid, why)
                    got = await say(a, f"word-list-{n}")
                    check(f"pill {mid} ({why})", (got, a.cur_model(), rig.default()), (full, mid, before))
                for n, (mid, full) in enumerate(IDS.items()):
                    r = await a.command("model", full + (" low" if n else ""))
                    await settle(a, mid, "queued" if r.kind == "info" else r.kind)
                    if n:                                   # after a "Switch model?" card the effort is a second pick, as in Herdr
                        await a.model_set({"model": mid, "effort": "low"})
                        await until(lambda: a.cur_effort() == "low", 40, "low effort")
                    got = await say(a, f"word-typed-{n}")
                    check(f"typed {full}", (got, a.cur_effort() == "low" or not n, rig.default()), (full, True, before))
                # tapped the moment a turn is over, and the next message sent from the phone at once: the new model answers it
                for n, (mid, full) in enumerate(IDS.items()):
                    await say(a, f"word-before-{n}")
                    why = await a.model_set({"model": mid, "effort": None})
                    msg = asyncio.create_task(phone(a, f"word-next-{n}"))
                    got = await msg
                    check(f"message right after the tap {mid} ({why})", (got, a.cur_model(), rig.default()), (full, mid, before))
                # a half-written line at the computer holds the switch: the message goes on, and the owner is told by which model
                await until(lambda: native_advisory.settled(a), 10, "settle")
                os.write(a.master, b"half a line"); await asyncio.sleep(.5)
                why = await a.model_set({"model": "sonnet-5.6", "effort": None})
                a.host.agent_notice.reset_mock()
                got = await phone(a, "word-held")
                told = " ".join(str(c.args[0]) for c in a.host.agent_notice.call_args_list)
                check("held: old model, and said so", (why, got, a.cur_model(), "Opus 5.5 回答" in told and "还在排队" in told),
                      ("queued", IDS["opus-5.5"], "opus-5.5", True))
                os.write(a.master, b"\x7f" * 11)
                await settle(a, "sonnet-5.6", why)
                check("held: switched once the line is gone", (await phone(a, "word-freed"), a.cur_model()), (IDS["sonnet-5.6"], "sonnet-5.6"))
                await settle(a, "opus-5.5", await a.model_set({"model": "opus-5.5", "effort": None}))
                # busy: nothing is typed into a running turn; the switch follows it
                Api.hold = 4.0
                os.write(a.master, b"say SLOW-turn"); await asyncio.sleep(.3); os.write(a.master, b"\r")
                await until(lambda: asked("SLOW-turn"), 20, "slow turn")
                at = len(Api.seen)
                why = await a.model_set({"model": "sonnet-5.6", "effort": None})
                check("busy: queued", (why, asked("SLOW-turn"), a.cur_model()), ("queued", IDS["opus-5.5"], "opus-5.5"))
                await settle(a, "sonnet-5.6", why)
                check("busy: switched after the turn", (await say(a, "word-after"), rig.default(), len(Api.seen) > at), (IDS["sonnet-5.6"], before, True))
            finally:
                await a.stop()
        if "cut" in parts:
            # the id is typed and saved, and the terminal ends before anything was put back
            a = fresh(); a.start()
            try:
                await ready(a)
                real, pid, saved = ms.DefaultGuard.restore, a.session["pid"], []

                def cut(guard):
                    if rig.default() == IDS[typed] and not saved:
                        saved.append(1); os.kill(pid, signal.SIGKILL)
                        end = time.monotonic() + 5
                        while native_advisory.owned(a) and time.monotonic() < end:
                            time.sleep(.05)
                        return False
                    return real(guard)
                with patch.object(ms.DefaultGuard, "restore", cut):
                    why = await a.model_set({"model": typed, "effort": None})
                await until(lambda: rig.default() == before, 20, "the default after the cut")
                check("terminal ended in the middle", (bool(saved), why, rig.default()), (True, "own_gone", before))
                print("   the phone is told:", a.host.agent_notice.call_args.args[0])
            finally:
                await a.stop()
        if "restart" in parts:
            # serve ends right after Claude Code saved the typed model; Claude Code lives on and the next serve takes it over
            a = fresh(); a.start()
            await ready(a); pid = a.session["pid"]
            with patch.object(ms.DefaultGuard, "restore", lambda g: False):        # this serve never gets to it
                task = asyncio.create_task(a.model_set({"model": typed, "effort": None}))
                await until(lambda: rig.default() == IDS[typed], 30, "the save")
                task.cancel(); a.host.stopping.set(); await a.stop()
            check("restart: left by the last serve", rig.default(), IDS[typed])
            a = rig.agent(); a.start()
            try:
                await until(lambda: rig.default() == before, 20, "the default after the restart")
                await ready(a, drawn=False)
                check("restart: put back, same Claude Code", (rig.default(), a.session["pid"] == pid), (before, True))
                why = await a.model_set({"model": "sonnet-5.6", "effort": "high"})
                await settle(a, "sonnet-5.6", why)
                check("restart: switches again", (await say(a, "word-last"), a.cur_effort(), rig.default()), (IDS["sonnet-5.6"], "high", before))
            finally:
                await a.stop()
                await asyncio.to_thread(shared_pty.shutdown, rig.state)
    srv.shutdown()


if __name__ == "__main__":
    for exe in sys.argv[1:]:
        asyncio.run(main(exe, os.environ.get("PARTS", "switch,cut,restart")))
    sys.exit(1 if getattr(Rig, "bad", 0) or len(sys.argv) < 2 else 0)
