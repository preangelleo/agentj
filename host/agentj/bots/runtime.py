"""Resident visitor transport: separate /b/ socket, metadata leases, host-only model.

Never feeds visitor plaintext into the owner's decoder, harness or approvals. Owner
write-tool cards are constructed from registered definitions by the host, not visitor frames.
"""
import asyncio
import contextlib
import hashlib
import json
import secrets
import struct
import time
from websockets.asyncio.client import connect
from .. import cloud,wire
from ..poll_backoff import Backoff, response_delay
from .store import BotError,canonical
from .visitor import VisitorSession,public
from .engine import Engine,UNAVAILABLE

ISSUER=wire.unb64u('XwR9RvhcZ3uFFDthatG1_eDojDdyYPyDHIWwxFOeeTQ')
RENEW_EVERY=60
VISITOR_IDLE=1800
LEGACY_RECONNECT=240
# A registration the cloud refuses (409, 403, 404 …) stays refused until something changes: at most this far apart.
REFUSED_CAP=3600

class Runtime:
    def __init__(self,manager):
        self.manager=manager;self.host=manager.host;self.seated=True;self.tasks={};self.active={};self.stopping=False;self.epochs={};self.synced={};self.pruned=0;self.telegram_tasks={};self.telegram_epochs={};self.telegram_targets={}
        self.knowledge_tasks={}
        self.registration_tasks={};self.registration_backoffs={};self.registration_tickets={}
        self.refusals={};self.linked=None   # bot -> (the epoch the cloud refused, its own waits); the seat and account link it was asked with
        self.owner_guest=None
    def seat_ok(self):
        f=getattr(self.host,'seat_refusal',None)
        try:return not (f and f('bots'))
        except Exception:return True
    def engine(self):
        agent=self.host.agent
        return Engine(self.manager.state(),getattr(agent,'kind',None) or (self.host.agent_cfg or {}).get('kind'),agent.cur_model() if agent and hasattr(agent,'cur_model') else None,approve=self.manager.approve,handoff=self.manager.handoff,alert=self.manager.alert)
    async def run(self):
        try:
            while not self.stopping:
                # No bot disk state and no bound seat: don't create a database or call an external service.
                configured=self.host.st.root/'bots'/'bots.sqlite3'
                bots=self.manager.state().listing(include_removed=True) if configured.exists() else []
                if configured.exists() and time.monotonic()-self.pruned>=3600:self.manager.state().prune();self.pruned=time.monotonic()
                seated=self.seat_ok()
                if seated!=self.seated:self.host.st.log('bots',outcome='seat_resumed' if seated else 'seat_paused');self.seated=seated
                link=cloud.read_cloud(self.host.st);link=(seated,link and (link.get('host_id'),link.get('linked_at')))
                if link!=self.linked:self.linked=link;self.refusals.clear()
                wanted={b['id'] for b in bots if b['enabled'] and not self.manager.state().lifecycle(b['id'])['removed']} if seated and cloud.read_cloud(self.host.st) and not self.host.stopped() else set()
                for bid in list(self.tasks):
                    if bid not in wanted or self.tasks[bid].done() or self.epochs.get(bid)!=self.manager.state().lifecycle(bid)['epoch']:
                        self.tasks[bid].cancel();await asyncio.gather(self.tasks.pop(bid),return_exceptions=True)
                telegram_wanted={b['id'] for b in bots if b['enabled'] and b['telegram']['enabled'] and not self.manager.state().lifecycle(b['id'])['removed']} if seated and cloud.read_cloud(self.host.st) and not self.host.stopped() else set()
                for bid in list(self.telegram_tasks):
                    if bid not in telegram_wanted or self.telegram_tasks[bid].done() or self.telegram_epochs.get(bid)!=self.manager.state().lifecycle(bid)['epoch']:
                        self.telegram_tasks[bid].cancel();await asyncio.gather(self.telegram_tasks.pop(bid),return_exceptions=True)
                        for key in list(self.telegram_targets):
                            if key[0]==bid:self.telegram_targets.pop(key,None)
                for bid in telegram_wanted:
                    if bid not in self.telegram_tasks:
                        from .telegram import Channel
                        try:channel=Channel(self,bid)
                        except BotError:continue
                        self.telegram_epochs[bid]=channel.epoch;self.telegram_tasks[bid]=asyncio.create_task(channel.run())
                if seated and cloud.read_cloud(self.host.st):
                    for b in bots:
                        bid=b['id'];epoch=self.manager.state().lifecycle(bid)['epoch']
                        # A removal the cloud has accepted (durable, per epoch) is final there: no minute re-registration.
                        # Unreadable / unsaved acceptance = not settled = keep registering.
                        try:
                            if self.manager.state().removal_settled(bid):continue
                        except Exception:pass
                        if self.synced.get(bid,(0,0))[0]!=epoch or time.monotonic()-self.synced.get(bid,(0,0))[1]>=60:
                            try:await self.register(bid);self.synced[bid]=(epoch,time.monotonic())
                            except Exception:self.host.st.log('bots',outcome='registration_unavailable')
                for bid in list(self.knowledge_tasks):
                    if bid not in wanted:
                        self.knowledge_tasks[bid].cancel();await asyncio.gather(self.knowledge_tasks.pop(bid),return_exceptions=True)
                for bid in wanted:
                    if bid not in self.knowledge_tasks or self.knowledge_tasks[bid].done():
                        from .knowledge import Knowledge
                        self.knowledge_tasks[bid]=asyncio.create_task(Knowledge(self.manager.state(),bid).resync())
                    if bid not in self.tasks:
                        self.epochs[bid]=self.manager.state().lifecycle(bid)['epoch'];self.tasks[bid]=asyncio.create_task(self.serve_bot(bid))
                await asyncio.sleep(2)
        finally:
            for task in self.knowledge_tasks.values():task.cancel()
            await asyncio.gather(*self.knowledge_tasks.values(),return_exceptions=True)
            if self.owner_guest is not None:await self.owner_guest.close();self.owner_guest=None
            for task in self.telegram_tasks.values():task.cancel()
            await asyncio.gather(*self.telegram_tasks.values(),return_exceptions=True);self.telegram_tasks.clear();self.telegram_targets.clear()
            for task in self.tasks.values():task.cancel()
            await asyncio.gather(*self.tasks.values(),return_exceptions=True);self.tasks.clear()
    def telegram_guest(self,bot_id,send):
        """P297: the bot attached to the owner's own Telegram bot (config telegram.owner_bot, enabled, not removed), as a
        GuestChannel — or None: the switch is off, the bot is paused/removed, Stop everything is on, or no bot exists."""
        configured=self.host.st.root/'bots'/'bots.sqlite3'
        if not configured.exists() or self.host.stopped():return None
        store=self.manager.state()
        wanted=next((b['id'] for b in store.listing() if b['enabled'] and b['telegram'].get('owner_bot') is True),None)
        ch=self.owner_guest
        if ch is not None and (ch.bid!=wanted or ch.bot_id!=bot_id or not ch.enabled()):
            # the old channel's waiting turns end with enabled() False: nothing more is sent from them
            self.owner_guest=ch=None
        if wanted is None:return None
        if ch is None:
            from .telegram import GuestChannel
            ch=self.owner_guest=GuestChannel(self,wanted,bot_id,send)
        return ch
    async def register(self,bid):
        epoch=self.manager.state().lifecycle(bid)['epoch']
        cached=self.registration_tickets.get(bid)
        if cached and cached[1]==epoch and time.monotonic()-cached[2]<60:
            return cached[:2]
        task=self.registration_tasks.get(bid)
        if task is None or task.done():
            backoff=self.registration_backoffs.setdefault(bid,Backoff())
            # Every save by the owner is a new epoch: a refusal of the old one does not hold it back.
            refused=self.refusals.get(bid)
            if refused and refused[0]!=epoch:refused=None;del self.refusals[bid]
            if backoff.remaining() or refused and refused[1].remaining():raise BotError('registration_unavailable')
            task=asyncio.create_task(self._register_attempt(bid,backoff))
            # Shield HTTP work from one caller cancelling; all entry points share this flight.
            task.add_done_callback(lambda done: None if done.cancelled() else done.exception())
            self.registration_tasks[bid]=task
        result = await asyncio.shield(task)
        if result[1] != self.manager.state().lifecycle(bid)['epoch']:
            raise BotError('registration_unavailable')
        return result
    async def _register_attempt(self,bid,backoff):
        try:
            ticket,epoch=await self._register_request(bid,backoff)
        except (cloud.CloudError,TimeoutError,OSError):
            backoff.failed()
            raise
        self.registration_tickets[bid]=(ticket,epoch,time.monotonic())
        backoff.reset();self.refusals.pop(bid,None)
        return ticket,epoch
    async def _register_request(self,bid,backoff):
        store=self.manager.state();c=store.get(bid);now=int(time.time());life=store.lifecycle(bid);epoch=life['epoch']
        manifest={'bot':bid,'host':wire.b64u(public(self.host.sk)),'epoch':epoch,'expires':now+300,'slug':c['slug'],'title':c['title'],
                  'description':c['description'],'language':c['language'],'enabled':c['enabled'],'status':'removed' if life['removed'] else 'enabled' if c['enabled'] else 'paused','embed_origins':c['embed_origins'],'widget':c['widget']}
        signature=wire.b64u(self.host.sk.sign(b'agentjarvis/bot-manifest-v1\n'+canonical(manifest).encode()))
        inner={'v':1,'t':'bots_register','channel':self.host.channel,'ts':now,'seq':time.time_ns()//1000000,'manifest':manifest,'manifest_sig':signature}
        from ..reporter import in_daemon_thread
        code,value=await in_daemon_thread(cloud.post_json,cloud.api_url(self.host.st)+'/v1/host/bots/register',cloud.envelope('agentjarvis-host-bots-register-v1',inner,self.host.sk))
        if code!=200 or not isinstance(value.get('host_ticket'),dict):
            backoff.failed(cloud.status_class(code),response_delay(code,value))
            if code!=429 and code<500:
                kept=self.refusals.get(bid)
                if not kept or kept[0]!=epoch:kept=self.refusals[bid]=(epoch,Backoff(cap=REFUSED_CAP,clock=lambda:time.monotonic()))
                kept[1].failed()
            raise BotError('registration_unavailable')
        if manifest['status']=='removed':
            # Exactly the manifest the cloud just accepted. A failed write only costs another registration next minute.
            try:store.removal_reported(bid,epoch)
            except Exception:self.host.st.log('bots',outcome='removal_report_unsaved')
        return value['host_ticket'],epoch
    async def serve_bot(self,bid):
        while not self.stopping:
            try:
                ticket,epoch=await self.register(bid)
                url=self.host.cfg['relay'].rstrip('/')+'/b/'+bid+'/h'
                async with connect(url,max_size=16405,ping_interval=20,open_timeout=15) as ws:
                    hello=json.loads(await asyncio.wait_for(ws.recv(),10));challenge=hello['challenge'];renewable=hello.get('renew')==1
                    if not isinstance(challenge,str) or len(challenge)>64:raise BotError('relay_challenge')
                    proof=wire.b64u(self.host.sk.sign(('agentjarvis/bot-relay-host-v1\n'+bid+'\n'+challenge).encode()))
                    await ws.send(json.dumps({'ticket':ticket,'proof':proof}))
                    sessions={};seen={};jobs=set();send_lock=asyncio.Lock()
                    async def send(cid,data):
                        async with send_lock:await ws.send(bytes([1])+struct.pack('>I',cid)+data)
                    async def disconnect(cid):
                        async with send_lock:await ws.send(bytes([2])+struct.pack('>I',cid))
                    async def refresh_lease():
                        while True:
                            await asyncio.sleep(RENEW_EVERY)
                            # A failed registration is retried next round; the relay closes the socket at expiry and we reconnect.
                            try:fresh,current=await self.register(bid)
                            except Exception:continue
                            if current!=epoch:await ws.close();return
                            if not renewable:continue
                            now=time.monotonic()
                            for c in [c for c in seen if c not in sessions]:seen.pop(c,None)
                            claim=fresh.get('claim') if isinstance(fresh,dict) else None
                            until=claim.get('expires') if isinstance(claim,dict) else None
                            async with send_lock:
                                await ws.send(json.dumps({'renew':fresh}))
                                for cid in [c for c in sessions if now-seen.get(c,0)<=VISITOR_IDLE]:
                                    # The visitor's own session follows the same renewed admission as its relay socket.
                                    if type(until) is int:sessions[cid][0].expires=max(sessions[cid][0].expires,until)
                                    await ws.send(bytes([3])+struct.pack('>I',cid))
                    lease=asyncio.create_task(refresh_lease())
                    async def handle(cid,session,cap,obj):
                        try:
                            store=self.manager.state();store.authenticate(bid,session.visitor,cap)
                            if obj['t']=='say':result=await self.engine().reply(bid,session.visitor,cap,obj['r'],obj['text'])
                            elif obj['t']=='identity':store.set_identity(bid,session.visitor,obj['identity']);result={'status':'identity_saved'}
                            elif obj['t'] in ('email_contact','email_verify'):
                                from .contact import contact,verify
                                if obj['t']=='email_contact':
                                    contact(store,bid,session.visitor,obj['email'])
                                    await self.manager.handoff(bid,session.visitor,obj['r'])
                                else:verify(store,bid,session.visitor,obj['code'])
                                result={'status':'contact_saved','text':'Contact saved; the owner must approve a verification email. / 联系方式已保存，验证邮件须主人批准。' if obj['t']=='email_contact' else 'Email verified / 邮箱已验证'}
                            else:
                                from .policy import phrase
                                await self.manager.handoff(bid,session.visitor,obj['r']);result={'status':'human_requested','text':phrase(store.get(bid),'handoff_sent')}
                        except BotError as error:
                            from .policy import phrase
                            why=str(error);c=self.manager.state().get(bid)
                            result={'status':'refused','text':phrase(c,'outside_hours' if why=='outside_hours' else 'limit' if why in ('minute_limit','message_limit','token_limit') else 'unavailable')}
                            if why in ('minute_limit','busy','session_busy'):result.update(status='queued',retry_after=60 if why=='minute_limit' else 1)
                        except Exception:result={'status':'refused','text':UNAVAILABLE}
                        with contextlib.suppress(Exception):await send(cid,session.cipher.seal({'t':'reply','r':obj.get('r','') if 'obj' in locals() else '',**result}))
                    try:
                        # Host relay ticket has finite TTL: renewed in place when the relay supports it, else reconnect (new proof, session keys cleared).
                        async with asyncio.timeout(None if renewable else LEGACY_RECONNECT):
                            async for raw in ws:
                                if not isinstance(raw,bytes) or len(raw)<5:raise BotError('relay_frame')
                                op,cid=raw[0],struct.unpack('>I',raw[1:5])[0]
                                if op==0:
                                    if len(sessions)>=16:await disconnect(cid);continue
                                    session=VisitorSession(bid,epoch,self.host.sk,ISSUER)
                                    try:answer=session.accept(json.loads(raw[5:]))
                                    except Exception:await disconnect(cid);continue
                                    vid,cap=self.manager.state().admit_visitor(bid,session.visitor);session.visitor=vid
                                    sessions[cid]=(session,cap);seen[cid]=time.monotonic();self.active[(bid,vid)]=(cid,session,send)
                                    await send(cid,canonical(answer).encode())
                                    from .policy import phrase
                                    c=self.manager.state().get(bid)
                                    await send(cid,session.cipher.seal({'t':'config','limits':c['limits'],'widget':c['widget'],'welcome':c['widget']['welcome'] or phrase(c,'welcome'),'link_domains':c['outbound']['link_domains'],'handoff_email':c['handoff']['email_enabled']}))
                                elif op==1 and cid in sessions:
                                    session,cap=sessions[cid]
                                    try:obj=session.decode(raw[5:])
                                    except BotError:
                                        self.active.pop((bid,session.visitor),None);sessions.pop(cid,None);await disconnect(cid);continue
                                    seen[cid]=time.monotonic()
                                    if len(jobs)>=20:
                                        await send(cid,session.cipher.seal({'t':'reply','r':obj['r'],'status':'refused','text':UNAVAILABLE}));continue
                                    task=asyncio.create_task(handle(cid,session,cap,obj));jobs.add(task);task.add_done_callback(jobs.discard)
                                elif op==2 and cid in sessions:
                                    session,_=sessions.pop(cid);self.active.pop((bid,session.visitor),None)
                                else:raise BotError('relay_frame')
                    finally:
                        lease.cancel();await asyncio.gather(lease,return_exceptions=True)
                        for task in jobs:task.cancel()
                        await asyncio.gather(*jobs,return_exceptions=True)
                        for session,_ in sessions.values():self.active.pop((bid,session.visitor),None)
            except asyncio.CancelledError:raise
            except Exception:
                self.host.st.log('bots_transport',bot=bid,result='unavailable')
                await asyncio.sleep(10)
    async def deliver(self,bid,vid,rid,result):
        target=self.active.get((bid,vid))
        if not target:
            telegram=self.telegram_targets.get((bid,vid))
            if not telegram:return False
            channel,chat=telegram
            if not channel.enabled():return False
            await channel.deliver(chat,result)
            return True
        cid,session,send=target
        await send(cid,session.cipher.seal({'t':'reply','r':rid,**result}));return True
