"""0225: actual Host signed decision reaches Shared; all tools and state isolated."""
import _hermetic
import asyncio
import pathlib
import subprocess
import tempfile
import unittest
from unittest import mock
from agentj import shared, approval_jev, provenance
from test_l1 import _state, _review_owner_host, _ready, Phone


class ApprovedDelivery(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        # Preferences are per fixture: another test's working root is not initial setup.
        from tempfile import TemporaryDirectory as _ConfigDirectory
        from unittest.mock import patch as _config_patch
        self._config_tmp = _ConfigDirectory(prefix='aj-0300-config-')
        self.addCleanup(self._config_tmp.cleanup)
        _config_env = _config_patch.dict('os.environ', {'XDG_CONFIG_HOME': self._config_tmp.name})
        _config_env.start()
        self.addCleanup(_config_env.stop)
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name); work = self.root / 'work'; work.mkdir()
        st = _state(self.tmp.name); st.set_agent_config('claude', str(work))
        self.sent = []; self.h = _review_owner_host(st, self.sent); self.h.ask_ttl = 5
        self.h.emit = lambda *a, **kw: None
        self.a = shared.SharedClaudeAgent(self.h, {'kind':'claude','dir':str(work),'_workflow_ceo':True,'high_risk_warnings':True})
        self.a.session = {'sessionId':'delivery-owner'}; self.a.native_source = provenance.terminal(); self.h.agent = self.a
        self.ph = Phone(st, with_passkey=True); self.s = _ready(self.h, self.ph)
        patch = mock.patch.object(approval_jev, 'available', return_value=False, create=True); patch.start(); self.addCleanup(patch.stop)
        self.addAsyncCleanup(self.cleanup_tasks)

    async def cleanup_tasks(self):
        tasks = list(getattr(self.h, '_bg_tasks', ()))   # Host._bg creates the set lazily; zero-card runs never call it
        for task in tasks: task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def phase(self, event, allow):
        """One hook phase; a card it opens (PreToolUse UV gate or PermissionRequest) is answered on the paired phone."""
        before = len(self.sent); task = asyncio.create_task(self.a.hook_event(event))
        for _ in range(500):
            cards = [m for _, m in self.sent[before:] if m.get('t') == 'ask']
            if cards or task.done(): break
            await asyncio.sleep(.005)
        if cards:
            await self.h._app(self.s, self.ph.answer(cards[-1], allow))
        return await task, len(cards)

    async def request(self, inp, allow=True, tool='Bash'):
        event = {'session_id':'delivery-owner','tool_name':tool,'tool_input':inp,'tool_use_id':'delivery-call'}
        pre, early = await self.phase(dict(event, hook_event_name='PreToolUse'), allow)
        self.pre_cards = early
        hso = pre.get('hookSpecificOutput') or {}
        if hso.get('permissionDecision') == 'deny':      # Claude Code stops here: no PermissionRequest follows
            return {'behavior':'deny','message':hso.get('permissionDecisionReason','')}, early
        out, late = await self.phase(dict(event, hook_event_name='PermissionRequest'), allow)
        return out['hookSpecificOutput']['decision'], early + late

    async def test_approved_service_and_literal_output_reaches_native_execution(self):
        # ADR-0307-offlist: an off-list command in an owner turn (owner_terminal here) is allowed at once, zero cards.
        command = 'systemctl --user start qa-never-executed.service; printf ready'
        decision, cards = await self.request({'command':command})
        self.assertEqual(cards, 0); self.assertEqual(decision['behavior'], 'allow')
        self.assertNotIn('updatedInput', decision)   # the harness runs the unchanged input
        self.assertFalse(self.a.risk_denied)
        # Native shell executes the unchanged approved input; its private CLI fixture
        # replaces only systemctl and cannot touch any actual service or owner HOME.
        bindir = self.root / 'bin'; bindir.mkdir(); ctl = bindir / 'systemctl'
        ctl.write_text('#!/bin/sh\nexit 0\n'); ctl.chmod(0o700)
        result = subprocess.run(['/bin/sh','-c',command], env={'PATH':str(bindir),'HOME':str(self.root)}, capture_output=True, text=True)
        self.assertEqual((result.returncode,result.stdout), (0,'ready'))
        follow, _ = await self.request({'file_path':str(pathlib.Path.home()/'.config/systemd/user/qa-never-written.service'),'content':'[Service]\nExecStart=/usr/bin/true\n'}, tool='Write')
        self.assertEqual(follow['behavior'],'allow')
        # 0.33.0 zero-intercept tunnel: a write to Agent J's own state file is no longer a listed (UV) card either.
        state, cards = await self.request({'file_path':str(self.h.st.root / 'devices.json'),'content':'{}'}, True, tool='Write')
        self.assertEqual((self.pre_cards, cards, state['behavior']), (0, 0, 'allow'))

    async def test_timer_list_filter_is_not_secret_output(self):
        decision, _ = await self.request({'command':"systemctl --user daemon-reload; systemctl --user list-timers --all --no-pager | grep -E 'qa-never'"})
        self.assertEqual(decision['behavior'],'allow'); self.assertFalse(self.a.risk_denied)
