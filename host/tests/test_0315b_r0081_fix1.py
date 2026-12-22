"""R-0081 security review r1 (评审纠正): the owner channel is the bound local sender only, a restored registration stays dead,
queued sends follow the live registration, the card says what it binds. Real Ed25519 + WebAuthn proofs; the caller check
runs real processes through the real ctl_auth.refusal (cgroup files are a fixture)."""
import _hermetic  # noqa: F401,I001
import argparse
import os
import signal
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from agentj import approval_offlist, automation_grant, ctl_auth, fence, hook_service, provenance, uv_list
from _testtmp import TEST_TMP
from test_0315b_r0081_owner_channel import MAIN, SENDER, Base, cgroup, temp_home, unit_file, unit_props


class SenderBinding(Base):
    async def test_registration_binds_a_persistent_sender_unit(self):
        for bad in (None, "run-u77.service", "run-r3f.scope", "session-3.scope", "missing.service", "../x-chat-bot.service",
                    "x-chat-bot"):
            with self.subTest(sender=bad):
                res = await self.register(sender=bad)
                self.assertFalse(res["ok"], res)
                self.assertEqual(res.get("why"), "owner_sender")
        self.assertEqual(self.cards, [], "no card for a sender the host cannot bind")
        res = await self.register()
        self.assertTrue(res["ok"], res)
        self.assertIn(SENDER, self.cards[0], "the card names the bound sender")
        self.assertIn("改动或重启这个服务", self.cards[0], "the card states the residual risk")
        self.assertNotIn("e2e", self.cards[0].rsplit("\n", 2)[-2])
        await self.assert_owner_turn()

    async def test_forward_from_another_unit_or_session_is_not_the_owner(self):
        self.assertTrue((await self.register())["ok"])
        await self.assert_owner_turn()
        for unit in ("run-u77.service", "other.service", "app-tmux-12.scope"):      # (3: hook notices merge after that)
            with self.subTest(unit=unit):
                cgroup(self.proc, self.peer, unit)
                _, sends = await self.assert_external()
                self.assertTrue(sends and getattr(sends[-1], "hook_notice", None))
        (self.proc / str(self.peer) / "cgroup").unlink()
        await self.assert_external()
        cgroup(self.proc, self.peer, "other.service")
        unit_file("other.service")
        self.h["owner"]["sender"] = "other.service"            # the proof covers the sender: a rewritten one is dead
        await self.assert_external()

    async def test_macos_has_no_bindable_sender_yet(self):
        with patch.object(sys, "platform", "darwin"):
            res = await self.register()
        self.assertFalse(res["ok"])
        self.assertEqual(res.get("why"), "owner_sender_unsupported")
        self.assertEqual(self.cards, [])

    async def test_registered_secret_is_a_credential_path_and_hidden_in_the_fence(self):
        home = os.path.expanduser("~")
        secret = os.path.join(home, ".local/share/agentj-hooks", self.h["id"] + ".secret")
        self.assertTrue(os.path.isfile(secret), "Base.create wrote the default secret file (no --secret-out)")
        host = SimpleNamespace(st=self.host.st, hooks=self.svc)
        self.assertNotIn(secret, uv_list.credential_paths(host, env={"HOME": home}))
        self.assertTrue((await self.register())["ok"])
        self.assertIn(secret, uv_list.credential_paths(host, env={"HOME": home}))
        work = Path(self.host.st.root).parent / "work"
        work.mkdir(exist_ok=True)
        with patch.object(fence, "control_sockets", return_value=[]), patch.object(fence, "other_states", return_value=[]), \
                patch.object(fence, "ro_trees", return_value=[]), patch.object(fence, "shared_proc_allowed", return_value=False):
            argv = fence.bwrap_argv(self.host.st, str(work), home=home, runtime="", environ={**os.environ, "HOME": home})
        self.assertIn(["--ro-bind", "/dev/null", secret], [argv[i:i + 3] for i in range(len(argv) - 2)])


class Revocation(Base):
    async def test_off_or_change_then_restoring_the_old_hooks_file_does_not_revive_it(self):
        for how in ("off", "target"):
            with self.subTest(how=how):
                await self.asyncSetUp()
                self.assertTrue((await self.register())["ok"])
                await self.assert_owner_turn()
                path = self.svc.store.dir / "hooks.json"
                saved = path.read_bytes()
                if how == "off":
                    await self.register(on=False)
                else:
                    await self.svc.cli({"t": "update", "id": self.h["id"], "set": {"target": "owner"}})
                path.write_bytes(saved)                         # a backup restore / an Agent writing the old file back
                self.svc.store._doc = None
                self.h = self.svc.store.get(self.h["id"])
                self.assertTrue(self.h.get("owner"), "the old registration is back in hooks.json")
                await self.assert_external()

    async def test_proof_must_be_in_the_host_approvals_log(self):
        self.mode = "noledger"
        res = await self.register()
        self.assertFalse(res["ok"], "a proof the host never logged an answer for")
        self.mode = "ok"
        self.assertTrue((await self.register())["ok"])
        await self.assert_owner_turn()
        log = self.host.st.approvals_path
        log.write_text(log.read_text().replace(self.h["owner"]["proof"]["rid"], "rid-gone"))
        await self.assert_external()

    async def test_revoked_or_rotated_channel_queued_send_is_no_longer_the_owner(self):
        for how in ("off", "rotate"):
            with self.subTest(how=how):
                await self.asyncSetUp()
                self.assertTrue((await self.register())["ok"])
                await self.assert_owner_turn()
                queued = self.host.accepted[-1][0].provenance
                send = SimpleNamespace(source=queued)
                self.assertEqual(provenance.owner_channel(queued), "hook")
                if how == "off":
                    await self.register(on=False)
                else:
                    await self.svc.cli({"t": "rotate", "id": self.h["id"], "grace": 0})
                self.assertIsNone(provenance.owner_channel(queued))
                self.assertEqual(provenance.owner_turn_contract(src=queued), "external_untrusted")
                self.assertFalse(provenance.owner_intent(queued, send))
                self.assertNotEqual(approval_offlist._from_normalized(self.host, queued)["type"], "owner_channel")


class CardAndContext(Base):
    async def test_approval_v2_proof_registers_and_a_changed_envelope_does_not(self):
        self.mode = "v2"
        self.assertTrue((await self.register())["ok"])
        await self.assert_owner_turn()
        self.h["owner"]["proof"]["envelope"]["details"] += " "
        await self.assert_external()

    async def test_registration_refused_inside_an_approving_context(self):
        with patch.object(automation_grant, "context_refusal", return_value="goal"):
            res = await self.register()
        self.assertFalse(res["ok"])
        self.assertEqual(res.get("why"), "owner_turn")
        self.assertEqual(self.cards, [])

    async def test_approval_source_shows_the_hook_id_not_its_name(self):
        self.assertTrue((await self.register())["ok"])
        src, _ = await self.assert_owner_turn()
        label = approval_offlist._from_normalized(self.host, src)["label"]
        self.assertIn(self.h["id"][:8], label)
        self.assertNotIn("x-chat-inbox", label)


class RealCaller(unittest.TestCase):
    """No stub of _outside_agent / ctl_auth.refusal: real processes, real /proc ancestry and environment; a cgroup fixture."""

    def test_bound_unit_outside_every_agent_passes_transient_and_mismatch_do_not(self):
        peer = getattr(hook_service, "_owner_peer", None)
        self.assertIsNotNone(peer, "the forward caller is checked against the bound sender unit")
        tmp = tempfile.TemporaryDirectory(dir=TEST_TMP)
        self.addCleanup(tmp.cleanup)
        proc = Path(tmp.name) / "proc"
        temp_home(self)
        unit_file()
        env = {k: v for k, v in os.environ.items() if k not in ctl_auth.AGENT_ENV}
        out = subprocess.run(["sh", "-c", "sleep 60 >/dev/null 2>&1 & echo $!"], capture_output=True, text=True, env=env, check=True)
        orphan = int(out.stdout.strip())                       # reparented: not under this process (the "serve") any more
        self.addCleanup(lambda: os.kill(orphan, signal.SIGTERM) if os.path.exists(f"/proc/{orphan}") else None)
        child = subprocess.Popen(["sleep", "60"], env=env)     # under this process: a child of serve is an Agent
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        host = SimpleNamespace(_agent_pids=lambda: [])
        fds = []

        def live(pid):                                         # what on_client gets from SO_PEERPIDFD
            fds.append(os.pidfd_open(pid))
            return pid, fds[-1]
        self.addCleanup(lambda: [os.close(f) for f in fds])
        with patch.object(hook_service, "PROC", str(proc), create=True), \
                patch.object(hook_service, "_unit_show", lambda unit, run=None: unit_props(), create=True):
            cgroup(proc, MAIN, SENDER, ppid=1)
            cgroup(proc, orphan, SENDER)
            cgroup(proc, child.pid, SENDER)
            self.assertTrue(peer(host, live(orphan), SENDER))
            self.assertFalse(peer(host, live(child.pid), SENDER), "inside the serve / Agent tree")
            self.assertFalse(peer(host, live(orphan), "other.service"), "a different bound sender")
            cgroup(proc, orphan, "run-u77.service")
            self.assertFalse(peer(host, live(orphan), SENDER), "a transient unit is not the bound sender")
            self.assertFalse(peer(host, live(orphan), "run-u77.service"), "a transient unit is never bindable")
            cgroup(proc, orphan, "session-4.scope")
            self.assertFalse(peer(host, live(orphan), "session-4.scope"))
            self.assertFalse(peer(host, None, SENDER))


class Cli(unittest.TestCase):
    def test_owner_channel_on_takes_the_sender(self):
        p = argparse.ArgumentParser()
        hook_service.add_parser(p.add_subparsers(dest="cmd"))
        try:
            a = p.parse_args(["hook", "owner-channel", "x-chat-inbox", "on", "--sender", SENDER])
        except (SystemExit, argparse.ArgumentError) as e:
            self.fail("owner-channel NAME on --sender UNIT: %r" % e)
        self.assertEqual(a.sender, SENDER)


if __name__ == "__main__":
    unittest.main()
