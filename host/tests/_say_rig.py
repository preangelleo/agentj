"""vr-cloud-send-fast-1224: a real serve (Host.run, its queues, a real Agent process on the stand-in claude) with two phones,
a phone link that takes LINK seconds per frame, and a disk whose every write / rename / delete / lock can take `slow` s.
Uses nothing newer than main before that ticket, so the same measurement runs on both sides:

    python3 tests/_say_rig.py busy  --turn 60 --count 20 [--slow 0.5] [--phones 2]
    python3 tests/_say_rig.py idle  --count 50 [--slow 0.5]
"""
import _hermetic  # noqa: F401,I001
import argparse
import asyncio
import contextlib
import fcntl
import json
import os
import pathlib
import statistics
import sys
import tempfile
import time
from unittest.mock import patch

from agentj import diskq, provenance, wire
from test_audit1122_relay_lanes import _Phone
from test_l1 import HERE, Phone, _host, _state

LINK = 0.02
WORK = "请把整个项目通读一遍"


def sid() -> str:
    return wire.b64u(os.urandom(16))


class Disk:
    """Every op that reaches the disk waits `slow` s in the thread that calls it."""
    OPS = ((os, "fsync"), (os, "replace"), (os, "unlink"), (fcntl, "flock"))

    def __init__(self, ops=None):
        self.slow, self.ops = 0.0, ops

    def __enter__(self):
        self.patches = [patch.object(mod, name, self._wrap(name, getattr(mod, name))) for mod, name in self.OPS]
        for p in self.patches:
            p.start()
        return self

    def __exit__(self, *exc):
        self.slow = 0.0
        for p in self.patches:
            p.stop()

    def _wrap(self, name, real):
        def op(*a, **kw):
            if self.slow and (self.ops is None or name in self.ops):
                time.sleep(self.slow)
            return real(*a, **kw)
        return op


class Rig:
    def __init__(self, folder, *, turn=0.0, phones=1, link=LINK):
        self.root, self.turn = pathlib.Path(folder), turn
        env = {"XDG_CONFIG_HOME": str(self.root / "config")}
        with patch.dict(os.environ, env):
            self.st = _state(folder)
        (self.root / "work").mkdir(exist_ok=True)
        wrapper = self.root / "claude"
        wrapper.write_text(f"#!/bin/sh\nexec {sys.executable} {HERE / 'fakeclaude.py'} \"$@\"\n")
        wrapper.chmod(0o700)
        script = self.root / "work" / "script.json"
        script.write_text(json.dumps({WORK: {"sleep": turn, "reply": "通读完了"}, "__log_inputs__": True}))
        self.inputs = self.root / "work" / ".in.jsonl"
        self.env = {"AGENTJ_CLAUDE_BIN": str(wrapper), "FAKE_CLAUDE_LOG": str(self.inputs), "FAKE_CLAUDE_SCRIPT": str(script), **env}
        with patch.dict(os.environ, env):
            self.st.set_agent_config("claude", str(self.root / "work"))
        self.n, self.sent, self.at, self.link = phones, [], {}, link
        self.stall, self.frames = 0.0, 0

    async def __aenter__(self):
        self._env = patch.dict(os.environ, self.env)
        self._env.start()
        self.waits = patch.multiple(diskq, LOOP_WAIT=_hermetic.DISKQ_LOOP_WAIT, BUFFER_FOR=_hermetic.DISKQ_BUFFER_FOR)
        self.h = h = _host(self.st, self.sent)
        link = asyncio.Lock()

        async def send_app(s, obj):
            async with link:
                await asyncio.sleep(self.link)
            self.frames += 1
            self.sent.append((s.cid, obj))
            if obj.get("t") == "say_res":
                self.at[obj["sid"]] = (time.monotonic(), obj)
            return True
        h.send_app = send_app
        self.run = asyncio.create_task(h.run())
        await self.until(lambda: h.agent is not None and h.post_q is not None)
        self.phones = []
        for cid in range(1, self.n + 1):
            p = Phone(self.st, name=f"手机{cid}")
            ph = _Phone(h, cid, p.did)
            ph.s.pub, ph.s.provenance = p.pub, provenance.phone()
            self.phones.append(ph)
        self.waits.start()
        self.beat = asyncio.create_task(self._beat())
        return self

    async def __aexit__(self, *exc):
        self.waits.stop()
        self.beat.cancel()
        self.h.stopping.set()
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(asyncio.shield(self.run), 20)
        self.run.cancel()
        await asyncio.gather(self.run, self.beat, return_exceptions=True)
        await diskq.aflush()
        self._env.stop()

    async def _beat(self):
        while True:
            at = time.monotonic()
            await asyncio.sleep(0.005)
            self.stall = max(self.stall, time.monotonic() - at - 0.005)

    async def until(self, check, seconds=60.0):
        end = time.monotonic() + seconds
        while not check():
            if time.monotonic() > end:
                raise AssertionError(f"timeout; last frames {[o.get('t') for _, o in self.sent[-8:]]}")
            await asyncio.sleep(0.01)

    async def tap(self, ph, text, x=None):
        x, t0 = x or sid(), time.monotonic()
        await self.h._queue_relay_frame(ph.frame({"t": "say", "sid": x, "text": text, "ts": 0}))
        return x, t0

    async def work(self):
        """The Agent is on a long turn and its text streams, as while the phone's dot is blue."""
        await self.tap(self.phones[0], WORK)
        await self.until(lambda: self.h.cur_turn is not None and self.h.agent.status == "working")

        async def stream():
            i = 0
            while self.h.agent.status == "working":
                i += 1
                self.h.agent_text(f"第 {i} 步：读完了一个文件，继续看下一个。")
                await asyncio.sleep(0.1)
        self.streaming = asyncio.create_task(stream())
        await asyncio.sleep(0.5)

    def heard(self):
        """What the stand-in claude received, in order."""
        lines = self.inputs.read_text().splitlines() if self.inputs.exists() else []
        return [str(json.loads(x)["input"]) for x in lines if '"input"' in x]

    async def answers(self, taps, seconds):
        await self.until(lambda: all(x in self.at for x, _ in taps), seconds)
        return [(self.at[x][0] - t0, self.at[x][1]) for x, t0 in taps]


async def measure(a):
    with tempfile.TemporaryDirectory() as d, Disk() as disk:
        async with Rig(d, turn=a.turn, phones=a.phones, link=a.link) as rig:
            if a.what == "busy":
                await rig.work()
            else:
                await rig.tap(rig.phones[0], "先热一下")
                await rig.until(lambda: any("先热一下" in x for x in rig.heard()))
                await asyncio.sleep(0.5)
            disk.slow, rig.stall = a.slow, 0.0
            taps, rows, to_ai = [], [], []
            for i in range(a.count):
                ph = rig.phones[i % len(rig.phones)]
                taps.append(await rig.tap(ph, f"第 {i + 1} 条：进展怎么样？"))
                if a.what == "idle":                    # as in a conversation: the next one once the AI has this one
                    rows += await rig.answers(taps[-1:], a.limit)
                    await rig.until(lambda: any(f"第 {i + 1} 条：" in x for x in rig.heard()), a.limit)
                    to_ai.append(time.monotonic() - taps[-1][1])
                    await asyncio.sleep(0.2)
                else:
                    await asyncio.sleep(a.gap)
            if a.what == "busy":
                rows = await rig.answers(taps, a.limit)
                busy = rig.h.agent.status == "working"
            stall = rig.stall
            disk.slow = 0.0
            ok = [t for t, o in rows if o.get("ok")]
            print(json.dumps({"what": a.what, "slow": a.slow, "link": a.link, "gap": a.gap, "turn": a.turn, "phones": a.phones, "count": len(rows),
                              "ok": len(ok), "why": sorted({o.get("why") for _, o in rows if not o.get("ok")}),
                              "median_ms": round(statistics.median(ok) * 1000), "max_ms": round(max(ok) * 1000),
                              "loop_stall_ms": round(stall * 1000),
                              **({"to_ai_median_ms": round(statistics.median(to_ai) * 1000)} if to_ai else {}),
                              **({"agent_still_working": busy} if a.what == "busy" else {}),
                              "each_ms": [round(t * 1000) if o.get("ok") else o.get("why") for t, o in rows]}), flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("what", choices=("busy", "idle"))
    p.add_argument("--turn", type=float, default=60.0)
    p.add_argument("--count", type=int, default=20)
    p.add_argument("--slow", type=float, default=0.0)
    p.add_argument("--phones", type=int, default=1)
    p.add_argument("--link", type=float, default=LINK)
    p.add_argument("--gap", type=float, default=0.25)
    p.add_argument("--limit", type=float, default=200.0)
    asyncio.run(measure(p.parse_args()))
