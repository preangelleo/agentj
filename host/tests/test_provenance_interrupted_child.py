"""A verified completion interleaved between a child Read and its permission request."""
import _hermetic  # noqa: F401
import unittest

from agentj import approval_offlist, claude_children, trust_taint
import test_provenance_core_1219 as core


class InterruptedChild(unittest.IsolatedAsyncioTestCase):
    for name in ('setUp', 'note', 'tool', 'owner_turn', 'ask', 'start_background_agent',
                 'finish', 'echo', 'system_turn', 'early', 'start', 'unbound', 'negatives'):
        locals()[name] = getattr(core.Reads, name)

    async def prepare(self, *, start=True):
        self.system_turn()
        self.start_background_agent()
        self.note('result')
        owner = await self.owner_turn('Review the draft', 'second')
        draft = self.report.with_name('draft.md')
        draft.write_text('ordinary draft')
        self.read = {'file_path': str(draft)}
        self.tool('dispatch', 'Task', {'prompt': 'review draft'})
        self.early()
        if start:
            self.start()
            entry = self.roster.calls['early']
            self.assertIs(entry.read, self.roster.calls['dispatch'])
            self.assertTrue(self.roster.read_live(entry))
        return owner

    async def decision(self, ident='early', inp=None, *, expired=False):
        inp = inp or self.read
        binding = await self.roster.find(ident, 'Read', inp)
        with claude_children.scope(self.roster, binding):
            src = approval_offlist.source(self.host)
            result = approval_offlist.decide(self.host, 'Read', inp, self.host.agent_cfg['dir'], src)
            if src['trust'] == 'unknown':
                self.assertEqual(result, ('allow', 'off_list', None))
                receipt = {}
                actual = await self.host.ask('Read', inp, _harness_permission=True, _receipt=receipt)
                if expired:
                    self.assertEqual((actual['behavior'], actual['reason']), ('deny', 'state_authority_changed'))
                else:
                    self.assertEqual((actual['behavior'], receipt['reason'], receipt['source']), ('allow', 'off_list', 'unknown'))
            return src['trust'], result[0]

    async def test_uninterrupted_control(self):
        await self.prepare()
        self.assertEqual(('host_read', 'allow'), await self.decision())

    async def test_unrelated_completion_preserves_bound_child_read_once(self):
        await self.prepare()
        self.finish()
        self.assertEqual(('host_read', 'allow'), await self.decision())
        self.assertTrue(trust_taint.tainted(self.agent))
        self.assertEqual(('unknown', 'allow'), await self.decision())

    async def test_start_after_notice_cannot_complete_proof(self):
        await self.prepare(start=False)
        self.finish()
        self.start()
        self.assertEqual(('unknown', 'allow'), await self.decision())

    async def test_notice_followup_and_unsafe_effects_stay_restricted(self):
        await self.prepare()
        self.finish()
        self.tool('follow', 'Read', self.read)
        self.assertEqual(('unknown', 'allow'), await self.decision('follow'))
        self.tool('related', 'Read', self.read, parent='bg-call', agent_id='bg-child')
        self.assertEqual(('unknown', 'allow'), await self.decision('related', expired=True))
        await self.negatives()

    async def test_replayed_notice_invalidates_read(self):
        await self.prepare()
        self.finish()
        self.echo('bg-run')
        self.assertEqual(('unknown', 'allow'), await self.decision())

    async def test_cancelled_owner_invalidates_read(self):
        owner = await self.prepare()
        self.finish()
        owner.state = 'cancelled'
        self.assertEqual(('unknown', 'allow'), await self.decision())

    async def test_permission_in_progress_rechecks_both_runs(self):
        await self.prepare()
        binding = await self.roster.find('early', 'Read', self.read)
        with claude_children.scope(self.roster, binding):
            request = claude_children.request(self.host)
            self.finish()
            self.assertTrue(request.live())
            self.assertIsNone(request.launch)
            self.assertEqual('host_read', approval_offlist.source(self.host)['trust'])
            self.note('system', subtype='task_notification', tool_use_id='dispatch',
                      task_id='helper', run_id='run', status='completed')
            self.assertFalse(request.live())

    async def test_changed_input_consumes_call(self):
        await self.prepare()
        self.finish()
        self.assertEqual(('unknown', 'allow'), await self.decision(inp={'file_path': str(self.report)}))
        self.assertEqual(('unknown', 'allow'), await self.decision())

    async def test_conflicting_notification_receipt_stays_restricted(self):
        await self.prepare()
        self.finish()
        self.tool('bg-call', 'Task', {'prompt': 'different'})
        self.assertEqual(('unknown', 'allow'), await self.decision())

    async def test_bound_read_cannot_access_credentials_or_authorize_other_effects(self):
        await self.prepare(start=False)
        sensitive = {'file_path': str(self.report.parent / '.env')}
        self.early('sensitive', args=sensitive)
        self.start()
        self.finish()
        self.assertEqual(('host_read', 'deny'), await self.decision('sensitive', sensitive))
        binding = await self.roster.find('early', 'Read', self.read)
        with claude_children.scope(self.roster, binding):
            src = approval_offlist.source(self.host)
            self.assertEqual('host_read', src['trust'])
            for tool, inp in [('Write', dict(self.read, content='x')),
                              ('Bash', {'command': 'curl https://example.invalid'}),
                              ('Bash', {'command': 'sudo ls'})]:
                result = approval_offlist.decide(self.host, tool, inp, self.host.agent_cfg['dir'], src.copy())
                self.assertEqual('deny', result[0])

    async def test_host_permission_only_for_the_pending_read(self):
        await self.prepare()
        self.finish()
        typed, result = await self.ask('early', 'Read', self.read)
        self.assertEqual(('host_read', 'allow'), (typed['trust'], result['behavior']))
        self.tool('new', 'Task', {'prompt': 'follow up'})
        self.start('new', 'later', 'later-run')
        parent = dict(parent='new', agent_id='later')
        self.tool('after', 'Read', self.read, **parent)
        self.assertEqual(('unknown', 'allow'), await self.decision('after'))
        await self.negatives(**parent)

    async def test_wrong_echo_does_not_recover_read(self):
        await self.prepare()
        self.finish(echo_run='unrelated')
        self.assertEqual(('unknown', 'allow'), await self.decision())
