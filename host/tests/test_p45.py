"""F14: caller-requested upgrade and native authority; all I/O hermetic."""
import _hermetic
import asyncio
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch, AsyncMock
from agentj import update, fence, main_identity, shared, preferences
from agentj.agent import ClaudeAgent
from agentj.agent_codex import CodexAgent
from agentj.state import State

class Autonomy(unittest.TestCase):
    def test_noninteractive_upgrade_restart_doctor(self):
        with tempfile.TemporaryDirectory() as tmp:
            st=State(Path(tmp)/'state');st.init()
            calls=[]
            def run(argv, **kw):
                calls.append((argv,kw)); self.assertEqual(kw['stdin'],subprocess.DEVNULL)
                return subprocess.CompletedProcess(argv,0,'agentj 9.9.9' if argv[-1]=='--version' else '', '')
            with patch.object(update,'install_kind',return_value={'kind':'uv','where':tmp,'legacy':False}), patch.object(update,'new_argv',return_value=['agentj']), patch.object(update,'writable',return_value=True):
                res=update.apply(st,'9.9.9',plan_fn=lambda st, info, target:update.commands(info,target), check_fn=lambda:{'status':'newer','latest':'9.9.9'},run=run,svc_on=True)
            self.assertEqual((res['result'],res['service']),('ok','restart_scheduled'))
            self.assertEqual(calls[-2][0],['agentj','service','install','--deferred','9.9.9'])
            self.assertEqual(calls[-1][0],['agentj','doctor','--json'])
            self.assertFalse(any(a[-2:]==['service','restart'] for a,_ in calls))
            self.assertIn('@v9.9.9',calls[0][0][-1])
            # P142 (A12): with a service the recovery worker writes the marker right before the restart, from this record
            self.assertIsNone(update.take_marker(st))
            self.assertEqual(update.read_pending(st,'9.9.9')['to'],'9.9.9')
    def test_version_mismatch_does_not_restart(self):
        run=Mock(return_value=subprocess.CompletedProcess([],0,'agentj 1.0.0',''))
        with patch.object(update,'writable',return_value=True),patch.object(update,'install_kind',return_value={'kind':'uv','where':'/fake','legacy':False}),patch.object(update,'new_argv',return_value=['agentj']):
            res=update.apply(Mock(),'9.9.9',plan_fn=lambda st, info, target:update.commands(info,target), check_fn=lambda:{'status':'newer','latest':'9.9.9'},run=run,svc_on=True)
        self.assertEqual(res['reason'],'not_upgraded');self.assertEqual(run.call_count,2)
    def test_independent_native_settings_keep_launch_review(self):
        a=ClaudeAgent(None,{'kind':'claude','dir':'/tmp','_workflow_ceo':True})
        argv=a.argv(None)
        settings=json.loads(argv[argv.index('--settings')+1])
        self.assertEqual(set(settings), {"hooks", "disableAllHooks"})
        self.assertIs(settings["disableAllHooks"], False)
        self.assertEqual(set(settings["hooks"]), {"PreToolUse"})
        self.assertIn("policy-only", settings["hooks"]["PreToolUse"][0]["hooks"][0]["command"])
        # 0.30.0 (230e3d150f, ADR-uv-list "ordinary tool authority follows the underlying harness"): Agent J no longer
        # synthesizes a Codex approval mode — F30's FULL default sandbox only; the owner's native settings pass through
        # unchanged and a research run stays read-only + untrusted
        codex=CodexAgent(None,{'kind':'codex','dir':'/tmp'})
        self.assertEqual(codex.policy(),{'sandbox':'danger-full-access'})   # F30: no explicit sandbox_mode → directly on the system
        codex.human={'approval_policy':'on-request','approvals_reviewer':'user'}
        self.assertEqual(codex.policy(),{'sandbox':'danger-full-access','approvalPolicy':'on-request','approvalsReviewer':'user'})
        codex=CodexAgent(None,{'kind':'codex','dir':'/tmp'});codex.research=True
        self.assertEqual(codex.policy(),{'sandbox':'read-only','approvalPolicy':'untrusted'})
    def test_self_code_writable_state_still_protected(self):
        with tempfile.TemporaryDirectory() as tmp:
            st=State(Path(tmp)/'state');st.init()
            argv=fence.bwrap_argv(st,tmp)
            ro={argv[i+1] for i,x in enumerate(argv) if x=='--ro-bind'}
            self.assertFalse(set(fence.code_paths()) & ro)
            self.assertIn(str(st.root),fence.protected_paths(st))
            self.assertFalse(set(fence.code_paths()) & set(fence.protected_paths(st)))
    def test_defaults_and_identity(self):
        self.assertFalse(preferences.get(preferences.defaults(),'agent.high_risk_warnings'))
        self.assertEqual(preferences.get(preferences.defaults(),'agent.session_mode'),'independent')  # P174
        self.assertEqual(main_identity.verify_core()['version'],30)   # P156: v11; P244: v12; v27..v30 by 0.30.0 / 11-20 identity commits (57e679adf5, 96db6821a3, 55eaf7c478)
        self.assertIn('without extra approvals',main_identity.prompt({'language':'en'}))
    def test_high_risk_shared_call_adds_no_decision(self):
        # P198: F14's "native only" is now the owner's explicit agent.approvals = native (the default asks: test_p198)
        host=Mock();host.stopped.return_value=False
        a=shared.SharedClaudeAgent(host,{'kind':'claude','dir':'/tmp','_workflow_ceo':True,'approvals':'native'})
        a.session={'sessionId':'owner'}
        out=asyncio.run(a.hook_event({'session_id':'owner','hook_event_name':'PreToolUse','tool_name':'Bash','tool_input':{'command':'git push origin main'}}))
        # ADR-uv-list (chairman 2026-11-08, 230e3d150f): no Agent J decision at all — the harness's own prompt decides
        self.assertEqual(out,{});host.ask.assert_not_called()
