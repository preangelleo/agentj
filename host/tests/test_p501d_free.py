"""P501d: discovery is not qualification; free avatars stay visibly unavailable."""
import _hermetic
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock, patch
from agentj import channel_avatar, channel_free, channel_plans

MODEL = 'opencode/fixture-free'

class FreeAvailability(unittest.TestCase):
    def test_fresh_catalogue_remains_visible_but_not_selectable(self):
        detected={'harnesses':[{'name':'opencode','installed':True,'supported':True,'logged_in':False}]}
        with patch('agentj.harness.detect',return_value=detected), patch.object(channel_plans.profiles,'listing',return_value=[]), \
             patch('agentj.binaries.resolve',return_value={'path':'fixture'}), \
             patch.object(channel_free,'catalogue',return_value=([MODEL],b'{}')):
            rows=channel_plans.inventory()
        self.assertEqual(len(rows),1)
        row=rows[0]
        self.assertEqual(row['id'],'free')
        self.assertEqual(row['models'],[MODEL])
        self.assertFalse(row['selectable'])
        self.assertEqual(row['why'],'free_temporarily_unavailable')
        self.assertIn('暂不可用',row['label']['zh'])
        self.assertIn('unavailable',row['label']['en'])

    def test_direct_free_aliases_cannot_bypass_unavailable_state(self):
        for wanted in ('free','免费'):
            with self.subTest(wanted=wanted), self.assertRaisesRegex(ValueError,'free_temporarily_unavailable'):
                channel_avatar.choose(wanted,{},['opencode'],free_model=MODEL)

class FreeBoundaries(unittest.IsolatedAsyncioTestCase):
    async def test_select_discovers_but_never_prompts_or_changes_saved_plan(self):
        from agentj.external_channels import ExternalChannels
        channel=object.__new__(ExternalChannels)
        main={'kind':'codex'}
        saved={'avatar':{'config':{'kind':'claude'}},'sessions':{'old':'session'}}
        channel.h=NS(agent_cfg=main,lang='zh',agent=NS(cur_send=NS(source={'kind':'phone','role':'owner'})))
        channel.store=NS(data=saved,save=MagicMock())
        channel.sessions=NS(stop_all=AsyncMock()); channel.approval=AsyncMock(return_value=True)
        with patch.object(channel_plans,'inventory',return_value=[]), patch('agentj.binaries.resolve',return_value={'path':'fixture'}), \
             patch.object(channel_free,'catalogue',return_value=([MODEL],b'{}')), \
             patch('agentj.external_channels.openrouter_bound',return_value=False):
            for wanted in ('free','免费'):
                result=await channel.select({'id':wanted})
                self.assertFalse(result['ok'])
                self.assertEqual(result['why'],'free_temporarily_unavailable')
                self.assertFalse(result['selectable'])
                self.assertEqual(result['models'],[MODEL])
                self.assertIn('暂不可用',result['label']['zh'])
        channel.approval.assert_not_awaited(); channel.sessions.stop_all.assert_not_awaited()
        channel.store.save.assert_not_called()
        self.assertEqual(saved['avatar']['config'],{'kind':'claude'})
        self.assertEqual(saved['sessions'],{'old':'session'})
        self.assertEqual(main,{'kind':'codex'})

    async def test_native_entry_is_disabled_before_any_environment_or_catalogue_read(self):
        sessions=NS()
        with patch.object(channel_free,'catalogue') as catalogue, patch('asyncio.create_subprocess_exec',new_callable=AsyncMock) as spawn:
            result=await channel_free.NativeFree(sessions).turn({}, {}, 'hello')
        self.assertEqual(result.error,'free_temporarily_unavailable')
        catalogue.assert_not_called(); spawn.assert_not_awaited()
