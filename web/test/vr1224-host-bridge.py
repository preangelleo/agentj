"""vr-cloud-pending-cards-1224: the real serve.Host behind fakehost.mjs (which only does the Noise link).

One JSON object per line. In: {"n", "op", ...} → out {"n", "v"}. Everything the host sends to a remote → {"dev", "m"}.
The state folder is the argument: killing this process and starting it again on the same folder is a host restart."""
import asyncio
import json
import pathlib
import sys
from unittest import mock

HOST = pathlib.Path(__file__).resolve().parents[2] / "host"
sys.path[:0] = [str(HOST), str(HOST / "tests")]
import _hermetic  # noqa: E402,F401
from agentj import menu, provenance, serve  # noqa: E402
from agentj.state import State  # noqa: E402
from test_l1 import Phone, _host  # noqa: E402


class Agent:
    """Takes every message at once; its short answer makes one more page, as a real turn does."""
    kind, halting, cur_send = "claude", False, None

    def __init__(self, host):
        self.host, self.log = host, host.st.root / "agent-heard.jsonl"       # on disk: what it heard survives a kill

    @property
    def got(self):
        return [json.loads(x) for x in self.log.read_text().splitlines()] if self.log.exists() else []

    def submit(self, send):
        with self.log.open("a") as f:
            f.write(json.dumps(send.text) + "\n")
        send.state = "delivered"
        if self.host.receipts is not None and send.sid:
            serve._rcpt(self.host, send.device, send.sid, "deliv", send.turn)     # as agent.py does when it hands it over
        asyncio.get_running_loop().call_later(0.03, lambda: self.host.hist_update(send.turn, append="收到。", end="done"))

    def passthrough(self, name):
        return False


def out(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


async def main(root):
    st = State(pathlib.Path(root) / "s")
    if not st.config_path.exists():
        st.init(relay="ws://127.0.0.1:1")
    host = _host(st, [])
    host.agent = Agent(host)
    host._setup_round_trip = mock.AsyncMock()
    host._model_set_flush = mock.AsyncMock()
    sessions, book = {}, st.root / "test-devices.json"
    paired = json.loads(book.read_text()) if book.exists() else {}

    async def send_app(s, obj):
        out({"dev": s.label, "m": obj})
        return True
    host.send_app = send_app

    def session(dev):
        if dev not in sessions:
            if dev not in paired:                          # paired once: after a restart it is the same device, as in real life
                p = Phone(st, dev)
                paired[dev] = [p.did, p.pub.hex()]
                book.write_text(json.dumps(paired))
            did, pub = paired[dev]
            s = serve.Session(cid=len(sessions) + 11, state="ready", device=did, name=dev, pub=bytes.fromhex(pub), p33=True, provenance=provenance.phone())
            s.label, s.card_form = dev, True
            sessions[dev] = host.sessions[s.cid] = s
        return sessions[dev]

    def view():
        return {"epoch": host.hist.epoch, "turns": list(host.hist.turns.values()), "list": host.pend.message(), "got": host.agent.got}

    def future():
        return asyncio.get_running_loop().create_future()

    async def op(r):
        k = r["op"]
        if k == "app":
            await host._app(session(r["dev"]), r["m"])
        elif k == "add":
            return host.hist_add(r["src"], r.get("text", ""), r.get("end", "done"), **r.get("kw", {}))["id"]
        elif k == "update":
            host.hist_update(r["id"], **r["kw"])
        elif k == "ctl":
            return host.pend.on_ctl(r["req"])
        elif k == "menu":                                  # the real 「/」 list, as serve answers menu_get
            return menu.for_phone(None, [], r["lang"], [])
        elif k == "clear":
            host.hist.reset("clear")
            host.hist_meta_all()
        elif k == "age":                                   # as if those pages had been written that long ago
            for i in r["ids"]:
                host.pend.items[i]["ts"] -= r["ms"]
            host.pend._save()
            host.pend.publish()
        elif k == "ask":
            host.asks[r["id"]] = serve.Ask(r["id"], r.get("tool", "Bash"), r["summary"], "d", {}, "i", 1e12, future(),
                                           require_passkey=bool(r.get("passkey")))
            host.pend.touch()
        elif k == "answered":
            host.asks.pop(r["id"]).fut.set_result(("allow", None, None, None))
            host.pend.touch()
        elif k == "question":
            host.questions[r["id"]] = serve.Question(r["id"], r["qs"], "d", 1e12, future())
            host.pend.touch()
        elif k == "q_done":
            host.questions.pop(r["id"]).fut.set_result(("answer", [0], None, None, None))
            host.pend.touch()
        return view()

    async def run(r):
        try:
            out({"n": r["n"], "v": await op(r)})
        except Exception as e:  # noqa: BLE001 — a test helper: the page's own test shows it
            out({"n": r["n"], "err": repr(e)})

    host.hist.epoch = host.hist.epoch or 1                 # as after a first /clear: at 0 the page keeps every choose card grey
    host.receipts_restart()                                # serve.run does this on every start
    session("watch")                                     # hears every broadcast; fakehost passes them on once
    rd = asyncio.StreamReader(limit=1 << 26)
    await asyncio.get_running_loop().connect_read_pipe(lambda: asyncio.StreamReaderProtocol(rd), sys.stdin)
    out({"n": 0, "v": view()})
    tasks = set()
    while line := await rd.readline():
        t = asyncio.ensure_future(run(json.loads(line)))
        tasks.add(t)
        t.add_done_callback(tasks.discard)


asyncio.run(main(sys.argv[1]))
