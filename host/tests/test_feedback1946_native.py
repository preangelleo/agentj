"""Native-call holder, real bwrap/UDS, actual Host privacy and signed fixture answers.

0311 always-send (ADR-0311b): native admission of `agentj support …` is retired (owner_broker.feedback_applicable() is
False); its tests were removed — sending from any session is covered by test_0311_support_always_send.py. What stays:
the fenced update card, the private-binding refusal and the inert command grammar."""
import _hermetic  # noqa: F401
import asyncio
import json
import os
from pathlib import Path
import shutil
import sys
import unittest
from unittest.mock import patch
from agentj import approval_material, approval_review, privacy, support
from agentj.compose import Send
import test_stella_codex_children as stella_fixtures


WORKER = r'''
import subprocess,sys,json
oldcode='import sys,json,subprocess; print("ready",flush=True)\nfor line in sys.stdin:\n r=json.loads(line); p=subprocess.run(r["argv"],env=r["env"],capture_output=True,text=True); print(json.dumps({"exit":p.returncode,"out":p.stdout,"stderr":bool(p.stderr)}),flush=True)'
old=subprocess.Popen([sys.executable,'-c',oldcode],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
old.stdout.readline()
print('ready',flush=True)
while line:=sys.stdin.readline():
 r=json.loads(line)
 if r.get('op')=='stop':break
 if r.get('op')=='old':
  old.stdin.write(json.dumps(r)+'\n');old.stdin.flush();print(old.stdout.readline().strip(),flush=True)
 else:
  p=subprocess.run(r['argv'],env=r['env'],capture_output=True,text=True)
  print(json.dumps({'exit':p.returncode,'out':p.stdout,'stderr':bool(p.stderr)}),flush=True)
old.terminate();old.wait()
'''


@unittest.skipUnless(sys.platform == 'linux' and shutil.which('bwrap'), 'requires Linux bwrap')
class NativeFeedback(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.f = stella_fixtures.RealHost('test_child_danger_real_signed_card_after_parent_done')
        await self.f.asyncSetUp()
        self.addCleanup(self.f.doCleanups)
        self.h, self.a = self.f.h, self.f.agent
        self.a.kind = "codex"  # RealHost copies attributes from a Claude fixture.
        self.root = Path(self.h.agent_cfg['dir'])
        from agentj import peer_service
        self.h.peers = peer_service.PeerService(self.h)
        self.broker = self.h.peers.xfer.broker
        self.worker = await asyncio.create_subprocess_exec(shutil.which('bwrap'), '--dev-bind','/','/',
            '--unshare-pid','--as-pid-1','--proc','/proc',sys.executable,'-c',WORKER,
            stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
        self.assertEqual(await self.worker.stdout.readline(),b'ready\n')
        self.a.proc = self.worker
        self.a.cfg['fence'] = True
        self.a.cfg['dir'] = str(self.root)
        self.h.agent_cfg = self.a.cfg
        self.h.busy.set_context('feedback-native',harness='codex',cwd=str(self.root),pid=self.worker.pid)
        self.proof_rows=[]
        original_scope=approval_material._direct_scope
        def observe_scope(host,peer,**kw):
            result=original_scope(host,peer,**kw)
            if host is self.h:self.proof_rows.append({'kind':result.get('kind') if result else None})
            return result
        observer=patch.object(approval_material,'_direct_scope',side_effect=observe_scope)
        observer.start();self.addCleanup(observer.stop)
        receipt=getattr(self.broker,'feedback_receipt',None)
        if receipt is not None:
            def observed_receipt(req,peer):
                observe_scope(self.h,peer)
                return receipt(req,peer)
            receipt_observer=patch.object(self.broker,'feedback_receipt',side_effect=observed_receipt)
            receipt_observer.start();self.addCleanup(receipt_observer.stop)
        # A later real held owner task: the native PID1 now predates this Send.
        await asyncio.sleep(.03)
        page = self.h.hist_add({'k':'phone','dev':self.f.ph.did,'name':'Synthetic owner','text':'Submit a synthetic feedback probe'},'','done')
        self.send = Send(self.f.ph.did,'feedback-probe',page['id'],text='Synthetic feedback task',source={'kind':'phone','role':'owner'})
        self.send.approval_origin = approval_review.remember(self.h,page,self.send.source)
        self.a.cur_send = self.send
        self.h.cur_turn = page['id']
        self.h.peers.xfer.begin_execution(self.send)
        self.h.ask_ttl = 10
        self.calls = []
        outer = self
        class Channel:
            signed = True
            st = outer.h.st
            def send(self,fields):
                outer.calls.append(fields)
                return 201,{'thread':'st_'+'a'*22,'seq':1}
        self.channel_patch = patch.object(support,'channel_for',return_value=Channel())
        self.channel_patch.start();self.addCleanup(self.channel_patch.stop)
        self.review_patch = patch.object(privacy,'layer2',return_value=privacy.Verdict('ok'))
        self.backend = self.review_patch.start();self.addCleanup(self.review_patch.stop)
        await self.h.elevate.start()

    async def asyncTearDown(self):
        await self.h.elevate.stop()
        if self.worker.returncode is None:
            self.worker.stdin.write(b'{"op":"stop"}\n');await self.worker.stdin.drain()
            await asyncio.wait_for(self.worker.wait(),3)
        await self.f.asyncTearDown()

    async def test_fenced_owner_update_opens_one_version_bound_phone_card(self):
        from agentj import update
        approval_material.turn_start(self.h, self.send)
        await asyncio.sleep(.035)
        with patch.object(update, 'check', return_value={'status':'newer', 'latest':'1.2.3'}):
            for _ in range(2):
                result = await self.update_offer()
                self.assertTrue(result['ok'], result)
                self.assertEqual(self.h.upg['target'], '1.2.3')
                self.assertEqual(result['id'], self.h.upg['id'])
            self.assertEqual(result['card'], 'reused')
            self.a.cur_send = None
            self.assertFalse((await self.update_offer())['ok'])

    async def update_offer(self):
        env = {'PATH':os.environ['PATH'], 'HOME':str(self.root), 'AGENTJ_ELEVATE_SOCK':str(self.h.elevate.sock_path),
               'PYTHONPATH':str(Path(__file__).resolve().parents[1]), 'AGENTJ_STATE_DIR':str(self.h.st.root)}
        code = ("from agentj import elevate; import json,os; "
                "print(json.dumps(elevate.client_request(None,{'t':'upgrade','op':'phone_offer','version':'1.2.3'},"
                "5,path=os.environ['AGENTJ_ELEVATE_SOCK'])))")
        self.worker.stdin.write((json.dumps({'argv':[sys.executable,'-c',code],'env':env})+'\n').encode())
        await self.worker.stdin.drain()
        return json.loads(json.loads(await asyncio.wait_for(self.worker.stdout.readline(),7))['out'])

    async def test_private_binding_and_client_source_fields_cannot_select_authority(self):
        from agentj import host_diagnostics
        from agentj.feedback_native import canonical
        req={'t':'host_diagnostics','op':'support','kind':'report','text':'Synthetic feedback','wait':0}
        self.assertIsNone(canonical({**req,'origin':{'verified':True}}))
        self.assertIsNone(canonical({**req,'_support_binding':True}))
        denied=host_diagnostics.execute(self.h.st,req,_support_binding=True)
        self.assertEqual(denied['exit'],3)
        self.assertEqual(self.calls,[])


class Grammar(unittest.TestCase):
    def test_only_closed_literal_wait_zero_profile(self):
        from agentj.feedback_native import command as parse
        for c in ('agentj support feedback safe', "agentj support feedback 'safe' --wait 0",'agentj support report --file draft.txt --wait 0'):
            self.assertIsNotNone(parse('Bash',{'command':c},'/tmp'))
        for c in ('agentj support ask safe','agentj support feedback safe --wait 10',
                  'agentj support feedback $BODY --wait 0','agentj support feedback safe --wait 0; echo later'):
            self.assertIsNone(parse('Bash',{'command':c},'/tmp'))
