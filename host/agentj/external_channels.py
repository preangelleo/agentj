"""P501b: requests held for owner mail / Telegram, and the external channels' plan.

Authentication remains in each adapter. Held requests reuse WeChat's signed,
expiring proposal/claim machinery.
"""
from __future__ import annotations
import asyncio
from .wechat import WeChat
from .channel_avatar import choose, openrouter_bound


class ExternalChannels(WeChat):
    def __init__(self, host, **kwargs):
        super().__init__(host, namespace='external', **kwargs)

    async def select(self, req):
        from .channel_plans import inventory
        source = getattr(getattr(getattr(self.h, 'agent', None), 'cur_send', None), 'source', None)
        if not isinstance(source, dict) or source.get('kind') != 'phone' or source.get('role') != 'owner':
            return {'ok': False, 'why': 'owner_phone_required'}
        usable = await asyncio.to_thread(inventory)
        wanted = req.get('id')
        free_model = None
        if wanted in ('free', '免费'):
            from .binaries import resolve
            exe = resolve('opencode')['path']
            from .channel_free import option
            return {'ok':False, **await asyncio.to_thread(option, exe)}
        # Merely having a global environment variable is not a bound route. The
        # existing native configuration and provider login must both be present.
        bound = await asyncio.to_thread(openrouter_bound, self.h)
        try:
            config = choose(wanted, self.h.agent_cfg or {}, usable, free_model=free_model,
                            router_bound=bound, model=req.get('model'))
        except ValueError as e:
            return {'ok': False, 'why': str(e)}
        receipt = {}
        target = {'op':'avatar','config':config}
        try:
            if not await self.approval('更换外部通道分身套餐 / Change external-channel plan: ' + str(wanted),
                                       target,pk=False,receipt=receipt):
                return {'ok':False,'why':'denied'}
            await self.sessions.stop_all()
            if getattr(self.h,'wechat',None):
                await self.h.wechat.sessions.stop_all()
            if not self.consume_approval(receipt,target):return {'ok':False,'why':'approval_changed'}
            if getattr(self.h,'wechat',None):
                self.h.wechat.store.data['sessions'] = {}
                self.h.wechat.store.save()
            self.store.data['avatar'] = {'asked':True, **({} if wanted == 'shared' else {'config':config})}
            self.store.data['sessions'] = {}
            self.store.save()
            return {'ok':True,'kind':config.get('kind'),'model':config.get('model')}
        finally:self.discard_approval(receipt)

    def admitted(self, record):
        admission = record.get('admission') or {}
        if record.get('source') == 'mail':
            from .mail import read_config, _same
            cfg = read_config(self.h.st)
            return (cfg['enabled'] and cfg['generation'] == admission.get('generation') and
                    any(_same(row['addr'], admission.get('addr', '')) and row['role'] == 'owner' for row in cfg['allow']))
        if record.get('source') == 'telegram':
            from .telegram import configuration
            cfg = configuration(self.h.st)
            return bool(cfg) and all(cfg.get(k) == admission.get(k) for k in ('owner_id','key_env','generation'))
        return False

    async def claim(self, rid, **kwargs):
        record = self.store.data['records'].get(rid)
        if not record or not self.admitted(record):
            return {'ok':False, 'why':'channel_revoked'}
        return await super().claim(rid, **kwargs)

    async def run(self):
        for record in self.store.data['records'].values():
            if record['state'] == 'processing':
                record['state'] = 'pending'
        self.store.save()
        while not self.closed:
            if not self.h.stopped():
                if any(r['state'] == 'pending' and r['until'] <= self.clock() for r in self.store.data['records'].values()):
                    self.store.expire()
                for record in self.store.data['records'].values():
                    self.open_card(record)
            await asyncio.sleep(1)
