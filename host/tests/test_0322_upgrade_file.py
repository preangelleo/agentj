"""Shared Claude: a fresh serve must still wait for an ID-less permission hook's late native record."""
import _hermetic  # noqa: F401
import unittest
from unittest.mock import patch

import test_p0268a2_file_card as old


class UpgradeFile(unittest.IsolatedAsyncioTestCase):
    SID = old.RestartedServeOldSharedSession.SID
    asyncSetUp = old.RestartedServeOldSharedSession.asyncSetUp
    owner_call = old.RestartedServeOldSharedSession.owner_call

    async def run_call(self, source, flush=.35, prompt=True, *, change="", before_record="", after_cli=""):
        # Reuse the released real socket/CLI fixture. PreToolUse knows the native
        # call ID. PermissionRequest can omit it. PostToolUse has it again.
        before = """emit('SessionStart', {'session_id':event['session_id'],'source':%r,'cwd':wd})
""" % source
        pre = """pre=emit('PreToolUse',event)
assert pre['hookSpecificOutput']['permissionDecision']=='ask'
permission=dict(event)
permission.pop('tool_use_id')
%s
p=run('PermissionRequest')""" % change
        harness = (old.HARNESS.replace("if prompt!='-':", before + "if prompt!='-':")
                   .replace("p=run('PermissionRequest')", pre)
                   .replace("dict(event,hook_event_name='PermissionRequest')",
                            "dict(permission,hook_event_name='PermissionRequest')"))
        harness = harness.replace("    time.sleep(float(flush))", "    time.sleep(float(flush))\n    " + before_record)
        harness = harness.replace("    print(json.dumps(emit('PostToolUse'", "    " + after_cli + "\n    print(json.dumps(emit('PostToolUse'")
        from test_l1 import _ready
        from agentj.browser_login import RequestPhone
        remote = _ready(self.host, self.phone)
        remote.sign_pub = self.st.sign_key(self.phone.did)
        self.send.phone_binding = RequestPhone.from_session(self.host, remote)
        self.assertIsNotNone(self.send.phone_binding)
        self.cards = []
        self.host.agent_notice = lambda text, **kw: self.cards.append((text, kw.get('card')))
        with patch.object(old, 'HARNESS', harness):
            return (await self.owner_call(flush, prompt))[0]

    async def test_old_session_first_phone_turn_after_serve_upgrade(self):
        answer = await self.run_call('startup')
        self.assertEqual(answer['behavior'], 'allow', answer)
        self.assertEqual(len(self.page['media']), 1)

    async def test_resume_same_history(self):
        answer = await self.run_call('resume')
        self.assertEqual(answer['behavior'], 'allow', answer)
        self.assertEqual(len(self.page['media']), 1)

    async def test_compacted_long_history(self):
        with self.transcript.open('a') as f:
            f.write('{"type":"system","subtype":"compact_boundary"}\n' * 2000)
        answer = await self.run_call('compact')
        self.assertEqual(answer['behavior'], 'allow', answer)
        self.assertEqual(len(self.page['media']), 1)

    async def test_missing_owner_record_never_admits(self):
        answer = await self.run_call('resume', prompt=False)
        self.assertEqual(answer['behavior'], 'deny')
        self.assertFalse(self.page.get('media'))
        self.assertEqual([c for _, c in self.cards if c], [{'recovery': 'refresh_turn'}])

    async def test_missing_tool_record_offers_repair_without_clearing(self):
        answer = await self.run_call('resume', 'never')
        self.assertEqual(answer['behavior'], 'deny')
        self.assertNotIn('/clear', answer['message'])
        self.assertFalse(self.page.get('media'))
        self.assertEqual([c for _, c in self.cards if c], [{'recovery': 'refresh_turn'}])

    async def test_wrong_id_does_not_fall_back_to_input(self):
        answer = await self.run_call('resume', change="permission['tool_use_id']='different'")
        self.assertEqual(answer['behavior'], 'deny')
        self.assertFalse(self.page.get('media'))

    async def test_other_input_cannot_authorize(self):
        answer = await self.run_call('resume', change="permission['tool_input']={'command':command+' --label other'}")
        self.assertEqual(answer['behavior'], 'deny')
        self.assertFalse(self.page.get('media'))

    async def test_missing_stamp_no_card_or_replay_one_fixed_repair_notice(self):
        from agentj import provenance
        self.native.cur_send = self.send
        self.native.phone_turn = True
        self.native.pending_source = provenance.phone()
        notices = []
        self.host.agent_notice = lambda text, **kw: notices.append((text, kw))
        for _ in range(2):
            result = await self.host.elevate._secret_refused(None, 'turn_stamp_missing', 'turn_stamp_missing')
            self.assertEqual(result['result'], 'refused')
        self.assertFalse(self.host.elevate.cards)
        self.assertEqual(len(notices), 1)
        self.assertEqual(notices[0][1], {'card': {'recovery': 'refresh_turn'}})
        self.assertNotIn('/clear', notices[0][0])

    async def test_peer_during_idless_wait_prevents_admission(self):
        answer = await self.run_call('resume', before_record=
            "line({'type':'user','isMeta':True,'origin':{'kind':'peer'},'message':{'content':'foreign'}})")
        self.assertEqual(answer['behavior'], 'deny')
        self.assertFalse(self.page.get('media'))
        self.assertEqual([c for _, c in self.cards if c], [{'recovery': 'refresh_turn'}])

    async def test_ambiguous_idless_calls_never_choose_one(self):
        answer = await self.run_call('resume', before_record=
            "line({'type':'assistant','message':{'content':[{'type':'tool_use','id':'other','name':'Bash','input':event['tool_input']}]}})")
        self.assertEqual(answer['behavior'], 'deny')
        self.assertFalse(self.page.get('media'))
        self.assertEqual([c for _, c in self.cards if c], [{'recovery': 'refresh_turn'}])

    async def test_peer_after_cli_before_post_cancels_attachment(self):
        answer = await self.run_call('resume', after_cli=
            "emit('UserPromptSubmit', {'session_id':event['session_id'],'cwd':wd,'prompt':'foreign'})")
        self.assertEqual(answer['behavior'], 'allow')
        self.assertFalse(self.page.get('media'))

    async def test_turn_change_during_wait_never_notifies_new_send(self):
        from agentj.compose import Send
        from agentj import provenance
        async def change_send(*args):
            self.native.cur_send = Send(self.phone.did, 'next', self.page['id'], source=provenance.phone())
        with patch.object(self.native, '_await_native_call', change_send):
            answer = await self.run_call('resume')
        self.assertEqual(answer['behavior'], 'deny')
        self.assertFalse(self.cards)
        self.assertFalse(self.page.get('media'))

    async def test_turn_repair_wire_contract(self):
        from agentj.serve import Host
        self.host.agent_notice = Host.agent_notice.__get__(self.host)
        self.native.cur_send = self.send
        self.native.phone_turn = True
        await self.host.elevate._secret_refused(None, 'turn_stamp_missing', 'turn_stamp_missing')
        notice = self.host.hist.get(self.page['id'] + 1)
        self.assertIsNotNone(notice)
        self.assertEqual(notice['src'], {'k':'sys', 'text':'', 'name':'AgentJ'})
        self.assertEqual(notice['card'], {'recovery':'refresh_turn'})
        self.assertEqual(notice['end'], 'done')
