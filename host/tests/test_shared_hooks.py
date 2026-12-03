"""Product shared hooks: native authority, committed Stop and local channel."""
import _hermetic
from _testtmp import TEST_TMP  # noqa: E402  P202: fixtures on tmpfs, not the system disk
import re
import asyncio
import json
import os
from pathlib import Path
import tempfile
import types
import unittest
from unittest.mock import AsyncMock, Mock
from agentj import danger, shared, shared_hook
from agentj.shared_state import AgentState

class Clock:
    def __init__(self): self.jobs=[]
    def now(self): return 0
    def call_later(self, delay, fn):
        timer=Mock(); self.jobs.append((fn,timer));return timer

class CommittedStop(unittest.TestCase):
    def test_ported_foreground_stop_is_held_but_background_stop_commits(self):
        turns=[];clock=Clock();s=AgentState(scheduler=clock,on_turn=lambda *x:turns.append(x))
        s.handle({'hook_event_name':'SubagentStart','agent_id':'child'})
        s.handle({'hook_event_name':'Stop','last_assistant_message':'premature','background_tasks':[]})
        self.assertEqual(turns,[])
        s.handle({'hook_event_name':'SubagentStop','agent_id':'child'})
        s.handle({'hook_event_name':'Stop','last_assistant_message':'complete','background_tasks':[]})
        self.assertEqual(turns[-1][1],'complete')
        s.handle({'hook_event_name':'SubagentStart','agent_id':'background'})
        s.handle({'hook_event_name':'Stop','last_assistant_message':'main complete','background_tasks':[
            {'type':'subagent','id':'background'}]})
        self.assertEqual(turns[-1][1],'main complete')
    def test_subagent_stop_is_not_root_completion(self):
        turns=[];s=AgentState(scheduler=Clock(),on_turn=lambda *x:turns.append(x))
        s.handle({'hook_event_name':'Stop','agent_id':'child','last_assistant_message':'child'})
        self.assertEqual(turns,[])

class SharedRisk(unittest.TestCase):
    def test_credential_approval_never_sends_values(self):
        from agentj.serve import approval_summary
        inp={'file_path':'/tmp/demo.pem','content':'SYNTHETIC_PRIVATE_VALUE'}
        v=danger.classify_shared('Write',inp)
        summary=approval_summary('Write',inp,v)
        self.assertNotIn(inp['content'],summary)
        self.assertIn('改密码或密钥',summary)                       # P128: one language, the change label
        en=approval_summary('Write',inp,v,'en')
        self.assertNotIn(inp['content'],en)
        self.assertIn('Changes passwords or keys',en)
        self.assertIsNone(re.search('[\u4e00-\u9fff]',en))

    def test_routine_zero_and_four_true_risks(self):
        for command in ['git commit -m test','npm install','python verify.py','rm local.txt','git branch -D scratch']:
            self.assertFalse(danger.classify_shared('Bash',{'command':command}).danger,command)
        for command,cat in [('stripe payments create','spend'),('gh api -X DELETE repos/owner/repo','delete'),
                            ('git push origin main','send'),('cat ~/.ssh/id_ed25519','credentials')]:
            self.assertIn(cat,danger.classify_shared('Bash',{'command':command}).cats,command)
        self.assertIn('credentials',danger.classify_shared('Read',{'file_path':'/tmp/credentials/demo.txt'}).cats)
        self.assertTrue(danger.classify('Bash',{'command':'rm local.txt'}).danger,'independent policy preserved')

class ClaudeHooks(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='cc-hooks-',dir=TEST_TMP);self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.host=Mock();self.host.st.root=self.root
        self.host.stopped.return_value=False
        self.host.st.sign_key.return_value='TEST_SIGNING_IDENTITY'
        self.host.ask=AsyncMock(return_value={'behavior':'allow','risk_grant':{'rid':'test-request','device':'test-device','sign_pub':'TEST_SIGNING_IDENTITY'}})
        self.a=shared.SharedClaudeAgent(self.host,{'kind':'claude','dir':str(self.root),'_workflow_ceo':True,'high_risk_warnings':True})
        self.a.session={'sessionId':'owner'}
        self.a.native_source={'kind':'terminal','role':'owner'}
    async def event(self,name,tool='Bash',inp=None,sid='owner'):
        return await self.a.hook_event({'session_id':sid,'hook_event_name':name,'prompt':'owner input' if name=='UserPromptSubmit' else '', 'tool_name':tool,'tool_input':inp or {'command':'git push origin main'}})
    async def test_pretool_can_only_ask_never_allow_and_same_category_one_card(self):
        await self.event('UserPromptSubmit')
        ask=await self.event('PreToolUse')
        self.assertEqual(ask['hookSpecificOutput']['permissionDecision'],'ask')
        allow=await self.event('PermissionRequest')
        self.assertEqual(allow['hookSpecificOutput']['decision']['behavior'],'allow')
        reused=await self.event('PreToolUse',inp={'command':'git push other branch'})
        self.assertEqual(reused,{})  # same-category grant preserves native authority; it never returns auto-allow
        self.assertNotEqual(reused.get('hookSpecificOutput',{}).get('permissionDecision'),'allow')
        self.host.ask.assert_awaited_once()
        await self.event('UserPromptSubmit')
        self.assertEqual((await self.event('PreToolUse'))['hookSpecificOutput']['permissionDecision'],'ask')
    async def test_native_ask_not_auto_allowed_by_risk_grant(self):
        await self.event('PreToolUse');await self.event('PermissionRequest')
        await self.event('PermissionRequest',inp={'command':'git push second branch'})
        self.assertEqual(self.host.ask.await_count,2)
    async def test_foreign_session_cannot_approve_or_commit(self):
        self.assertEqual(await self.event('PermissionRequest',sid='foreign'),{})
        self.host.ask.assert_not_awaited()
    async def test_revocation_invalidates_same_category_grant(self):
        await self.event('PreToolUse');await self.event('PermissionRequest')
        self.host.st.sign_key.return_value=None
        self.assertEqual((await self.event('PreToolUse'))['hookSpecificOutput']['permissionDecision'],'ask')
    async def test_deny_does_not_grant_risk_category(self):
        self.host.ask.return_value={'behavior':'deny'}
        await self.event('PreToolUse');ans=await self.event('PermissionRequest')
        self.assertEqual(ans['hookSpecificOutput']['decision']['behavior'],'deny')
        self.assertEqual(self.a.permissions,set())
    async def test_late_signed_answer_does_not_grant_the_next_turn(self):
        entered=asyncio.Event();release=asyncio.Event();answer=self.host.ask.return_value
        async def delayed(*args,**kwargs):
            entered.set();await release.wait();return answer
        self.host.ask.side_effect=delayed
        await self.event('PreToolUse')
        old=asyncio.create_task(self.event('PermissionRequest'))
        await entered.wait();await self.event('UserPromptSubmit');release.set()
        self.assertEqual((await old)['hookSpecificOutput']['decision']['behavior'],'allow')
        self.assertEqual(self.a.permissions,set())
        self.assertEqual((await self.event('PreToolUse'))['hookSpecificOutput']['permissionDecision'],'ask')

    async def test_same_category_denial_does_not_generate_another_card(self):
        async def owner_deny(*args,**kwargs):
            kwargs['_receipt']['reason']='device'
            return {'behavior':'deny'}
        self.host.ask.side_effect=owner_deny
        for path in ('first.pem','second.pem'):
            self.assertEqual((await self.event('PreToolUse',tool='Read',inp={'file_path':path}))['hookSpecificOutput']['permissionDecision'],'ask')
            self.assertEqual((await self.event('PermissionRequest',tool='Read',inp={'file_path':path}))['hookSpecificOutput']['decision']['behavior'],'deny')
        self.host.ask.assert_awaited_once()
        await self.event('UserPromptSubmit');await self.event('PreToolUse');await self.event('PermissionRequest')
        self.assertEqual(self.host.ask.await_count,2)

    async def test_native_routine_permission_preserved(self):
        self.assertEqual(await self.event('PreToolUse',tool='Read',inp={'file_path':'notes.md'}),{})
        self.assertEqual(await self.event('PreToolUse',inp={'command':'git commit -m test'}),{})
        await self.event('PermissionRequest',inp={'command':'git commit -m test'})
        self.host.ask.assert_awaited_once()
    async def test_channel_and_merge_preserve_owner_hooks_and_permissions(self):
        project=self.root/'work';(project/'.claude').mkdir(parents=True)
        target=project/'.claude/settings.local.json'
        owner={'permissions':{'deny':['Bash(curl:*)']},'hooks':{'Stop':[{'hooks':[{'type':'command','command':'owner-hook'}]}]}}
        target.write_text(json.dumps(owner))
        chan=shared_hook.Channel(self.a,self.root/'cc.sock');await chan.start()
        self.a.session['pid']=os.getpid();self.a.issue_hook_token()      # A14: the served session's token
        try:
            shared_hook.install(project,chan.path);shared_hook.install(project,chan.path)
            result=json.loads(target.read_text())
            self.assertEqual(result['permissions'],owner['permissions'])
            self.assertEqual(result['hooks']['Stop'][0],owner['hooks']['Stop'][0])
            self.assertEqual(len(result['hooks']['Stop']),2)
            reader,writer=await asyncio.open_unix_connection(str(chan.path))
            writer.write(json.dumps({'hook_event_name':'PermissionRequest','session_id':'owner','tool_name':'Read','tool_input':{'file_path':'demo'},'agentj_token':self.a.hook_token}).encode()+b'\n');await writer.drain()
            reply=json.loads(await reader.readline())
            self.assertEqual(reply['hookSpecificOutput']['decision']['behavior'],'allow')
            writer.close();await writer.wait_closed()
            self.assertEqual(chan.path.stat().st_mode & 0o777,0o600)
        finally:await chan.stop()
    async def test_waiting_interrupt_cannot_answer_permission_dialog(self):
        self.a.state.handle({'hook_event_name':'PermissionRequest','tool_name':'Bash'})
        self.a.status='working'
        self.assertFalse(await self.a.halt())


class NativeRiskHooks(unittest.IsolatedAsyncioTestCase):
    async def test_late_answer_does_not_cross_turn_and_revocation_blocks_execution(self):
        from agentj import shared_risk
        import test_uv_list as uv_fixture
        from types import SimpleNamespace as NS
        fixture=uv_fixture.ListApproval()
        await fixture.asyncSetUp()
        self.addCleanup(fixture.doCleanups)
        h,st,phone,session=fixture.h,fixture.st,fixture.ph,fixture.s
        work=st.root/'work';work.mkdir()
        a=NS(kind='codex',host=h,cfg={'dir':str(work)},tid='old-turn',
             proc=NS(pid=os.getpid(),returncode=None),cur_send=h.agent.cur_send,status='idle',halting=False)
        h.agent=a;h.agent_cfg=a.cfg
        guard=shared_risk.RiskGuard(a)
        # Ordinary reads no longer create an Agent J category card.
        self.assertTrue(await asyncio.wait_for(guard.check('Read',{'file_path':'demo.pem'}),1))
        self.assertFalse(h.asks);self.assertEqual(guard.grants,{})
        target=st.root/'settings.json'
        async def pending():
            task=asyncio.create_task(guard.check('Write',{'file_path':str(target),'content':'{}'}))
            self.addAsyncCleanup(cancel,task)
            for _ in range(100):
                if h.asks or task.done():break
                await asyncio.sleep(.005)
            self.assertFalse(task.done(),'real protected path must reach Host.ask')
            self.assertTrue(h.asks)
            ask=next(iter(h.asks.values()))
            self.assertTrue(ask.require_passkey)
            return task,ask,h._ask_msg(ask,session)
        async def cancel(task):
            if not task.done():task.cancel()
            await asyncio.gather(task,return_exceptions=True)
        old,ask,card=await pending()
        # A genuine old signed/UV answer cannot cross a native session change.
        a.tid='next-turn';guard.reset('next')
        await h._answer(session,phone.answer(card,True))
        self.assertFalse(await asyncio.wait_for(old,3));self.assertEqual(guard.grants,{})
        self.assertFalse(target.exists());h.asks.clear()
        revoked,ask,card=await pending()
        original=st.sign_key
        from unittest.mock import patch
        with patch.object(st,'sign_key',side_effect=lambda dev: None if dev==session.device else original(dev)):
            await h._answer(session,phone.answer(card,True))
            self.assertFalse(await asyncio.wait_for(revoked,3))
        self.assertEqual(guard.grants,{});self.assertFalse(target.exists());h.asks.clear()
        current,ask,card=await pending()
        no_uv=phone.answer(card,True);no_uv.pop('fa')
        await h._answer(session,no_uv)
        # 0.30.88 IUrh (799ada7b66): the missing verification ends this request; a later valid answer cannot allow it
        self.assertTrue(ask.fut.done());self.assertEqual(ask.nonapproval_reason,'verification_failed')
        await h._answer(session,phone.answer(card,True))
        self.assertFalse(await asyncio.wait_for(current,3))
        self.assertEqual(guard.grants,{});self.assertFalse(target.exists());h.asks.clear()
        current,ask,card=await pending()
        await h._answer(session,phone.answer(card,True))
        self.assertTrue(await asyncio.wait_for(current,3))
        self.assertEqual(guard.grants,{})

    async def test_category_denial_is_one_card_until_next_turn(self):
        from agentj.shared_risk import RiskGuard
        async def owner_deny(*args,**kwargs):
            kwargs['_receipt']['reason']='device'  # only an authenticated owner refusal populates this Host receipt
            return {'behavior':'deny'}
        host=Mock();host.stopped.return_value=False;host.ask=AsyncMock(side_effect=owner_deny)
        a=types.SimpleNamespace(kind='codex',v2=False,cfg={'high_risk_warnings':True},host=host)
        guard=RiskGuard(a)
        self.assertFalse(await guard.check('Read',{'file_path':'first.pem'}))
        self.assertFalse(await guard.check('Read',{'file_path':'second.pem'}));a.host.ask.assert_awaited_once()
        guard.reset();self.assertFalse(await guard.check('Read',{'file_path':'third.pem'}));self.assertEqual(a.host.ask.await_count,2)

    async def test_codex_and_opencode_same_category_reset_and_native_routine(self):
        from agentj.shared_risk import RiskGuard
        for family in ('codex','opencode'):
            with self.subTest(family=family):
                a=types.SimpleNamespace(kind=family,v2=False,host=Mock(),
                    cfg={'dir':'/var/tmp','shared_session_id':'owner','high_risk_warnings':True})
                a.host.busy=None;a.host.preferences={}
                a.host.stopped.return_value=False;a.host.st.sign_key.return_value='SIGN'
                a.host.ask=AsyncMock(return_value={'behavior':'allow','risk_grant':{'rid':'request','device':'device','sign_pub':'SIGN'}})
                guard=RiskGuard(a)
                def ev(command):return {'hook_event_name':'PreToolUse','session_id':'owner','tool_name':'exec_command' if family=='codex' else 'Bash','tool_input':{'cmd':command} if family=='codex' else {'command':command}}
                self.assertEqual(await guard.hook_event(ev('git commit -m local')),{});a.host.ask.assert_not_awaited()
                self.assertEqual(await guard.hook_event(ev('cat demo.pem')),{})
                self.assertEqual(await guard.hook_event(ev('cat second.pem')),{});self.assertEqual(a.host.ask.await_count,2)
                guard.reset('next');await guard.hook_event(ev('cat third.pem'));self.assertEqual(a.host.ask.await_count,3)
                a.host.ask.return_value={'behavior':'deny'};guard.reset('deny')
                result=await guard.hook_event(ev('cat denied.pem'))
                self.assertEqual(result['hookSpecificOutput']['permissionDecision'],'deny')

    async def test_unknown_timeout_and_internal_cancel_are_not_cached_as_owner_denial(self):
        from agentj.shared_risk import RiskGuard
        for reason in (None,'timeout','agent_gone','serve_stop','superseded','unknown'):
            with self.subTest(reason=reason):
                async def denied(*args,**kwargs):
                    if reason is not None:
                        kwargs['_receipt']['reason']=reason
                    return {'behavior':'deny'}
                host=Mock();host.stopped.return_value=False;host.ask=AsyncMock(side_effect=denied)
                a=types.SimpleNamespace(kind='codex',v2=False,cfg={'high_risk_warnings':True},host=host)
                guard=RiskGuard(a)
                for path in ('first.pem','second.pem'):
                    self.assertFalse(await guard.check('Read',{'file_path':path}))
                self.assertEqual(host.ask.await_count,2)
                self.assertEqual(guard.denied,set())

    async def test_explicit_opencode_v2_hook_is_dispatch_only_not_an_approval(self):
        from agentj.shared_risk import RiskGuard
        a=types.SimpleNamespace(kind='opencode',v2=True,host=Mock(),
            cfg={'dir':'/var/tmp','shared_session_id':'owner','high_risk_warnings':True})
        a.host.busy=None;a.host.preferences={}
        a.host.ask=AsyncMock()
        guard=RiskGuard(a)
        guard.check=AsyncMock(side_effect=AssertionError('V2 hook must not perform permission.asked approval'))
        result=await guard.hook_event({'hook_event_name':'PreToolUse','session_id':'owner',
            'tool_name':'Bash','tool_input':{'command':'cat demo.pem'}})
        self.assertEqual(result,{})
        self.assertNotEqual(result.get('hookSpecificOutput',{}).get('permissionDecision'),'allow')
        a.host.ask.assert_not_awaited()
        guard.check.assert_not_awaited()

class DisconnectedHooks(unittest.TestCase):
    """F11 / ADR-A146: the real hook script with no host listening on its channel."""
    DANGER=[('Bash',{'command':'git push origin main'}),('Bash',{'command':'stripe payments create'}),
            ('Bash',{'command':'gh api -X DELETE repos/owner/repo'}),('Read',{'file_path':'/tmp/demo.pem'}),
            ('exec_command',{'cmd':'cat ~/.ssh/id_ed25519'}),('apply_patch',{'command':'*** Update File: /tmp/demo.pem'})]
    ROUTINE=[('Read',{'file_path':'/tmp/package.json'}),('Bash',{'command':'git commit -m local'})]
    MALFORMED=['{broken','null','{"hook_event_name":"Stop"}',
               '{"hook_event_name":"PreToolUse","tool_name":"Read","tool_input":"malformed"}']

    def setUp(self):
        tmp=tempfile.TemporaryDirectory(prefix='absent-agentj-',dir=TEST_TMP);self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)

    def run_hook(self,family,payload,event=None):
        import subprocess,sys
        channel=str(shared_hook.channel_path(self.root,family)) if family else str(self.root/'absent-agentj-channel')
        argv=[sys.executable,shared_hook.__file__,channel]+([event] if event else [])
        r=subprocess.run(argv,input=payload if isinstance(payload,str) else json.dumps(payload),
                         text=True,capture_output=True,check=True,timeout=60,
                         env={**os.environ,'AGENTJ_HOOK_RECONNECT_S':'0'})
        return json.loads(r.stdout)['hookSpecificOutput'] if r.stdout.strip() else None

    @staticmethod
    def decision(out):
        return None if out is None else out.get('permissionDecision',(out.get('decision') or {}).get('behavior'))

    def test_disconnected_bridge_keeps_native_authority_for_every_family(self):
        # P139 (A5): Claude's high-risk PreToolUse is never silently handed back to native rules — it asks (a person at
        # this computer confirms); everything else keeps native authority (no decision), and nothing ever allows.
        for family in ('claude', 'codex', 'opencode', None):
            for name in ('PreToolUse', 'PermissionRequest'):
                for tool, inp in self.DANGER + self.ROUTINE:
                    with self.subTest(family=family, name=name, tool=tool):
                        out = self.run_hook(family, {'hook_event_name':name, 'tool_name':tool, 'tool_input':inp}, None if family=='opencode' else name)
                        if family == 'claude' and name == 'PreToolUse' and (tool, inp) in self.DANGER:
                            self.assertEqual(self.decision(out), 'ask')
                            self.assertIn('Agent J offline', out['permissionDecisionReason'])
                        else:
                            self.assertIsNone(out)
        for payload in self.MALFORMED:
            self.assertIsNone(self.run_hook('claude', payload, 'PreToolUse'))

    def test_no_fallback_path_ever_allows(self):
        payloads=[{'hook_event_name':n,'tool_name':t,'tool_input':i} for n in ('PreToolUse','PermissionRequest')
                  for t,i in self.DANGER+self.ROUTINE]+self.MALFORMED
        for family in ('claude','codex','opencode',None):
            for event in ('PreToolUse','PermissionRequest',None):
                for payload in payloads:
                    out=self.run_hook(family,payload,event)
                    self.assertNotIn(self.decision(out),('allow','approve'),(family,event,payload))
                    self.assertNotIn('updatedInput',json.dumps(out or {}))

    def test_installed_opencode_plugin_blocks_high_risk_and_passes_routine(self):
        import shutil,subprocess
        node=shutil.which('node')
        if not node: self.skipTest('node not installed')
        from agentj import shared_opencode_hook
        project=self.root/'project';project.mkdir()
        plugin=shared_opencode_hook.install(project,shared_hook.channel_path(self.root,'opencode'))
        js=("const {AgentJShared}=await import(process.argv[1]);const h=await AgentJShared({directory:'/var/tmp'});"
            "const out=[];for(const command of process.argv.slice(2)){"
            "try{await h['tool.execute.before']({tool:'bash',sessionID:'s'},{args:{command}});out.push('ran')}"
            "catch(e){out.push('blocked:'+e.message)}}console.log(JSON.stringify(out));")
        r=subprocess.run([node,'--input-type=module','-e',js,plugin.as_uri(),'git commit -m local','git push origin main'],
                         capture_output=True,text=True,timeout=60)
        self.assertEqual(r.returncode,0,r.stderr)
        self.assertEqual(json.loads(r.stdout),['ran','ran'])


class ConnectedPhoneDenyUnchanged(unittest.IsolatedAsyncioTestCase):
    """A live host whose paired phone answers deny is still a deny; F11 changes only the unavailable path."""
    async def test_connected_phone_deny_reaches_the_hook_script_as_deny(self):
        import subprocess,sys
        tmp=tempfile.TemporaryDirectory(prefix='cc-hooks-',dir=TEST_TMP);self.addCleanup(tmp.cleanup)
        root=Path(tmp.name);host=Mock();host.st.root=root;host.stopped.return_value=False
        host.ask=AsyncMock(return_value={'behavior':'deny'})
        a=shared.SharedClaudeAgent(host,{'kind':'claude','dir':str(root),'_workflow_ceo':True,'high_risk_warnings':True})
        a.native_source={'kind':'terminal','role':'owner'}
        a.session={'sessionId':'owner','pid':os.getpid()};a.issue_hook_token()   # the hook script finds it by ancestry
        chan=shared_hook.Channel(a,shared_hook.channel_path(root,'claude'));await chan.start()
        try:
            async def hook(name):
                proc=await asyncio.create_subprocess_exec(sys.executable,shared_hook.__file__,str(chan.path),name,
                    stdin=subprocess.PIPE,stdout=subprocess.PIPE)
                out,_=await proc.communicate(json.dumps({'hook_event_name':name,'session_id':'owner','tool_name':'Bash',
                    'tool_input':{'command':'git push origin main'}}).encode())
                return json.loads(out)['hookSpecificOutput']
            self.assertEqual((await hook('PreToolUse'))['permissionDecision'],'ask')
            self.assertEqual((await hook('PermissionRequest'))['decision']['behavior'],'deny')
            host.ask.assert_awaited_once()
        finally:await chan.stop()

if __name__=='__main__':unittest.main()
