"""0311 (chairman 12-06 00:39): a plaza package published by this owner's own host installs with no card.

Own = the publisher signature (already verified over the downloaded bytes, name, type and version) is this host's identity
key, or the identity key of an ACTIVE same-owner host that proves holding it by signing a fresh challenge over the
authenticated peer channel. Everyone else's package, an unsigned one, a tampered one, a replayed signature or a revoked /
silent peer keeps the existing card or refusal. Real publish (run_publish), real serve (plaza_host.handle), real Host.ask,
real bilateral same-owner relation (test_0306 fixture); no network, fake HOME (_hermetic).
"""
import _hermetic  # noqa: F401,I001
import asyncio
import io
import itertools
import os
import sys
import time
import unittest
from unittest import mock

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import market_fixtures as fx
import test_0306_sameowner_task_plaza as so06
import test_plaza_install_card as base
from agentj import bundle, market, market_guard, plaza_trust, same_owner, wire
from test_market import OR_KEY, FakeJev, digest_of


def signed(key, data, m, at=None):
    return plaza_trust.sign(key, m["name"], m["type"], m["version"], bundle.sha256(data), at or int(time.time()))


class Local(base.CardFixture):
    """Publish on this host → `agentj plaza request` on this host (serve path)."""

    def setUp(self):
        super().setUp()
        from agentj import application_ingress, plaza
        for p in (mock.patch.object(plaza, "seat_gate", return_value=None),     # the owner's own turn (as test_plaza_host_install)
                  mock.patch.object(application_ingress, "allowed", return_value=True),
                  mock.patch.object(application_ingress, "current",
                                    return_value=type("Live", (), {"_transport_live": lambda self: True})())):
            p.start()
            self.addCleanup(p.stop)
        self.notices = []
        self.host.agent_notice = lambda text, **kw: self.notices.append(text)
        self.k = itertools.count()

    def run_host(self, req, outcome="deny"):
        from agentj import plaza_host

        async def go():
            start = len(self.cards())
            task = asyncio.create_task(plaza_host.handle(self.host, req, None, post=self.srv, get=self.srv.get))
            for _ in range(600):
                await asyncio.sleep(0.005)
                if len(self.cards()) > start or task.done():
                    break
            if len(self.cards()) > start:
                await self.host._app(self.s, self.phone.answer(self.cards()[-1], outcome == "allow"))
            return await asyncio.wait_for(task, 10)
        return asyncio.run(go())

    def flow(self, name, key=None, version="1.0.0", over=None, readme="# Synthetic\n"):
        """A synthetic workflow (WebFetch beyond the Agent → normally a card), signed by `key` (None = unsigned)."""
        data, m = bundle.build(fx.make_workflow(self.work / f"own-{name}-{next(self.k)}", name=name,
                               files={"params.schema.json": '{"type":"object","properties":{}}', "README.md": readme,
                                      "scaffold/AGENTS.md": "# Synthetic package\n"},
                               version=version, params_schema="params.schema.json", roles=[], automations=[],
                               entry="scaffold/AGENTS.md", requires={"harness": ["codex"]},
                               install={"post_install": [], "verify": None}, permissions={"tools": ["WebFetch"]}))
        self.srv.add(data, detail_over={**(signed(key, data, m) if key else {}), **(over or {})})
        return data, m

    def req(self, name):
        return {"name": name, "harness": "codex", "workspace": str(self.e.home / "installed")}

    def there(self, name):
        return (self.e.home / "installed" / name).is_dir()

    def test_published_here_then_requested_here_installs_without_a_card(self):
        src = fx.make_skill(self.e.root / "mine", name="my-skill")

        def pub(**kw):
            o = io.StringIO()
            rc = market.run_publish(str(src), st=self.st, post=self.srv, put=self.srv.put, identity=("devbox", "alice"), out=o,
                                    env={"OPENROUTER_API_KEY": OR_KEY}, transport=FakeJev(), **kw)
            return rc, o.getvalue()
        rc, out = pub()
        self.assertEqual(rc, 0, out)
        rc, out = pub(owner_confirmed=True, digest=digest_of(out))
        self.assertEqual(rc, 0, out)
        inner = next(c for c in self.srv.calls if c["route"] == "publish")["inner"]
        body = self.srv.puts[0][1]
        self.srv.add(body, detail_over={k: inner[k] for k in ("host_sig", "host_pubkey", "host_signed_at")})
        res = self.run_host({"name": "my-skill", "harness": "claude_code"})
        self.assertEqual(res["rc"], 0, res)
        self.assertEqual(self.cards(), [])
        self.assertTrue((self.e.home / ".claude" / "skills" / "my-skill").is_dir())
        rec = next(r for r in market.read_installed(self.st) if r["name"] == "my-skill")
        own = rec["own_publisher"]
        self.assertEqual((own["fp"], own["host"]), (plaza_trust.fingerprint(self.st.signing_pub()), "self"))
        # security r1 F1: no card, but what goes beyond the Agent (here Bash, exec, a secret) stays on the receipt
        self.assertEqual({(x["kind"], x["name"]) for x in own["extra"]} >= {("secret", "DEMO_TOKEN"), ("exec", "exec")}, True, own)
        self.assertNotIn("perm_grant", rec)
        self.assertIn("不弹确认卡", res["out"])
        self.assertEqual(self.notices, ["已由 Agent J 主机安装：my-skill 1.0.0"])
        self.assertEqual(market_guard.read_publishers(self.st)["my-skill"]["fp"], rec["own_publisher"]["fp"])

    def test_other_publisher_unsigned_and_group_keep_the_card(self):
        self.flow("their-flow", Ed25519PrivateKey.generate())
        self.flow("bare-flow")
        for name in ("their-flow", "bare-flow"):
            with self.subTest(name=name):
                before = len(self.cards())
                res = self.run_host(self.req(name), "deny")
                self.assertEqual((res["rc"], res["why"]), (market.EXIT_PERMISSION, "denied"))
                self.assertEqual(len(self.cards()), before + 1)
                self.assertFalse(self.there(name))
        self.flow("own-flow", self.st.signing_key())
        before = len(self.cards())
        res = self.run_host({"names": ["own-flow", "their-flow"], "harness": "codex",
                             "workspace": str(self.e.home / "installed")}, "deny")
        self.assertEqual(len(self.cards()), before + 1)
        self.assertIn("their-flow", self.cards()[-1]["summary"])
        self.assertNotIn("own-flow", self.cards()[-1]["summary"])
        self.assertTrue(self.there("own-flow"))
        self.assertFalse(self.there("their-flow"))
        self.assertEqual([r["rc"] for r in res["results"]], [0, market.EXIT_PERMISSION])

    def test_own_signature_over_changed_bytes_or_another_version_is_refused(self):
        data, m = self.flow("cut-flow", self.st.signing_key())
        d = self.srv.packages["cut-flow"]["detail"]
        evil = bytearray(data)
        evil[-40] ^= 1
        self.srv.packages["cut-flow"]["data"] = bytes(evil)
        res = self.run_host(self.req("cut-flow"))                       # bytes changed in transit: sha ≠ the listing
        self.assertNotEqual(res["rc"], 0, res)
        self.assertEqual(self.cards(), [])
        self.assertFalse(self.there("cut-flow"))
        old = {k: d[k] for k in ("host_sig", "host_pubkey", "host_signed_at")}
        for version, readme in (("1.0.0", "# Changed on the server\n"), ("1.0.1", "# Synthetic\n")):
            with self.subTest(version=version):        # listing re-hashed to new content / replayed onto another version
                self.flow("cut-flow", None, version=version, over=old, readme=readme)
                res = self.run_host(self.req("cut-flow"))
                self.assertEqual(res["rc"], market.EXIT_SIGNATURE, res)
                self.assertEqual(self.cards(), [])
                self.assertFalse(self.there("cut-flow"))

    def test_group_or_friend_turn_still_cards_an_own_package(self):
        """Security r1 F2 / r2 N1: a group source or a Host-made friend / WeChat / assist task keeps the owner's one veto."""
        from agentj import provenance
        self.flow("own-flow", self.st.signing_key())
        sources = [{"kind": "group", "id": "g-synthetic"}] + [provenance.HostDelegated({"kind": k, "role": "task"})
                                                               for k in ("friend_task", "wechat_task", "official_assist")]
        for src in sources:
            with self.subTest(kind=src["kind"]), provenance.request_source(src):
                before = len(self.cards())
                res = self.run_host(self.req("own-flow"), "deny")
                self.assertNotEqual(res["rc"], 0, res)
                self.assertLessEqual(len(self.cards()), before + 1)
                self.assertFalse(self.there("own-flow"))

    def test_stopped_host_does_not_skip_the_card(self):
        """Security r1 F4: an estop that lands after the request arrived ends the no-card path."""
        self.flow("own-flow", self.st.signing_key())
        calls = iter([False])
        with mock.patch.object(type(self.host), "stopped", lambda h: next(calls, True)):
            res = self.run_host(self.req("own-flow"), "allow")
        self.assertNotEqual(res["rc"], 0, res)
        self.assertFalse(self.there("own-flow"))

    def test_signed_by_a_key_claiming_our_channel_is_not_ours(self):
        other = Ed25519PrivateKey.generate()
        data, m = self.flow("fake-flow", other)
        d = self.srv.packages["fake-flow"]["detail"]
        d["host_pubkey"] = wire.b64u(self.st.signing_pub())          # our public key, their signature
        res = self.run_host(self.req("fake-flow"))
        self.assertEqual(res["rc"], market.EXIT_SIGNATURE, res)
        self.assertFalse(self.there("fake-flow"))
        self.assertEqual(self.cards(), [])


class Peer(so06.Journey):
    """Another host of the same owner (real bilateral same-owner relation) published it; this host installs it."""
    for _n in [n for n in dir(so06.Journey) if n.startswith("test_")]:
        locals()[_n] = None
    del _n

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.k = itertools.count()
        self.router = asyncio.create_task(self.route())
        self.addAsyncCleanup(self.stop_router)

    async def stop_router(self):
        self.router.cancel()
        await asyncio.gather(self.router, return_exceptions=True)

    async def route(self):
        """The local peer transport for the 0311 messages (the 0306 pump carries only its own types)."""
        pos = [len(self.source.net.sent), len(self.remote.net.sent)]
        self.dropped = False
        while True:
            for i, (src, dst) in enumerate(((self.source, self.remote), (self.remote, self.source))):
                rows = src.net.sent[pos[i]:]
                pos[i] = len(src.net.sent)
                for _, obj in rows:
                    if obj.get("t") in ("plaza_pub", "plaza_pub_res") and not self.dropped:
                        dst.on_app(src.keys.id, self.tamper(obj) if src is self.remote else obj)
            await asyncio.sleep(0.005)

    def tamper(self, obj):
        return obj

    def flow(self, name, key):
        data, m = bundle.build(fx.make_workflow(self.work / f"peer-{name}-{next(self.k)}", name=name,
                               files={"params.schema.json": '{"type":"object","properties":{}}', "README.md": "# Synthetic\n",
                                      "scaffold/AGENTS.md": "# Synthetic package\n"},
                               params_schema="params.schema.json", roles=[], automations=[], entry="scaffold/AGENTS.md",
                               requires={"harness": ["codex"]}, install={"post_install": [], "verify": None},
                               permissions={"tools": ["WebFetch"]}))
        self.srv.add(data, detail_over=signed(key, data, m))

    async def request(self, name):
        before = len(self.cards())
        proc = await asyncio.create_subprocess_exec(sys.executable, "-m", "agentj.cli", "plaza", "request", name, "--harness",
                                                    "codex", "--workspace", str(self.e.home / "installed"), env=self.env,
                                                    stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.PIPE)
        answered = False
        for _ in range(2000):
            cards = self.cards()[before:]
            if cards and not answered:
                answered = True
                await self.host._app(self.session, self.phone.answer(cards[-1], False))
            if proc.returncode is not None:
                break
            await asyncio.sleep(0.01)
        out, err = await asyncio.wait_for(proc.communicate(), 20)
        return proc.returncode, out.decode() + err.decode(), self.cards()[before:]

    def there(self, name):
        return (self.e.home / "installed" / name / "AGENTS.md").is_file()

    async def test_same_owner_host_package_installs_without_a_card(self):
        self.flow("peer-flow", self.remote.st.signing_key())
        rc, out, cards = await self.request("peer-flow")
        self.assertEqual(rc, 0, out)
        self.assertEqual(cards, [])
        self.assertIn("需要时再给主人的遥控器发一张确认卡", out)          # QA r1: the first line no longer promises a card
        self.assertNotIn("再给主人的遥控器发一张确认卡 /", out)
        # QA r1 / security r1 note 6: a peer that proved another key is not waited for again (stranger → card at once)
        self.flow("their-flow", Ed25519PrivateKey.generate())
        self.dropped = True
        with mock.patch.object(same_owner, "PUB_WAIT", 30):
            t0 = time.monotonic()
            rc, out, cards = await self.request("their-flow")
        self.assertEqual((rc, len(cards)), (market.EXIT_PERMISSION, 1), out)
        self.assertLess(time.monotonic() - t0, 20)
        self.assertTrue(self.there("peer-flow"))
        rec = next(r for r in market.read_installed(self.st) if r["name"] == "peer-flow")
        self.assertEqual(rec["own_publisher"]["host"], self.remote.keys.id)

    async def test_stranger_package_still_asks(self):
        self.flow("their-flow", Ed25519PrivateKey.generate())
        rc, out, cards = await self.request("their-flow")
        self.assertEqual(rc, market.EXIT_PERMISSION, out)
        self.assertEqual(len(cards), 1)
        self.assertFalse(self.there("their-flow"))

    async def test_revoked_or_silent_peer_keeps_the_card(self):
        self.flow("peer-flow", self.remote.st.signing_key())
        self.dropped = True
        with mock.patch.object(same_owner, "PUB_WAIT", 0.3):
            rc, out, cards = await self.request("peer-flow")
        self.assertEqual((rc, len(cards)), (market.EXIT_PERMISSION, 1), out)
        self.dropped = False
        self.source.same_owner.consent(self.remote.keys.id, False)
        self.assertFalse(await self.source.same_owner.plaza_publisher(plaza_trust.fingerprint(self.remote.st.signing_pub())))
        self.assertFalse(self.there("peer-flow"))

    async def test_peer_vouching_for_a_key_it_does_not_hold_is_not_trusted(self):
        stranger = Ed25519PrivateKey.generate()
        self.flow("their-flow", stranger)
        pub = stranger.public_key().public_bytes_raw()
        self.tamper = lambda obj: {**obj, "pub": wire.b64u(pub)} if obj.get("t") == "plaza_pub_res" else obj
        rc, out, cards = await self.request("their-flow")
        self.assertEqual((rc, len(cards)), (market.EXIT_PERMISSION, 1), out)
        self.assertFalse(self.there("their-flow"))


if __name__ == "__main__":
    unittest.main()
