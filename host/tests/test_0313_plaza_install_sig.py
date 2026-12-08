"""0313 plaza-install-sig (Jarvis dispatch 2026-12-07): the owner signs the plaza card once and the package installs.

M1 2026-12-07 17:50 / 17:52 JST: the owner signed both `agentj plaza` cards on the paired phone (approvals.log: device,
sign_pub, sig, approval_v 2), yet the install logged `permission_no_signature`. The signature was fine; the CLI caller was
not admitted as the owner's session (`application_ingress.allowed` False, the same minute's `plaza request` said
`application_ingress_unverified`). Cause: OpenCode >= 2.3 runs every shell command under ONE persistent PTY daemon
(`opencode-pty daemon`, a direct child of `opencode serve`). It was started at 15:04:04 by the first command of a
same-owner device task (a non-owner span, 15:03:10-15:07:58), so every later owner command was "guest-born" until the
Agent restarted. The card path then raised a card it would refuse after the signature and reported `no_signature`.

Covered here: (1) owner_local / task frames do not hold the harness PTY daemon's own birth against a caller below it, only
when its executable is OpenCode's own PTY binary, and nothing else changes (other harness, another executable or a
same-named copy elsewhere, a prctl-renamed process, a guest-born hop below it, the caller itself, not a direct child);
(2) no plaza card goes out when the request could not count, with the existing words for it; (3) a signed allow whose
asking session lapsed says `authority_changed`, not `no_signature`. Fake process rows (no real processes); fake HOME via
the market fixtures (_hermetic); no network.
"""
import _hermetic  # noqa: F401,I001
import asyncio
import atexit
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace as NS
from unittest import mock

import test_plaza_install_card as base
from agentj import application_ingress, busy, humane, market, plaza_perms
from agentj.core import process_evidence

ME = os.getpid()
CACHE = os.path.realpath(tempfile.mkdtemp(prefix='aj0313-cache-'))
atexit.register(shutil.rmtree, CACHE, True)
LINUX = sys.platform.startswith('linux')
ANCHOR, DAEMON, SHELL, CLI = 501, 502, 503, 504


class HarnessPtyHop(unittest.TestCase):
    """Rows as process_evidence.row returns them: (parent, start seconds, token). Guest span [99, 110]."""

    def setUp(self):
        self.rows = {ME: (1, 10.0, 'serve'), ANCHOR: (ME, 50.0, 'a'), DAEMON: (ANCHOR, 100.0, 'd'),
                     SHELL: (DAEMON, 120.0, 's'), CLI: (SHELL, 120.5, 'c')}
        self.pty = os.path.join(CACHE, 'opencode', 'bin', 'opencode-pty', '0.5.2-synthetic', 'opencode-pty')
        self.names = {DAEMON: self.pty, SHELL: '/bin/zsh', CLI: '/usr/bin/python3'}
        self.host = NS(busy=busy.Board(None), hist=NS(epoch=3), _nonowner_spans=[[99.0, 110.0]], _nonowner_floor=10.0)
        self.agent = NS(kind='opencode', cfg={}, session=None, owner=True, cur_send=None,
                        proc=NS(pid=ANCHOR, returncode=None), busy_scope=lambda: 'opencode-main')
        for p in (mock.patch.object(process_evidence, 'row', side_effect=lambda pid: self.rows.get(pid)),
                  mock.patch.object(process_evidence, 'exe', side_effect=lambda pid: self.names.get(pid), create=True),
                  mock.patch.dict(os.environ, {'XDG_CACHE_HOME': CACHE}),
                  mock.patch.object(application_ingress.sys, 'platform', 'linux'),
                  # who is speaking is decided elsewhere (provenance; unchanged): an owner turn unless a test says otherwise
                  mock.patch.object(application_ingress, '_owner_turn', side_effect=lambda agent: agent.owner)):
            p.start()
            self.addCleanup(p.stop)

    def owner_local(self, pid=CLI):
        return application_ingress._owner_tree(self.host, pid, self.agent)

    def test_owner_command_under_a_guest_born_pty_daemon_is_the_owner(self):
        self.assertTrue(application_ingress._guest_born(self.host, self.rows[DAEMON][1]), 'M1: the daemon is guest-born')
        self.assertTrue(self.owner_local())

    def test_owner_born_daemon_unchanged(self):
        self.rows[DAEMON] = (ANCHOR, 60.0, 'd')
        self.assertTrue(self.owner_local())

    def test_other_harness_or_other_name_still_refused(self):
        self.agent.kind = 'codex'
        self.assertFalse(self.owner_local())
        self.agent.kind = 'opencode'
        for other in ('/bin/bash', os.path.join(CACHE, 'elsewhere', 'opencode-pty', 'v', 'opencode-pty'),
                      os.path.join(CACHE, 'opencode', 'bin', 'opencode-pty', 'opencode-pty'), None):
            self.names[DAEMON] = other                     # another program, a same-named copy elsewhere, a shallow path
            self.assertFalse(self.owner_local(), other)

    def test_guest_born_hop_below_the_daemon_still_refused(self):
        self.rows[SHELL] = (DAEMON, 105.0, 's')            # a guest turn's shell left running under the daemon
        self.assertFalse(self.owner_local())

    def test_the_daemon_itself_is_never_the_admitted_caller(self):
        self.assertFalse(self.owner_local(DAEMON))

    def test_daemon_must_be_a_direct_child_of_the_anchor(self):
        self.rows[600] = (ANCHOR, 100.0, 'x')
        self.rows[DAEMON] = (600, 100.5, 'd')
        self.assertFalse(self.owner_local())

    def test_non_owner_turn_still_refused(self):
        self.agent.owner = False
        self.assertFalse(self.owner_local())

    def test_same_owner_task_frame_accepts_its_command_under_an_older_daemon(self):
        send = object()
        self.agent.cur_send = send
        born = 115.0                                        # the task began after the daemon (any earlier turn) started
        with mock.patch.object(application_ingress, '_live_same_owner_task', return_value=True), \
                mock.patch.object(application_ingress, '_sandboxed', return_value=False):
            self.host._application_task_birth = (self.agent, send, application_ingress._session_binding(self.host, self.agent),
                                                 born)
            self.assertTrue(application_ingress._task_tree(self.host, CLI, self.agent))
            self.rows[SHELL] = (DAEMON, 112.0, 's')        # a shell older than this task: still refused
            self.assertFalse(application_ingress._task_tree(self.host, CLI, self.agent))
            self.rows[SHELL] = (DAEMON, 120.0, 's')
            self.names[DAEMON] = '/bin/sh'
            self.assertFalse(application_ingress._task_tree(self.host, CLI, self.agent))


@unittest.skipUnless(LINUX, 'real /proc processes (the macOS read is proc_pidpath, checked on the M1 trial)')
class RealProcesses(unittest.TestCase):
    """Security review condition (12-07): the evidence is the executable path, never the self-settable name."""

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix='aj0313-real-', dir=CACHE)
        self.agent = NS(kind='opencode')
        patch = mock.patch.dict(os.environ, {'XDG_CACHE_HOME': self.root})
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(shutil.rmtree, self.root, True)

    def spawn(self, argv):
        child = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        deadline = time.time() + 5
        while process_evidence.row(child.pid) is None and time.time() < deadline:
            time.sleep(0.01)
        return child

    def hop(self, pid):
        return application_ingress._harness_pty_hop(self.agent, -1, pid, process_evidence.row(pid), os.getpid())

    def binary(self, *parts):
        path = os.path.join(self.root, *parts)
        os.makedirs(os.path.dirname(path))
        shutil.copy2(shutil.which('sleep'), path)
        return path

    def test_prctl_renamed_child_is_refused(self):
        code = ("import ctypes, sys, time; ctypes.CDLL(None).prctl(15, b'opencode-pty', 0, 0, 0); "
                "print(open('/proc/self/comm').read().strip(), flush=True); time.sleep(60)")
        child = subprocess.Popen([sys.executable, '-c', code], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True)
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        self.assertEqual(child.stdout.readline().strip(), 'opencode-pty', 'the name really is spoofed')
        self.assertEqual(process_evidence.exe(child.pid), os.path.realpath(sys.executable))
        self.assertFalse(self.hop(child.pid))

    def test_same_named_copy_elsewhere_is_refused(self):
        path = self.binary('elsewhere', 'bin', 'opencode-pty', 'v1', 'opencode-pty')
        child = self.spawn([path, '60'])
        self.assertEqual(process_evidence.exe(child.pid), os.path.realpath(path))
        self.assertFalse(self.hop(child.pid))

    def test_opencode_own_pty_binary_is_the_daemon_hop(self):
        path = self.binary('opencode', 'bin', 'opencode-pty', '0.5.2-synthetic', 'opencode-pty')
        child = self.spawn([path, '60'])
        self.assertTrue(self.hop(child.pid))
        self.assertFalse(application_ingress._harness_pty_hop(NS(kind='codex'), -1, child.pid,
                                                              process_evidence.row(child.pid), os.getpid()))
        self.assertFalse(application_ingress._harness_pty_hop(self.agent, child.pid, child.pid,
                                                              process_evidence.row(child.pid), os.getpid()), 'never the caller')


class PlazaCard(base.CardFixture):
    """The CLI's `plaza_perm` request through serve_card, a real Host.ask and a signed synthetic phone."""
    INGRESS = "owner"

    def setUp(self):
        super().setUp()
        self.live = {"on": True}

    def req(self):
        return {"cmd": "plaza_perm", "name": "workflow-slim", "version": "1.0.0", "sha256": "c" * 64,
                "items": [{"kind": "tool", "name": "Bash"}, {"kind": "exec", "name": "Bash"}], "under": False}

    async def framed(self, handler, req, *args, **kw):
        if self.INGRESS is None:
            return await handler(self.host, req, *args, **kw)
        writer = mock.Mock()
        writer.is_closing.return_value = False
        with application_ingress._enter(self.host, writer, {}, lambda: self.live["on"], "owner_local"):
            return await handler(self.host, req, *args, **kw)

    def run_card(self, before_answer=None):
        async def go():
            task = asyncio.create_task(self.framed(plaza_perms.serve_card, self.req()))
            for _ in range(200):
                await asyncio.sleep(0.002)
                if self.cards() or task.done():
                    break
            if self.cards() and not task.done():
                if before_answer:
                    before_answer()
                await self.host._app(self.s, self.phone.answer(self.cards()[-1], True))
            return await asyncio.wait_for(task, 2)
        self.host.ask_ttl = 1.0
        return asyncio.run(go())

    def test_signed_allow_counts_in_the_owner_frame(self):
        res = self.run_card()
        self.assertEqual(len(self.cards()), 1)
        self.assertIs(res["ok"], True, res)
        self.assertEqual(res["device"], self.phone.did)

    def test_no_card_when_the_request_could_not_count(self):
        self.INGRESS = None                                  # no live ingress frame: the M1 caller
        res = self.run_card()
        self.assertEqual(self.cards(), [], "no card the host would refuse after the owner signs")
        self.assertEqual(res, {"ok": False, "why": "application_ingress_unverified"})

    def test_signed_allow_after_the_session_lapsed_says_so(self):
        res = self.run_card(before_answer=lambda: self.live.update(on=False))
        self.assertEqual(len(self.cards()), 1)
        self.assertEqual(res, {"ok": False, "why": "authority_changed"}, "never 'no_signature' for a signed allow")

    def test_cli_words_for_both_refusals(self):
        for why in ("application_ingress_unverified", "authority_changed"):
            text = market._perm_refusal("workflow-slim", {"ok": False, "why": why})
            self.assertEqual(text, humane.template("plaza.install." + why, "zh") + " / "
                             + humane.template("plaza.install." + why, "en"))
            self.assertNotIn("权限确认没完成", text)
        self.assertIn("「重启 Agent」", humane.template("plaza.install.application_ingress_unverified", "zh"))


if __name__ == "__main__":
    unittest.main()
