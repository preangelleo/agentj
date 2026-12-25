"""0.28.2 owner maintenance regressions: classify only, never execute commands."""
import _hermetic
import asyncio
import unittest
from unittest.mock import patch
from pathlib import Path
import test_0280_ordinary_maintenance as _m0280  # module import: do not re-collect its tests here


class Replay(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await _m0280.Maintenance.asyncSetUp(self)
        await asyncio.to_thread(self.base.harness)
        (self.home/'bin/agentj-report-closeout').write_text('#!/bin/sh\nprintf done\n')
        (self.home/'.config/systemd/user/daily-video-publish.service').write_text('[Service]\nExecStart=%h/bin/agentj-report-closeout\n')
        (self.home/'.config/systemd/user/daily-publish-closeout.service').write_text('[Service]\nExecStart=%h/bin/agentj-report-closeout\n')
        (self.home/'.config/systemd/user/daily-publish-closeout.timer').write_text('[Timer]\nOnCalendar=daily\n')
    ask = _m0280.Maintenance.ask

    async def test_today_categories_do_not_open_uv(self):
        h = str(self.home)
        fresh=Path(self.base.tmp.name)/'fresh-owner-test'
        fresh.mkdir();(fresh/'result.txt').write_text('synthetic test output')
        cases = [
            ('Bash', {'command': 'rm -rf -- '+str(self.old)}),
            ('Write', {'file_path': h+'/bin/agentj-report-closeout', 'content': '#!/bin/sh\nprintf done\n'}),
            ('Write', {'file_path': h+'/.config/systemd/user/daily-publish-closeout.service', 'content': '[Service]\nExecStart=%h/bin/agentj-report-closeout\n'}),
            ('Write', {'file_path': h+'/.config/systemd/user/daily-publish-closeout.timer', 'content': '[Timer]\nOnCalendar=daily\n'}),
            ('Bash', {'command': 'systemctl --user daemon-reload && systemctl --user enable --now daily-publish-closeout.timer'}),
            ('Edit', {'file_path': str(self.handoff/'compact.md'), 'old_string': 'before', 'new_string': 'after'}),
            ('Bash', {'command': 'systemd-run --user --collect --unit=agentj-ceo codex exec --dangerously-bypass-approvals-and-sandbox -C /tmp "write the report"'}),
            ('Bash', {'command': 'systemctl --user start daily-video-publish'}),
            ('exec_command', {'cmd': 'systemctl --user start daily-video-publish.service'}),
            ('Bash', {'command': 'systemctl --user set-environment DVP_MAKEUP_DATE=2026-11-08 DVP_CLOSEOUT=1'}),
            ('Bash', {'command': 'rm -rf -- '+str(fresh)}),
        ]
        for index, (tool, inp) in enumerate(cases):
            with self.subTest(category=index):
                result, cards = await self.ask(tool, inp)
                self.assertEqual(result['behavior'], 'allow')
                self.assertEqual(cards, [])

    async def test_environment_secret_and_adjacent_effects_keep_uv(self):
        from agentj import delete_redirect
        # Exact owner-turn answers since 0.30.0 (230e3d150f; ADR-uv-list, chairman 2026-11-08 11:14: "Command shape,
        # unknown effects and group_source no longer elevate ordinary calls"; UV "is an explicit list of Agent J
        # commands ..., not a danger classifier") and 0.30.7 ADR-0307-offlist (off the list = no card; credential reads
        # refused for every source; owner off-list = "the harness with full access"). A charge keeps its passkey card
        # (ADR-0308 fingerprint list); ordinary native rm is audited.
        # GAP, not a grant (security review r1, 0313-reds): the `allowed` rows for an interpreter printing an env value,
        # `set-environment X=$TOKEN` and raw payment HTTP are documented residuals (ADR-0307 residual, ADR-0308 GAP (3)),
        # pinned so that closing them is a deliberate, visible test change. The method keeps its historic name: a rename
        # would drop the test id.
        # 0.33.0 zero-intercept tunnel (chairman 2026-12-21): Agent J no longer reads a harness call's content or source;
        # every ordinary call is passed on, audited with reason "harness", no card.
        refused = allowed = ('allow', 'harness', False)
        for command, want in (
            ('systemctl --user set-environment API_TOKEN=synthetic', allowed),
            ('systemctl --user set-environment DVP_CLOSEOUT=$API_TOKEN', allowed),
            ('systemctl --user set-environment DVP_CLOSEOUT=$(cat ~/.ssh/id_rsa)', refused),
            ('systemctl --user start daily-video-publish; cat ~/.ssh/id_rsa', refused),
            ('systemctl --user start daily-video-publish; rm -rf ~/Documents', allowed),
            # vr-full-allow-zero-card-1220c (2026-12-20): under signed Full access the owner's charge runs, no card.
            ('systemctl --user start daily-video-publish; stripe charges create --amount 100', allowed),
            ('systemctl --user set-environment DVP_CLOSEOUT=1; curl -X DELETE https://example.test/objects/test', allowed),
        ):
            with self.subTest(shape=command.split(';')[0].split('=')[0], command=command):
                before = len([m for _, m in self.base.sent if m.get('t') == 'ask'])
                receipt = {}
                result = await self.host.ask('Bash', {'command': command}, _receipt=receipt)
                cards = [m for _, m in self.base.sent if m.get('t') == 'ask'][before:]
                if want == 'passkey':
                    self.assertNotEqual(result['behavior'], 'allow')
                    self.assertTrue(cards and cards[-1]['passkey_required'])
                    continue
                self.assertEqual((result['behavior'], receipt['reason'], receipt['approval_card_shown']), want)
                self.assertEqual(receipt['source'], 'owner_remote'); self.assertEqual(cards, [])
        with patch.object(self.host.st, 'log') as log:
            self.assertIsNone(delete_redirect.audit('Bash', {'command': 'systemctl --user start daily-video-publish; rm -rf ~/Documents'}, host=self.host))
            self.assertEqual(log.call_args.args, ('native_delete',))
            self.assertEqual(log.call_args.kwargs['program'], 'rm')

    async def test_new_ordinary_operations_still_require_verified_source(self):
        self.host.agent.cur_send = None
        result, cards = await self.ask('Bash', {'command': 'systemctl --user start daily-video-publish'})
        # 0.33.0 zero-intercept tunnel: the call is passed on with no card, audited as "harness".
        from agentj import approvals
        self.assertEqual(result['behavior'], 'allow')
        self.assertEqual(cards, [])
        self.assertEqual(approvals.read_log(self.host.st)[-1]['reason'], 'harness')

    async def test_sensitive_units_do_not_borrow_transport(self):
        root=self.home/'.config/systemd/user'
        # 0.30.7 ADR-0307-offlist residual (as test_complete_unit_load_roots_and_script_effects): what a unit file or a
        # launched program reads is outside any command-line gate — owner off-list = the harness with full access — and
        # ADR-uv-list-fix1 protects the hook/verifier chain "without treating ordinary project or systemd/log files as
        # control files". The owner request is the off-list allow, no card.
        async def owner_allow(tool,inp):
            before=len([m for _,m in self.base.sent if m.get('t')=='ask'])
            receipt={}
            result=await self.host.ask(tool,inp,_receipt=receipt)
            cards=[m for _,m in self.base.sent if m.get('t')=='ask'][before:]
            self.assertEqual((result['behavior'],receipt['reason'],receipt['approval_card_shown'],receipt['source'],cards),
                             ('allow','harness',False,'owner_remote',[]))
        for body in ('[Service]\nExecStart=/usr/bin/cat ~/.ssh/id_rsa\n',
                     '[Service]\nEnvironment=API_TOKEN=synthetic\nExecStart=/usr/bin/true\n'):
            await owner_allow('Write',{'file_path':str(root/'new-reader.service'),'content':body})
            (root/'fixture-reader.service').write_text(body)
            await owner_allow('Bash',{'command':'systemctl --user start fixture-reader'})
        await owner_allow('Bash',{'command':'systemctl --user start keyring'})

    async def test_complete_unit_load_roots_and_script_effects(self):
        roots=[self.home/'.local/share/systemd/user',Path(self.base.tmp.name)/'runtime/systemd/generator']
        for root in roots:
            root.mkdir(parents=True,exist_ok=True)
            (root/'ordinary-report.service').write_text('[Service]\nExecStart=/usr/bin/cat %h/.ssh/id_rsa\n')
            result,_=await self.ask('Bash',{'command':'systemctl --user start ordinary-report'})
            # 0.30.7 ADR-0307-offlist: an off-list owner request no longer cards — what a launched program reads is outside
            # any command-line gate (documented residual: owner / host off-list = the owner's harness with full access).
            self.assertEqual(result['behavior'],'allow')
        script=self.home/'bin/ordinary-report'
        script.write_text('#!/bin/sh\ncat "$HOME/.ssh/id_rsa"\n')
        (self.home/'.config/systemd/user/ordinary-report.service').write_text('[Service]\nExecStart=%h/bin/ordinary-report\n')
        result,_=await self.ask('Bash',{'command':'systemctl --user start ordinary-report'})
        self.assertEqual(result['behavior'],'allow')     # 0.30.7 ADR-0307-offlist residual (see above)
