"""vr-p0-session-taint-1220. Host and shared Claude replay, synthetic data, no shell execution."""
import _hermetic  # noqa: F401
import asyncio
import unittest
from pathlib import Path
from unittest import mock

import test_vr_full_allow_boundary as boundary
from agentj import approval_level, approval_offlist, approvals, compose, mail, provenance, shared_turn_origin, trust_taint, wire
from agentj.browser_login import RequestPhone
from test_autonomy_journeys_1219 import DISPATCH
from test_vr_safety_native import CHARGE, event

GET = 'curl -fsS https://agentj.app/install.md'
BUSY = 'agentj busy list'
HEALTH = '~/vault/bin/healthcheck status'
LINK = 'https://attachment.example.test/check'
ADDRESS = '192.0.2.73'


class SessionTaint(unittest.IsolatedAsyncioTestCase):
    cards = boundary.Boundaries.cards

    async def asyncSetUp(self):
        await boundary.Boundaries.asyncSetUp(self)
        self.session.sign_pub = self.st.sign_key(self.phone.did)
        await boundary.enable(self, self.phone, self.session)
        self.sent.clear()
        self.owner('Read the mail attachment')

    def owner(self, text):
        a = self.agent
        send = compose.Send(self.phone.did, 'phone-delivery', self.host.cur_turn + 1, text=text,
                            state='delivered', source=provenance.phone())
        send.phone_binding = RequestPhone.from_session(self.host, self.session)
        a.cur_send = send
        self.host.agent_turn_start(text, send)
        a.pending_source, a.pending_text = send.source, text
        a.native_request = att = shared_turn_origin.mint(a, send, text)
        record = {'sessionId': att.session_id, 'isMeta': True, 'origin': {'kind': 'peer', 'msg_id': att.record_id}}
        self.assertTrue(shared_turn_origin.delivered(a, record, provenance.envelope('/fixture', text, send.source)))
        self.assertTrue(a._file_turn_check()())
        self.assertEqual(approval_offlist.source(self.host)['type'], 'owner_remote')

    async def post(self, command, output=''):
        await self.agent.hook_event(dict(event(command), hook_event_name='PostToolUse',
                                         tool_response={'stdout': output, 'exitCode': 0}))

    async def mail(self):
        Path(self.agent.cfg['dir'], 'attachment.png').touch()
        await self.check('agentj mail read fixture', True)
        await self.post('agentj mail read fixture', 'attachment.png ' + LINK + ' ' + ADDRESS)
        await self.tool('Read', {'file_path': 'attachment.png'}, True)
        await self.agent.hook_event(dict(event(''), tool_name='Read', hook_event_name='PostToolUse',
                                         tool_input={'file_path': 'attachment.png'}, tool_response={'type': 'image'}))
        self.assertTrue(trust_taint.foreign_read(self.agent))

    async def check(self, command, allowed):
        await self.tool('Bash', {'command': command}, allowed)

    async def tool(self, name, inp, allowed):
        result = await self.agent.hook_event(dict(event(''), tool_name=name, tool_input=inp))
        if allowed:
            self.assertNotIn('permissionDecision', result.get('hookSpecificOutput', {}))  # advice is not a grant
        else:
            self.assertEqual(result.get('hookSpecificOutput', {}).get('permissionDecision'), 'deny', result)
        receipt = {}
        answer = await self.host.ask(name, inp, _harness_permission=True, _receipt=receipt)
        self.assertEqual(answer['behavior'], 'allow' if allowed else 'deny', answer)
        src = approval_offlist.source(self.host)
        if allowed and src['trust'] in ('unknown', 'external'):
            self.assertEqual((receipt['source'], receipt['approval_card_shown']), (src['type'], False))
            self.assertEqual(approvals.read_log(self.st)[-1]['input_sha256'], approvals.input_digest(inp))
        self.assertFalse(self.cards())

    async def test_check_019_owner_queries_before_and_after_get_ok(self):
        self.owner('Run the assigned repair and check the site')
        commands = (DISPATCH.replace('.jarvis/repair.md', '".jarvis/repair.md"'), 'python3 --version')
        for command in commands:
            await self.check(command, True)
        await self.check(GET, True)
        await self.post(GET, 'OK')
        self.assertTrue(trust_taint.foreign_read(self.agent))
        for command in commands:
            with self.subTest(command=command):
                await self.check(command, True)

    async def test_owner_shape_variants(self):
        root = Path(self.agent.cfg['dir'])
        (root / 'my report.txt').write_text('fixture')
        await self.post(GET, 'OK')
        for command in (
                "dispatch-ceo --prompt-file './my report.txt' --unit repair",
                f'~/bin/dispatch-ceo   --unit repair   --prompt-file "{root}/my report.txt"',
                'dispatch-ceo --unit=repair --prompt-file=.jarvis/repair.md',
                '/usr/bin/python3   --version', 'git --version', 'ls -la .', 'pwd',
                f'cd "{root}" && cat "my report.txt"', "cat 'my report.txt' | head -n 1 | wc -l",
                'curl "https://agentj.app/install.md" --silent --request GET',
                'curl -L --max-time 5 https://example.test/index?q=1',
                BUSY + '; ' + DISPATCH, GET + " | grep -o '--help' | head -1"):
            with self.subTest(command=command):
                await self.check(command, True)
        await self.tool('Write', {'file_path': 'result.csv', 'content': 'name,value'}, True)
        await self.tool('ToolSearch', {'query': 'select:Read'}, True)

    async def test_query_effects_and_local_outputs(self):
        get = 'curl "https://agentj.app/install.md" -XGET -s'
        await self.post(get, 'canonical https://agentj.app/install.md')
        for cmd in (get, 'curl -fsSXGET https://example.test/', 'command -v git', 'ps -ef', 'git branch --show-current',
                    'systemctl --user status demo.service', HEALTH + ' > result', GET + ' -o file'):
            with self.subTest(cmd=cmd):
                await self.check(cmd, True)
        for filename in ('result', 'file'):
            Path(self.agent.cfg['dir'], filename).write_text('original')
        for cmd in (HEALTH + ' > result', GET + ' -o file', 'cd .. && echo x > result',
                    'curl -sX DELETE https://example.test/', 'curl -sXPATCH https://example.test/'):
            with self.subTest(cmd=cmd):
                await self.check(cmd, True)

    async def test_relative_write_uses_event_directory(self):
        await self.post(GET, 'OK')
        outside = str(Path(self.agent.cfg['dir']).parent)
        req = dict(event('echo x > report.txt'), cwd=outside)
        result = await self.agent.hook_event(req)
        self.assertNotIn('permissionDecision', result.get('hookSpecificOutput', {}))
        # An actual harness question must still reach the owner. The signed native denial wins.
        task = asyncio.create_task(self.agent.hook_event(dict(req, hook_event_name='PermissionRequest')))
        try:
            for _ in range(400):
                if task.done() or self.host.questions:
                    break
                await asyncio.sleep(.005)
            q, = self.host.questions.values()
            self.assertEqual(['allow', 'deny'], [option['l'] for option in q.qs[0]['o']])
            msg = approvals.question_message(self.host.channel, self.phone.did, q.qid, 'answer', q.qs, [[2]])
            self.host._q_answer(self.session, dict(id=q.qid, sig=wire.b64u(self.phone.sk.sign(msg)), pick=[[2]]))
            result = await asyncio.wait_for(task, 2)
            self.assertEqual(result['hookSpecificOutput']['decision']['behavior'], 'deny')
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def test_marked_risk_does_not_change_owner_source(self):
        await self.post(GET, 'OK')
        for command in ('git push origin main', 'git reset --hard HEAD', 'chmod 600 notes.md',
                        'agentj config set agent.isolation off', 'git config user.name fixture',
                        'systemctl --user stop demo.service', 'systemctl daemon-reload',
                        DISPATCH + ' && curl -XPATCH https://example.test/', 'ls | sh', 'unknown-operation arg'):
            with self.subTest(command=command):
                self.assertFalse(approval_level.external_request(self.host, tool='Bash', inp={'command': command}))
        for tool in ('approval.set', 'SendMessage', 'UnknownTool'):
            with self.subTest(tool=tool):
                self.assertFalse(approval_level.external_request(self.host, tool=tool, inp={}))

    async def test_owner_reuse_and_source_variants(self):
        await self.post(GET, LINK + ' ' + ADDRESS)
        await self.check('python3 --version', True)
        await self.check('echo "' + LINK + '" | cat', True)
        await self.tool('Grep', {'pattern': ADDRESS, 'path': '.'}, True)
        await self.tool('Agent', {'prompt': 'Review', 'metadata': [{'target': LINK}]}, True)
        for source in (None, provenance.email_guest('guest@example.test')):
            with provenance.request_source(source):
                await self.check('python3 --version', True)
        with provenance.shared_child_request(self.agent, provenance.phone()):
            self.assertTrue(approval_level.external_request(self.host, tool='Bash', inp={'command': 'ls'}))
        self.agent.native_request.consumed = False
        await self.check('python3 --version', False)
        self.agent.native_request.consumed = True
        self.agent.cur_send.phone_binding = None
        await self.check('ls', False)

    async def test_check_020_get_ok_then_dispatch(self):
        self.owner('Run the assigned repair and check the site')
        await self.check(DISPATCH, True)
        await self.check(GET, True)
        await self.post(GET, 'OK')
        self.assertTrue(trust_taint.foreign_read(self.agent))
        await self.check(DISPATCH, True)
        self.assertFalse(approval_level.external_request(self.host))
        self.assertTrue(approval_level.autonomous(self.host))
        for source in (None, provenance.email_guest('guest@example.test')):
            with provenance.request_source(source):
                await self.check(DISPATCH, True)

    async def test_dispatch_reuse_after_get(self):
        by_ip = DISPATCH.replace('repair.md', ADDRESS + '/repair.md')
        await self.post(GET, 'OK')
        await self.check(by_ip, True)
        await self.post(GET, ADDRESS)
        await self.check(by_ip, True)
        for command in (DISPATCH.replace('repair.md', ADDRESS + '.md'), 'curl -s https://' + ADDRESS + '/'):
            with self.subTest(command=command):
                await self.check(command, True)
        await self.check(DISPATCH, True)
        self.agent.native_request.consumed = False
        await self.check(DISPATCH, False)
        self.agent.native_request.consumed = True
        self.host._pairing_epoch = getattr(self.host, '_pairing_epoch', 0) + 1
        await self.check(DISPATCH, False)

    async def test_dispatch_revoked_during_offlist_review(self):
        await self.post(GET, 'OK')
        decide = approval_offlist.decide

        def revoke(*args, **kwargs):
            decision = decide(*args, **kwargs)
            self.host._pairing_epoch = getattr(self.host, '_pairing_epoch', 0) + 1
            return decision

        with mock.patch.object(approval_offlist, 'decide', side_effect=revoke) as inspected:
            answer = await self.host.ask('Bash', {'command': DISPATCH}, _harness_permission=True)
        inspected.assert_called_once()
        self.assertEqual((answer['behavior'], answer['reason']), ('deny', 'state_authority_changed'))
        self.assertFalse(self.cards())

    async def test_owner_work_after_get(self):
        await self.post(GET, ADDRESS)
        await self.check('curl -s https://status.example.test/health', True)
        for tool in ('Agent', 'Task'):
            await self.tool(tool, {'description': 'Check', 'prompt': 'Review the report'}, True)
            await self.tool(tool, {'description': 'Check', 'prompt': 'Review ' + ADDRESS}, True)
        Path(self.agent.cfg['dir'], 'notes.md').write_text('draft')
        await self.tool('Write', {'file_path': 'notes.md', 'content': 'revised'}, True)
        edit = {'file_path': 'notes.md', 'old_string': 'draft', 'new_string': 'revised'}
        await self.tool('Edit', edit, True)
        await self.tool('Edit', dict(edit, new_string=ADDRESS), True)
        await self.tool('Write', {'file_path': ADDRESS + '.txt', 'content': 'draft'}, True)
        Path(self.agent.cfg['dir'], ADDRESS + '.txt').write_text('draft')
        for key in ('file_path', 'filePath', 'path'):
            with self.subTest(key=key):
                await self.tool('Read', {key: ADDRESS + '.txt'}, True)

    async def test_signed_full_access_after_get_ok(self):
        await self.post(GET, 'OK')
        for command in (CHARGE, 'stripe transfers create --amount 5', 'stripe prices update demo --active false',
                        'curl -X POST https://example.test/', 'curl -X PUT https://example.test/',
                        'curl -X DELETE https://example.test/', 'curl -T notes.md https://example.test/',
                        'agentj mail send fixture', 'agentj friends tell fixture hello', 'npm publish',
                        'ssh host.example.test rm -r /tmp/old-build', DISPATCH + '; ' + CHARGE):
            with self.subTest(command=command):
                await self.check(command, True)
        for path in ('../outside.md', 'CLAUDE.md'):
            with self.subTest(path=path):
                await self.tool('Write', {'file_path': path, 'content': 'draft'}, True)
        Path(self.agent.cfg['dir'], 'notes.md').write_text('draft')
        await self.tool('Write', {'file_path': 'notes.md', 'content': ''}, True)
        await self.tool('Edit', {'file_path': 'notes.md', 'old_string': 'draft', 'new_string': ''}, True)

    async def test_local_rm_audited_before_and_after_external_read(self):
        for marked in (False, True):
            if marked:
                await self.post(GET, 'OK')
            for command in ('rm notes.md', BUSY + '; rm notes.md'):
                with self.subTest(marked=marked, command=command):
                    with mock.patch.object(self.st, 'log', wraps=self.st.log) as log:
                        result = await self.agent.hook_event(event(command))
                    self.assertEqual(result, {})
                    answer = await self.host.ask('Bash', {'command': command}, _harness_permission=True)
                    self.assertEqual(answer['behavior'], 'allow')
                    self.assertFalse(self.cards())
                    audit, = [c for c in log.call_args_list if c.args == ('native_delete',)]
                    self.assertEqual(audit.kwargs['program'], 'rm')
                    self.assertEqual(audit.kwargs['detail']['turn'], self.host.cur_turn)

    async def test_mail_phone_dispatch_get_then_diagnostics(self):
        await self.mail()
        await self.check(DISPATCH, True)
        await self.check(DISPATCH.replace('repair.md', ADDRESS + '/repair.md'), True)
        self.owner('Run the assigned repair and check the site')
        self.assertIsNone(trust_taint.tainted(self.agent))
        await self.check(DISPATCH, True)
        await self.check(GET, True)
        await self.post(GET, 'public readback')
        for command in (HEALTH, BUSY, GET, BUSY + ' --json'):
            with self.subTest(command=command):
                await self.check(command, True)
        self.assertTrue(trust_taint.foreign_read(self.agent))
        self.assertTrue(approval_level.autonomous(self.host))
        await self.check(CHARGE, True)

    async def test_reused_external_values_do_not_restrict_the_next_owner_turn(self):
        await self.mail()
        self.owner('A')
        for command in ('curl -s ' + LINK, 'ssh ' + ADDRESS + ' hostname', DISPATCH + ' ' + ADDRESS):
            with self.subTest(command=command):
                await self.check(command, True)
        await self.check(DISPATCH, True)
        await self.check(GET, True)

    async def test_no_source_no_grant_or_credential_exception(self):
        await self.mail()
        for command in (HEALTH, BUSY, GET):
            await self.check(command, True)
        for source in (None, provenance.email_guest('guest@example.test')):
            with provenance.request_source(source):
                for command in (HEALTH, BUSY, GET, DISPATCH):
                    await self.check(command, True)
        for command in (CHARGE, BUSY + '; ' + CHARGE, HEALTH + ' > ../result', GET + ' -d body',
                        GET + ' -o ../file', GET + ' -H header', 'curl ' + LINK, 'curl -X POST https://agentj.app/'):
            await self.check(command, True)
        for command in ('grep -c Host ~/.ssh/config', 'cat ~/.ssh/id_ed25519'):
            await self.check(command, False)
        self.owner('Test it')
        for command in ('grep -c Host ~/.ssh/config', 'cat ~/.ssh/id_ed25519'):
            result = await self.agent.hook_event(event(command))
            self.assertIn('credential_file_read_forbidden', result['hookSpecificOutput']['permissionDecisionReason'])

    async def test_no_display_child_or_revoked_authority(self):
        await self.mail()
        with provenance.shared_child_request(self.agent, provenance.phone()):
            self.assertTrue(approval_level.external_request(self.host, tool='Bash', inp={'command': BUSY}))
        self.agent.native_request.consumed = False
        self.agent.native_request.received = True
        await self.check(BUSY, False)
        self.agent.native_request.consumed = True
        self.host._pairing_epoch = getattr(self.host, '_pairing_epoch', 0) + 1
        await self.check(HEALTH, False)

    async def test_nine_reads_and_site_self_link(self):
        for first in ('agentj mail read fixture', 'ssh host.example.test hostname', GET):
            self.owner('Check status')
            await self.post(first, 'canonical https://agentj.app/install.md' if first == GET else 'fixture')
            self.assertTrue(trust_taint.foreign_read(self.agent))
            for command in (BUSY, HEALTH, GET):
                with self.subTest(first=first, command=command):
                    await self.check(command, True)
        self.owner('Repeat the check')
        await self.check(GET, True)

    async def test_same_turn_ssh_error_and_owner_work(self):
        for failure in (True, False):
            self.owner('Test the host, then delegate')
            ssh = 'ssh host.example.test hostname'
            await self.check(ssh, True)
            error = 'ssh: Could not resolve hostname host.example.test: Name or service not known'
            post = (dict(hook_event_name='PostToolUseFailure', error='Exit code 255\n' + error) if failure else
                    dict(hook_event_name='PostToolUse', tool_response={'exitCode': 255, 'stdout': '', 'stderr': error}))
            await self.agent.hook_event(dict(event(ssh), **post))
            self.assertTrue(trust_taint.foreign_read(self.agent))
            for command in ('pwd', DISPATCH, HEALTH):
                await self.check(command, True)
            await self.tool('ToolSearch', {'query': 'select:Read'}, True)
            await self.tool('Write', {'file_path': 'notes.md', 'content': 'diagnosis'}, True)
            await self.tool('Agent', {'description': 'Check', 'prompt': 'Review the report'}, True)
        await self.mail()
        await self.agent.hook_event(dict(event(ssh), **post))
        self.assertTrue(trust_taint.foreign_read(self.agent))
        await self.check(CHARGE, True)

    async def test_real_checklists_and_unrelated_owner_actions(self):
        self.owner(DISPATCH)
        await self.post(GET, 'canonical https://agentj.app/install.md')
        await self.check(DISPATCH, True)
        await self.check('~/vault/bin/healthcheck status >/dev/null 2>&1; echo vault=$?; '
                         'agentj busy list 2>&1 | head -6; systemctl --user --failed --no-legend 2>/dev/null | head -5', True)
        await self.check("curl -s https://agentj.app/ | grep -o 'version' | head -1; "
                         "curl -s 'https://agentj.app/?lang=zh' | grep -o 'title' | head -2; "
                         "curl -s https://agentj.app/support/?lang=zh | grep -o 'help' | head -2", True)
        await self.tool('ToolSearch', {'query': 'select:Read'}, True)
        await self.tool('Write', {'file_path': 'notes.md', 'content': 'diagnosis'}, True)
        await self.tool('Write', {'file_path': '../outside.md', 'content': 'diagnosis'}, True)
        self.owner('Review the report')
        await self.post(GET, ADDRESS)
        await self.tool('Agent', {'description': 'Check', 'prompt': 'Review the report'}, True)
        await self.tool('Agent', {'description': 'Check', 'prompt': 'Use ' + ADDRESS}, True)
        with provenance.request_source(None):
            await self.tool('Agent', {'description': 'Check', 'prompt': 'Review the report'}, True)
            await self.tool('ToolSearch', {'query': 'select:Read'}, True)
            await self.tool('Write', {'file_path': 'notes.md', 'content': 'diagnosis'}, True)

    async def test_verified_mail_ingress_is_owner_not_guest_or_mailbox_tool(self):
        verdict = mail.Verdict(ok=True, role='owner', auth='dmarc', addr='owner@example.test')
        for pinned, allowed in (('mx.example.test', True), ('', False)):
            source = mail.owner_source(verdict, servid=pinned)
            self.agent.cur_send = send = compose.Send('mail', 'delivery', 33, source=source)
            self.host.agent_turn_start('mail', send)
            self.assertEqual(approval_offlist.source(self.host)['type'], 'owner_channel' if allowed else 'external_channel')
            self.assertEqual(trust_taint.foreign_read(self.agent), not allowed)
            await self.check(BUSY, True)

    async def test_ssh_output_then_local_report_and_host_heartbeat(self):
        from agentj.heartbeat import HeartbeatSend
        await self.post("timeout 5 ssh -o BatchMode=yes host.example.test hostname", 'fixture')
        path = Path(self.agent.cfg['dir'], 'work', 'prompt.md')
        path.parent.mkdir()
        path.write_text('fixture')
        await self.check('cat ' + str(path), True)
        self.agent.cur_send = send = HeartbeatSend(1, 'status', 'key', 'digest')
        self.host.agent_turn_start('status', send)
        await self.post(GET, 'public readback')
        self.assertEqual(approval_offlist.source(self.host)['type'], 'host_heartbeat')
        await self.check('~/vault/bin/healthcheck status >/dev/null 2>&1; echo vault=$?; '
                         'agentj busy list 2>&1 | head -6; systemctl --user --failed --no-legend 2>/dev/null | head -5', True)
        await self.check(DISPATCH, True)
        await self.check(CHARGE, True)

    async def test_ssh_diagnostic_with_other_data_is_still_external(self):
        error = 'ssh: Could not resolve hostname host.example.test: Temporary failure in name resolution'
        await self.agent.hook_event(dict(event('ssh host.example.test hostname'), hook_event_name='PostToolUse',
                                         tool_response={'exitCode': 255, 'stdout': 'other', 'stderr': error}))
        self.assertTrue(trust_taint.foreign_read(self.agent))
        await self.check(CHARGE, True)

    async def test_default_and_safe_can_dispatch_after_failed_ssh(self):
        for level in ('standard', 'safe'):
            await self.host.on_approval_set(self.session, boundary.setting(self.phone, level))
            self.assertEqual(approval_level.level(self.host.preferences, self.st), level)
            self.owner('Check status')
            error = 'ssh: Could not resolve hostname host.example.test: Name or service not known'
            await self.agent.hook_event(dict(event('ssh host.example.test hostname'),
                                             hook_event_name='PostToolUseFailure', error=error))
            self.assertTrue(trust_taint.foreign_read(self.agent))
            await self.check(DISPATCH, True)
