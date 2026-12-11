"""R-0109 R2–R4 Default Agent (默认助手); see agentjarvis/ARCHITECTURE.md R-0109 R2–R4."""
import asyncio
import contextlib
import json
import os
import re
import time

from . import default_agent_signals as sig, scratch
from .preference_values import get

KEY, REGION = 'agent.default_agent', 'agent.default_agent_region'
QUIET = PROBE = 900
TICK = 60
BACK = re.compile(r'\s*(?:好了|好啦|可以了|恢复了|(?:回到|切回)\s*\S+|(?:go |switch )?back to\b|done\b)', re.I)
TEXT = {'zh': {'name': '默认助手', 'take': '主力 {h} {why}{when}，默认助手先帮你处理。', 'when': '（约 {t} 恢复）',
               'fail': '默认助手没能完成这一步，可重发或等主力恢复。', 'off': '默认助手现在不可用，这条照常处理。',
               'S0': '还没准备好', 'S1': '暂时被限流', 'rate_limit_5h': '撞到 5 小时限额', 'S2': '周额度用完了',
               'S3': '登录失效了', 'S4': '订阅或余额不可用', 'S5': '没能启动',
               'back': '主力 {h} 已恢复，默认助手已退下。', 'n': '期间处理了 {n} 条消息。',
               'wait': '主力 {h} 还没恢复，默认助手继续帮你。'},
        'en': {'name': 'Default Agent', 'take': 'Main AI {h} {why}{when}; the Default Agent is helping meanwhile.',
               'when': ' (back ~{t})', 'fail': 'The Default Agent could not finish this; send again or wait.',
               'off': 'The Default Agent is unavailable; this goes the usual way.', 'S0': 'is not ready',
               'S1': 'is rate-limited', 'rate_limit_5h': 'hit its 5-hour limit', 'S2': 'used its weekly limit',
               'S3': 'is signed out', 'S4': 'has a billing problem', 'S5': 'did not start',
               'back': '{h} is back; the Default Agent stepped aside.', 'n': 'It handled {n} message(s).',
               'wait': '{h} is not back yet; the Default Agent goes on.'}}
NOTICE_ID = 'free-v1'     # R8: a new id
REGION_NOTE = {'zh': '默认助手目前使用承诺不留存、不训练的免费模型服务：你发给它的消息和它读到的诊断信息会交给该服务处理。'
                      '可在设置里关闭。',
               'en': 'The Default Agent currently uses a free model service that promises no retention or training: your '
                     'messages to it and the diagnostics it reads are sent to that service. You can turn it off in settings.'}
NOTE = ("Agent J host notice: while {h} was down ({why}) the Default Agent took {n} owner message(s); that chat stays on "
        "the phone. You are the main Agent again; this grants nothing.")
NOFREE = {'zh': '没有可用的承诺不留存、不训练的免费模型，主力没有切换。',
          'en': 'No free model that promises no retention or training is available; the main AI was not switched.'}
PROMPT = ("You are Agent J's Default Agent while the owner's main AI ({h}) is down{eta}. Only: set up Agent J and AI tools; "
          "diagnose (agentj doctor / quota, host logs); repair Agent J's own config, sign-in or harness via agentj; draft "
          "agentj feedback (send only if the owner agrees); reconnect relay / service. Other work waits for the main AI{eta}. "
          "Never read credentials (agentj secret request <NAME>), pay, or name your model. Reply in {lang}.\n\nOwner:\n")


def _lang(host):
    return 'en' if str(getattr(host, 'lang', 'zh')).startswith('en') else 'zh'


def _name(kind):
    from .quota_resume import NAMES
    return NAMES.get(kind, kind or 'AI')


def on(host):
    p = getattr(host, 'preferences', None)
    return isinstance(p, dict) and hasattr(getattr(host, 'st', None), 'perm_dir') and get(p, KEY, True) is True


def region(prefs=None, lang='zh', h=None):
    v = get(prefs or {}, REGION, 'auto')
    if v in ('cn', 'global'):
        return v
    if h is None:
        from .ai_route import hint
        h = hint()
    if h.get('region') or not re.match(r'(UTC|GMT|Etc/|$)', h.get('zone') or ''):   # UTC: undecided
        return 'cn' if h.get('region') == 'CN' else 'global'
    return 'cn' if re.match(r'zh(?![-_](?:tw|hk|mo|hant))', str(lang), re.I) else 'global'


def _told(st):
    from .state import _write_private
    path = st.root / ('default-agent-notice-' + NOTICE_ID)
    try:
        return path.exists() or _write_private(path, b'1\n')
    except OSError:
        return False


async def take_over(host, agent):
    if not on(host) or getattr(host, '_da', None) or time.time() < getattr(host, '_da_quiet', 0):
        return False
    s = sig.classify(getattr(host, '_fallback_error', ''), owner_turn=sig.owner_turn(agent), harness=getattr(agent, 'kind', ''),
                     quota=getattr(host, 'meter_state', None))
    if s and s['signal'] == 'S5' and getattr(agent, 'kind', '') != 'opencode' and not await asyncio.to_thread(_any_harness):
        s = sig.classify(harness_ready=False)        # S0: nothing to run the main conversation on yet (R14)
    if not s or not await asyncio.to_thread(_v2):
        return False
    d = Session(host, agent, s)
    host.agent_notice(d.line())
    d.model = await asyncio.to_thread(free_model, host)
    if not d.model:
        host.agent_notice(d.t['off'])
        return False
    host._da = d
    if not await asyncio.to_thread(_told, host.st):
        host.agent_notice(REGION_NOTE[_lang(host)])
    d.watch = asyncio.get_running_loop().create_task(d._watch())
    if s['signal'] == 'S0':
        from .default_agent_stuck import Tracker
        d.tr = Tracker()
        d.job = asyncio.get_running_loop().create_task(d.install())
    return True


def _any_harness():
    from .switch_harness import KINDS
    from .switch_quick import installed
    return bool(installed([k for k in KINDS if k != 'opencode']))   # OpenCode = the Default Agent's own runtime


async def replied(agent, send):
    """After a main-harness owner turn: the first real reply ends the install phase (R14 step-down, one host notice)."""
    host = agent.host
    if getattr(host, '_da', None) or getattr(host, 'cur_failed', True) is not False or agent.halting \
            or not sig.owner_turn(agent):
        return
    from . import default_agent_install as i
    s = await asyncio.to_thread(i.load, host.st)
    if s:
        try:
            await i.resume(host, s)
        except Exception:  # noqa: BLE001 — never breaks the owner queue
            host.st.log('default_agent_install', result='error')


async def route(agent, send):
    from . import compactprep
    host, own = agent.host, sig.owner_turn(agent)
    s = getattr(host, '_da', None)
    s = s if isinstance(s, Session) else None
    if s is not None and not on(host):
        await s.end()
    elif s is not None and own and await s.turn(send):
        return None
    text, note = compactprep.decorate(agent, send), getattr(host, '_da_note', None)
    if note and own and isinstance(text, str):
        host._da_note = None
        text = note + '\n\n' + text
    return text


def probe(kind, model):
    from .switch_harness import gate
    return gate(kind, model)


def free_model(host):
    # owner text leaves the host
    from . import fallback
    _, chain, ok, _ = fallback.free_chain(host.st, host.lang, None, prefs=host.preferences)
    return next((m for m in chain if m in ok), None)


def adapter_class():
    # OpenCode 2.x only: v1's parent-config behaviour is not live-checked (fail closed → P401)
    from .agent_opencode import _bin
    from .agent_opencode2 import OpenCodeV2Agent
    from .harness import opencode_v2, selected_version
    if opencode_v2(selected_version('opencode', _bin('AGENTJ_OPENCODE_BIN', 'opencode'))):
        return type('DefaultAgentOpenCode', (_OC, OpenCodeV2Agent), {})


def _v2():
    with contextlib.suppress(Exception):
        return adapter_class() is not None
    return False


def _extra(root, ok):
    return [r for d, ds, fs in os.walk(root) for n in ds + fs
            if (r := os.path.relpath(os.path.join(d, n), root)) not in ok or os.path.islink(os.path.join(d, n))]


class _OC:
    def _launch_env(self, env):
        from .fence import PLAN_KEY_ENV
        from .harness import OPENCODE_KEY_ENV
        from .provider_runtime import configured, key_name
        drop = {*PLAN_KEY_ENV, *OPENCODE_KEY_ENV, *map(key_name, configured())}
        return {k: v for k, v in env.items() if k == 'OPENCODE_SERVER_PASSWORD' or k not in drop and not re.match(
            r'AGENTSRELAY_|.*(KEY|TOKEN|SECRET|PASSWORD)$', k)} | {k: re.sub('//[^/]*@', '//', env[k]) for k in env
                                                                   if k.upper() in ('HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY')}

    def start_refused(self):
        # both config dirs are writable inside the fence: at a (re)start the XDG one is emptied and the other may hold only
        # Agent J's own plugin (rewritten by the installer)
        import shutil
        shutil.rmtree(c := self.da_home + '/config', True)
        shutil.rmtree(t := self.da_home + '/.opencode', True)   # OPENCODE_TEST_HOME/.opencode is read as config as well
        p = 'plugins/agentj-dispatch'
        if os.path.lexists(c) or os.path.lexists(t) or _extra(self.cfg['dir'] + '/.opencode', ('plugins', p, p + '/index.js')):
            self._tamper('config_dir')
            return True
        return super().start_refused()

    def _child_seen(self, cid, parent, agent, title, created, perms=None):
        super()._child_seen(cid, parent, agent, title, created, perms)
        if created and self.sid and cid not in (self.sid, *self.children):
            self._tamper('foreign_session')     # a session outside ours (e.g. made with the server password)

    async def _attach(self):
        from .agent_opencode import our_rules
        from .agent_opencode2 import rules_to_v2
        r = our_rules() + [{'permission': p, 'pattern': '*', 'action': a} for p, a in
                           (('webfetch', 'ask'), ('websearch', 'ask'), ('task', 'deny'))]
        self.rules = rules_to_v2(r) if self.v2 else r
        await super()._attach()

    def argv(self, port):
        h = self.da_home
        # no config / plugins from the cwd's parents (FIX-8)
        return ['/usr/bin/env', '-u', 'OPENCODE_CONFIG', 'OPENCODE_DISABLE_PROJECT_CONFIG=1',
                f"OPENCODE_CONFIG_DIR={self.cfg['dir']}/.opencode",
                *(f'XDG_{k}_HOME={h}/{k.lower()}' for k in ('CONFIG', 'DATA', 'CACHE', 'STATE')),
                'OPENCODE_TEST_HOME=' + h, 'OPENCODE_DISABLE_CLAUDE_CODE=1', 'OPENCODE_CONFIG_CONTENT=' + json.dumps(
                    {'autoupdate': False, 'share': 'disabled', 'small_model': self.cfg['model']}), *super().argv(port)]

    def _switch(self, version):
        return False


class _Host:
    def __init__(self, host, s):
        self._h, self._s = host, s

    def __getattr__(self, n):
        return getattr(self._h, n)

    def agent_text(self, t):
        self._s.said(t)
        self._h.agent_text(self._s.t['name'] + ('：' if self._s.zh else ': ') + t)

    def agent_notice(self, _t, **_k):
        self._h.st.log('default_agent_notice', text=str(_t)[:300])
        if not self._s.noted:
            self._s.noted = True
            self._h.agent_notice(self._s.t['fail'])

    agent_recovery_notice = local_notice = agent_notice

    async def ask(self, tool, inp, gone=None, **kw):
        from . import trust_taint
        kw.pop('background', None)
        kw.setdefault('origin', '默认助手 / Default Agent')
        if t := trust_taint.tainted(self._s.oc):
            trust_taint.mark(self._h.agent, t['kind'])
        return await self._h.ask(tool, inp, gone, **kw)

    def _no(self, *_a, **_k):
        return False

    owner_failure = set_model = set_effort = meter_update = agent_status = status_changed = auth_signal = turn_use = \
        fallback_failure = models_changed = queue_pending = agent_first_out = _no
    busy = failover = auth_rescue = None


class Session:
    def __init__(self, host, agent, s, model=None):
        self.host, self.agent, self.sig, self.kind, self.model = host, agent, s, getattr(agent, 'kind', ''), model
        self.zh = _lang(host) == 'zh'
        self.t = TEXT['zh' if self.zh else 'en']
        self.oc = self.home = self.watch = self.job = self.inst = self.tr = None
        self.lock, self.step = asyncio.Lock(), None
        self.n, self.noted, self.lines = 0, False, []
        self.next_at = 0 if s['signal'] in ('S1', 'S2') and s.get('retry_at') else time.time() + PROBE

    def eta(self, fmt):
        at = self.sig.get('retry_at')
        return '' if not at else fmt.format(t=time.strftime('%H:%M' if at - time.time() < 72000 else '%m-%d %H:%M', time.localtime(at)))

    def line(self):
        why = self.t.get(self.sig['reason']) or self.t[self.sig['signal']]
        return self.t['take'].format(h=_name(self.kind), why=why, when=self.eta(self.t['when']))

    def said(self, t):
        from .text import clean_line
        if (t or '').strip():
            self.lines.append(clean_line(t.strip().splitlines()[0], 60))

    def cfg(self, model):
        return {'kind': 'opencode', 'dir': self.home + '/work', 'model': model, 'language': 'zh' if self.zh else 'en',
                'fence': True, 'docker': False, 'high_risk_warnings': True, 'follow_harness': False,
                'session_mode': 'independent'}

    async def start(self):
        try:
            cls = await asyncio.to_thread(adapter_class)
            self.home = await asyncio.to_thread(scratch.make, 'agentj-default-agent-')
            os.mkdir(self.home + '/work', 0o700)
            self.oc = cls(_Host(self.host, self), self.cfg(self.model), persist=False)
            self.oc.da_home = self.home
            return True
        except Exception:  # noqa: BLE001
            return False

    def due(self, now=None):
        now, s = time.time() if now is None else now, self.sig
        if s['signal'] in ('S1', 'S2') and (s.get('retry_at') or 0) > now:
            return sig.recovered(s, quota=getattr(self.host, 'meter_state', None), now=now)
        return now >= self.next_at

    async def back(self, locked=False):
        try:
            ok = (await asyncio.to_thread(probe, self.kind, (getattr(self.agent, 'cfg', None) or {}).get('model'))).get('ok') is True
        except Exception:  # noqa: BLE001
            ok = False
        if not ok:
            self.next_at = time.time() + PROBE
            return False
        async with contextlib.nullcontext() if locked else getattr(self.host, 'turn_lock', None) or contextlib.nullcontext():
            if getattr(self.host, '_da', None) is self:
                await self.finish()
        return True

    async def finish(self):
        await self.end()
        h, more = _name(self.kind), self.lines[-3:]
        self.host.agent_notice('\n'.join([self.t['back'].format(h=h), self.t['n'].format(n=self.n), *('- ' + x for x in more)]))
        from . import provenance
        self.host._da_note = provenance.envelope('agentj-host', NOTE.format(h=h, why=self.sig['reason'], n=self.n),
                                                 provenance.system())

    async def install(self):
        # R14 on the real serve host (never the _Host proxy); one run at a time, a running one sees new owner words
        from . import default_agent_install as i
        if self.lock.locked():
            return
        async with self.lock:
            self.inst = self.inst or await asyncio.to_thread(i.load, self.host.st) or i.new()
            try:
                step = await i.run(self.host, self.inst, self.tr)
            except Exception as e:  # noqa: BLE001 — a host fact, fed to R15
                self.tr.feed('setup', False, type(e).__name__)
                return
        self.step = step['step']
        if step['step'] == 'manual' and self.inst['later']:
            self.host.agent_notice(NOFREE['zh' if self.zh else 'en'])
        if step['step'] in ('wait_reply', 'idle'):
            await self.end()               # the main harness takes the next owner turn; replied() steps down

    async def stuck(self):
        from .default_agent_stuck import report
        act = await report(self.host, self.tr, self.sig)
        if act in ('later', 'retry') and self.inst is not None:
            self.inst.update(later=True) if act == 'later' else self.inst.update(asked=None)
            await self.install()

    async def _watch(self):
        while getattr(self.host, '_da', None) is self:
            await asyncio.sleep(TICK)
            if self.tr is not None and self.tr.stuck():
                from . import bg
                bg.spawn(self.stuck(), 'default_agent_stuck', self.host.st.log)
            if getattr(self.host, '_da', None) is self and self.due():
                await self.back()

    async def turn(self, send):
        from .fallback import zero_retention_today
        host = self.host
        if self.inst is not None:          # R14: route() passes owner turns only
            from .default_agent_install import owner_says
            if owner_says(self.inst, getattr(send, 'text', '') or ''):
                await self.install()
                return True
        if self.model not in await asyncio.to_thread(zero_retention_today):
            await self.end()
            return False
        text = getattr(send, 'text', '') or ''
        word = len(text) <= 40 and BACK.match(text)
        if (word or self.due()) and await self.back(locked=True):
            return False
        if word:
            host.agent_notice(self.t['wait'].format(h=_name(self.kind)))
        host._fallback_used = True
        if self.oc is None and not await self.start():
            host._fallback_used, host._da_quiet = False, time.time() + QUIET
            await self.end()
            host.agent_notice(self.t['off'])
            return False
        self.n, self.noted, oc = self.n + 1, False, self.oc
        oc.cur_send = send
        try:
            await oc.turn(PROMPT.format(h=_name(self.kind), eta=self.eta(' (until ~{t})'), lang='Chinese' if self.zh else 'English') + text)
        finally:
            oc.cur_send = None
        return True

    async def end(self):
        if getattr(self.host, '_da', None) is self:
            self.host._da = None
        oc, self.oc = self.oc, None
        for t in (self.watch, self.job):
            if t is not None and t is not asyncio.current_task():
                t.cancel()
        if oc is not None:
            with contextlib.suppress(Exception):
                await oc.halt(False)
                for t in list(oc.tasks):
                    t.cancel()
                await oc._stop_control_paths()
        if self.home:
            await asyncio.to_thread(scratch.remove, self.home)
        if self.inst is not None and self.step != 'wait_reply':   # only a switched install outlives the session
            from .default_agent_install import discard
            await asyncio.to_thread(discard, self.host.st)
