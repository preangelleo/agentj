"""R-0109 R2–R4 Default Agent (默认助手); see agentjarvis/ARCHITECTURE.md R-0109 R2–R4."""
import asyncio
import contextlib
import json
import os
import re
import time

from . import bg, default_agent_gateway as gw, default_agent_signals as sig, scratch
from .preference_values import get
from .state_present import _present

KEY, REGION = 'agent.default_agent', 'agent.default_agent_region'
QUIET, PROBE, TICK = 900, 60, 20     # V7: recovered → back within PROBE + TICK + one probe call (≤ 2 min)
BACK = re.compile(r'\s*(?:好了|好啦|可以了|恢复了|(?:回到|切回)\s*\S+|(?:go |switch )?back to\b|done\b)', re.I)
TEXT = {'zh': {'name': '默认助手', 'take': '主力 {h} {why}{when}，默认助手先帮你处理。', 'when': '（约 {t} 恢复）',
               'fail': '默认助手没能完成这一步，可重发或等主力恢复。', 'off': '默认助手现在不可用，这条照常处理。',
               'S0': '还没准备好', 'S1': '暂时被限流', 'rate_limit_5h': '撞到 5 小时限额', 'S2': '周额度用完了',
               'S3': '登录失效了', 'S4': '订阅或余额不可用', 'S5': '没能启动',
               'back': '主力 {h} 已恢复，默认助手已退下。', 'n': '期间处理了 {n} 条消息。',
               'wait': '主力 {h} 还没恢复，默认助手继续帮你。', 'again': '请把刚才的消息再发一次。'},
        'en': {'name': 'Default Agent', 'take': 'Main AI {h} {why}{when}; the Default Agent is helping meanwhile.',
               'when': ' (back ~{t})', 'fail': 'The Default Agent could not finish this; send again or wait.',
               'off': 'The Default Agent is unavailable; this goes the usual way.', 'S0': 'is not ready',
               'S1': 'is rate-limited', 'rate_limit_5h': 'hit its 5-hour limit', 'S2': 'used its weekly limit',
               'S3': 'is signed out', 'S4': 'has a billing problem', 'S5': 'did not start',
               'back': '{h} is back; the Default Agent stepped aside.', 'n': 'It handled {n} message(s).',
               'wait': '{h} is not back yet; the Default Agent goes on.', 'again': ' Please send your last message again.'}}
NOTICE_ID, PAID_ID = 'free-v1', 'gateway-v1'      # one notice per route, each shown once
PAID_NOTE = {'zh': '默认助手现在通过 Agent J 网关使用{region}的云端服务：你发给它的消息和它读到的诊断信息会交给该服务处理。'
                   '请求与回复以明文经过网关内存；Agent J 不保存、不记录内容，只记计费元数据。可在设置里关闭默认助手，'
                   '或改用自己的账号，不经我们的网关；数据地区可在 agentj config 里改。',
             'en': 'The Default Agent now uses a cloud service {region} through the Agent J gateway: your messages to it and the '
                   'diagnostics it reads are sent to that service. Requests and replies pass as plaintext through gateway memory; '
                   'Agent J does not store or log content, only billing metadata. Turn it off in settings or use your own account '
                   'to bypass our gateway. Change the data region with agentj config.'}
REGION_NAME = {'zh': {'cn': '境内', 'global': '境外'}, 'en': {'cn': 'in mainland China', 'global': 'outside mainland China'}}
REGION_NOTE = {'zh': '默认助手目前使用承诺不留存、不训练的免费模型服务：你发给它的消息和它读到的诊断信息会交给该服务处理。'
                      '可在设置里关闭。',
               'en': 'The Default Agent currently uses a free model service that promises no retention or training: your '
                     'messages to it and the diagnostics it reads are sent to that service. You can turn it off in settings.'}
NOTE = ("Agent J host notice: while {h} was down ({why}) the Default Agent took {n} owner message(s); that chat stays on "
        "the phone. You are the main Agent again.")
NOFREE = {'zh': '没有可用的承诺不留存、不训练的免费模型，主力没有切换。',
          'en': 'No free model that promises no retention or training is available; the main AI was not switched.'}
PROMPT = ("You are Agent J's Default Agent while the owner's main AI ({h}) is down{eta}. Only: set up Agent J and AI tools; "
          "diagnose (agentj doctor / quota, host logs); repair Agent J's own config, sign-in or harness via agentj; draft "
          "agentj feedback (send only if the owner agrees); reconnect relay / service. Other work waits for the main AI{eta}. "
          "Never read credentials (agentj secret request <NAME>), pay, or name your model. Reply in {lang}, progress notes between tool calls too; begin with one short "
          "sentence saying what you did or found.\n\nOwner:\n")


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


def _told(st, nid=NOTICE_ID):
    from .state import _write_private
    path = st.root / ('default-agent-notice-' + nid)
    try:
        return path.exists() or _write_private(path, b'1\n')
    except OSError:
        return False


async def take_over(host, agent):
    if not on(host) or getattr(host, '_da', None) or time.time() < getattr(host, '_da_quiet', 0):
        return False
    s = sig.classify(getattr(host, '_fallback_error', ''), owner_turn=sig.owner_turn(agent), harness=getattr(agent, 'kind', ''),
                     quota=getattr(host, 'meter_state', None), raw=getattr(host, '_fallback_kind', None))
    if s and s['signal'] == 'S5' and getattr(agent, 'kind', '') != 'opencode' and not await asyncio.to_thread(_any_harness):
        s = sig.classify(harness_ready=False)        # S0: nothing to run the main conversation on yet (R14)
    if not s or not await asyncio.to_thread(_v2):
        return False
    d = Session(host, agent, s)
    d.gw = await asyncio.to_thread(_gate, host, s['signal'])          # R8: the paid route first, then the free model
    d.model = d.gw and gw.MODEL or d.free() and await asyncio.to_thread(free_model, host)
    if not d.model:          # V2: availability is decided before anything is announced
        return False
    host._da = d
    note = await d.note()
    tid, at = getattr(host, 'cur_turn', None), getattr(host, '_failed_at', None)
    page = host.hist.get(tid) if at and at[0] == tid is not None else None
    if page is None:
        for x in filter(None, (d.line(), note)):
            host.agent_notice(x)
    else:   # V3: the failure is on the owner's open page → the notice replaces the raw error there; the stand-in answers it
        host.hist_update(tid, text='\n\n'.join(filter(None, (page['reply'].get('text', '')[:at[1]].rstrip(), d.line(), note))))
    d.watch = asyncio.get_running_loop().create_task(d._watch())
    if d.gw:
        d.hbt = bg.spawn(d._beat(), 'default_agent_beat', host.st.log)
    if s['signal'] == 'S0':
        from .default_agent_stuck import Tracker
        d.tr = Tracker()
        d.job = asyncio.get_running_loop().create_task(d.install())
    elif page is not None and note is None and getattr(send := getattr(agent, 'cur_send', None), 'text', None):
        # review: the first take-over only shows the data notice — nothing reaches the third-party model before it was seen
        host.cur_failed = ok = False      # the stand-in's own failure report may set it again
        try:
            ok = await d.turn(send)
        except Exception:  # noqa: BLE001 — runs in the failed turn's finally: never breaks the owner queue
            host.st.log('default_agent_turn', result='error')
        finally:            # review: not answered, or cancelled → the owner's turn stays failed
            host.cur_failed = host.cur_failed or not ok
    return True


def _gate(host, signal):
    if gw.base():
        g = gw.Gate(host, signal, region(host.preferences, getattr(host, 'lang', 'zh')))
        with contextlib.suppress(Exception):
            if g.open():
                return g


def _any_harness():
    from .switch_harness import KINDS
    from .switch_quick import installed
    return bool(installed([k for k in KINDS if k != 'opencode']))   # OpenCode = the Default Agent's own runtime


def provisional(host):
    """V9: switch on, no main Agent and no harness but the Default Agent's own OpenCode → a provisional main entry
    (Claude Code, not installed): the first phone message fails as S5 → S0 → R14, whose pick / switch replaces it."""
    st = host.st
    once = st.root / 'default-agent' / 'provisional'    # one-shot: an owner who removes the Agent later keeps that
    try:
        if _present(once) or st.agent_config() or not on(host) or _any_harness() or not _v2():
            return None
        from . import working_root
        from .state import _write_private
        st.set_agent_config('claude', str(working_root.select(st)), None, record_root=False, narrow=True)  # root must exist
        with contextlib.suppress(OSError):
            once.parent.mkdir(mode=0o700, exist_ok=True)
            _write_private(once, b'1\n')
        st.log('default_agent_provisional', agent='claude')
        return st.agent_config(prefs=host.preferences)
    except Exception:  # noqa: BLE001 — as before: no Agent
        return None


def _r14(host, on):
    if getattr(host, '_da_r14', False) != on:
        host._da_r14 = on
        getattr(host, 'status_changed', bool)()


async def replied(agent, send):
    """After a main-harness owner turn: the first real reply ends the install phase (R14 step-down, one host notice)."""
    host = agent.host
    _r14(host, False)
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
        if getattr(host, 'turn_shown', True) is False:      # V1: never an empty reply
            from .default_agent_install import say, still
            say(host, still(s.inst, s.step, _lang(host)) if s.inst is not None else s.t['fail'], True)
        return None
    if not getattr(host, '_da', None):
        _r14(host, False)         # the main harness runs this turn (even if it raises): its own status speaks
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
    from .agent_opencode2 import OpenCodeV2Agent
    from .fallback import opencode_bin
    from .harness import opencode_v2, selected_version
    if opencode_v2(selected_version('opencode', opencode_bin())):
        return type('DefaultAgentOpenCode', (_OC, OpenCodeV2Agent), {})


def _v2():
    with contextlib.suppress(Exception):
        return adapter_class() is not None
    return False


def _gist(t, limit=70):
    """V6: the reply's first real sentence (PROMPT: what it did), cut on a clause boundary, never inside a `code` mark."""
    from .text import clean_line
    t = re.sub(r'```\w*\n?\s*([^\n`]*)[\s\S]*?(?:```|\Z)|^[ \t]*\|.*', lambda m: m[1] and f' `{m[1].strip()}` ' or ' ', t[:8000], flags=re.M)
    a = [x for x in re.findall(r'`[^`]+`|.', clean_line(re.sub(r'\*\*|__|^#+ ', '', t, flags=re.M), 4000)) if x != '`']
    out, cut = '', 0
    for n, x in enumerate(a):
        if len(out) + len(x) > limit:
            return (out[:cut or len(out)].rstrip(' ，,；;：:、') or x.strip('`')[:limit - 1]) + '…'
        if out or x != ' ':
            out += x
        if x in '。！？!?' or x == '.' and a[n + 1:n + 2] in ([], [' ']):
            if len(out) > 6 or n + 1 == len(a):
                return out
            out, cut = '', 0       # a bare 「好的。」 says nothing: the next sentence does
        elif x in '，,；;：:、 ':
            cut = len(out)
    return out


def _extra(root, ok):
    return [r for d, ds, fs in os.walk(root) for n in ds + fs
            if (r := os.path.relpath(os.path.join(d, n), root)) not in ok or os.path.islink(os.path.join(d, n))]


# N3 (0.31.13): an allowlist, not a deny list — what the fenced OpenCode server and its shell need, nothing else (no key name,
# no CLAUDE_CONFIG_DIR / CODEX_HOME, no other Agent J socket, no test stand-in); the server password is per launch
ENV = re.compile(r'HOME|PATH|USER|LOGNAME|SHELL|TERM|TZ|TMPDIR|LANG|LANGUAGE|LC_(ALL|CTYPE|COLLATE|MESSAGES|MONETARY|NUMERIC|TIME)|'
                 r'XDG_RUNTIME_DIR|SSL_CERT_(FILE|DIR)|NODE_EXTRA_CA_CERTS|(?i:(https?|all|no)_proxy)|OPENCODE_(SERVER_(USERNAME|PASSWORD)|CONFIG_(CONTENT|DIR)|'
                 r'DISABLE_(?!.*(KEY|TOKEN|SECRET|PASS|AUTH|CRED))[A-Z_]+)|AGENTJ_(ELEVATE_SOCK|INSTANCE)')


def origin(v):
    """review: scheme://host[:port] of a proxy / relay URL — no path or query; None when unparseable / unknown or carrying an
    '@' anywhere (credentials: `http://u:123/w@h` must not keep 123 as the port)."""
    from urllib.parse import urlsplit
    try:
        u = urlsplit(v.strip())
        h, p = u.hostname, u.port
    except (ValueError, AttributeError):
        return None
    if u.scheme.lower() not in ('http', 'https', 'socks4', 'socks4a', 'socks5', 'socks5h', 'ws', 'wss') or not h or '@' in v:
        return None
    return f'{u.scheme.lower()}://' + (f'[{h}]' if ':' in h else h) + (f':{p}' if p else '')


class _OC:
    gw = None

    def launch_argv(self, argv):
        from . import fence
        wrapped = super().launch_argv(argv)
        if wrapped is None:
            return None
        return fence.assistant_argv(wrapped, self.cfg['dir'], self.da_home)

    def _launch_env(self, env):
        out = {k: v if k.upper() == 'NO_PROXY' or not k.upper().endswith('PROXY') else origin(v) for k, v in env.items() if ENV.fullmatch(k)}
        if self.gw and self.gw.token:
            out[gw.ENV] = self.gw.token          # R8: from host memory only, never on the argv or in a file
        return {k: v for k, v in out.items() if v is not None}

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
        h, c = self.da_home, {'autoupdate': False, 'share': 'disabled', 'small_model': self.cfg['model']}
        if self.gw:
            c['provider'] = {'agentj': {'npm': '@ai-sdk/openai-compatible', 'name': 'Agent J', 'models': {'default-agent': {}},
                                        'options': {'baseURL': gw.base() + '/v1', 'apiKey': '{env:%s}' % gw.ENV}}}
        # no config / plugins from the cwd's parents (FIX-8)
        return ['/usr/bin/env', '-u', 'OPENCODE_CONFIG', 'OPENCODE_DISABLE_PROJECT_CONFIG=1',
                'HOME=' + h, 'TMPDIR=' + h + '/tmp', 'TMP=' + h + '/tmp', 'TEMP=' + h + '/tmp', 'XDG_RUNTIME_DIR=' + h + '/runtime',
                f"OPENCODE_CONFIG_DIR={self.cfg['dir']}/.opencode",
                *(f'XDG_{k}_HOME={h}/{k.lower()}' for k in ('CONFIG', 'DATA', 'CACHE', 'STATE')),
                'OPENCODE_TEST_HOME=' + h, 'OPENCODE_DISABLE_CLAUDE_CODE=1', 'AGENTJ_DEFAULT_AGENT=1', 'OPENCODE_CONFIG_CONTENT=' + json.dumps(c), *super().argv(port)]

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
        self.oc = self.home = self.watch = self.job = self.inst = self.tr = self.gw = self.hbt = None
        self.lock, self.step = asyncio.Lock(), None
        self.n, self.noted, self.lines = 0, False, []
        self.next_at = 0 if s['signal'] in ('S1', 'S2') and s.get('retry_at') else time.time() + PROBE

    def eta(self, fmt):
        at = self.sig.get('retry_at')
        return '' if not at else fmt.format(t=time.strftime('%H:%M' if at - time.time() < 72000 else '%m-%d %H:%M', time.localtime(at)))

    def line(self):
        why = self.t.get(self.sig['reason']) or self.t[self.sig['signal']]
        return self.t['take'].format(h=_name(self.kind), why=why, when=self.eta(self.t['when']))

    async def note(self):
        z = 'zh' if self.zh else 'en'
        n = ((PAID_ID,), PAID_NOTE[z].format(region=REGION_NAME[z]['cn' if self.gw.region == 'cn' else 'global'])) if self.gw \
            else ((), REGION_NOTE[z])
        return None if await asyncio.to_thread(_told, self.host.st, *n[0]) else n[1]

    async def _beat(self):
        while getattr(self.host, '_da', None) is self and self.gw:
            await asyncio.sleep(self.gw.every)
            if self.gw:
                await asyncio.to_thread(self.gw.beat)

    def _close(self):
        g, self.gw = self.gw, None
        if g:
            bg.spawn(asyncio.to_thread(g.close), 'default_agent_close', self.host.st.log)

    def free(self):
        # review F1: an explicit data region never hands the owner's chats to the free service (→ P401 instead)
        return get(self.host.preferences or {}, REGION, 'auto') not in ('cn', 'global')

    async def renew(self):
        # the new token voids the old one the running stand-in holds → restart it; no token → the free model (or P401).
        # True = the free route's notice was the whole turn (review F3: nothing leaves before it was seen; N4: shown on every
        # paid → free switch, so the route shown never mismatches; N3: the owner is asked to resend)
        if not await asyncio.to_thread(self.gw.open):
            self._close()
            self.model = self.free() and await asyncio.to_thread(free_model, self.host)
            if self.model:
                await asyncio.to_thread(_told, self.host.st)
                self.host.agent_notice(REGION_NOTE['zh' if self.zh else 'en'] + self.t['again'])
        await self._stop()
        return bool(self.model and not self.gw)

    def said(self, t):
        if (t or '').strip():
            self.lines.append(_gist(t))

    def cfg(self, model):
        return {'kind': 'opencode', 'dir': self.home + '/work', 'model': model, 'language': 'zh' if self.zh else 'en',
                'fence': True, '_isolation_strict': True, 'docker': False, 'high_risk_warnings': True, 'follow_harness': False,
                'session_mode': 'independent'}

    async def start(self):
        try:
            cls = await asyncio.to_thread(adapter_class)
            self.home = self.home or await asyncio.to_thread(scratch.make, 'agentj-default-agent-')
            for name in ('work', 'tmp', 'runtime'):
                await asyncio.to_thread(os.makedirs, self.home + '/' + name, 0o700, exist_ok=True)
            self.oc = cls(_Host(self.host, self), self.cfg(self.model), persist=False)
            self.oc.da_home, self.oc.gw = self.home, self.gw
            return True
        except Exception:  # noqa: BLE001
            return False

    def due(self, now=None):
        now, s = time.time() if now is None else now, self.sig
        if s['signal'] in ('S1', 'S2') and (s.get('retry_at') or 0) > now:
            return sig.recovered(s, quota=getattr(self.host, 'meter_state', None), now=now)
        return now >= self.next_at

    async def back(self, locked=False, owner=False):
        t0 = time.time()
        try:
            ok = (await asyncio.to_thread(probe, self.kind, (getattr(self.agent, 'cfg', None) or {}).get('model'))).get('ok') is True
        except Exception:  # noqa: BLE001
            ok = False
        if not ok:
            if not (owner and self.next_at > t0):     # the owner's word probes now, never postpones the schedule
                self.next_at = t0 + PROBE
            return False
        async with contextlib.nullcontext() if locked else getattr(self.host, 'turn_lock', None) or contextlib.nullcontext():
            if getattr(self.host, '_da', None) is self:
                await self.finish()
        return True

    async def finish(self):
        await self.end()
        h, more = _name(self.kind), self.lines[-3:]
        self.host.agent_notice('\n'.join([self.t['back'].format(h=h), self.t['n'].format(n=self.n), *('- ' + x.replace('`', '') for x in more)]))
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
            _r14(self.host, True)          # QA 0.31.13: status session_help false
            try:
                step = await i.run(self.host, self.inst, self.tr)
            except Exception as e:  # noqa: BLE001 — a host fact, fed to R15
                self.tr.feed('setup', False, type(e).__name__)
                return _r14(self.host, False)
        self.step = step['step']
        if step['step'] == 'manual' and self.inst['later']:
            i.say(self.host, NOFREE['zh' if self.zh else 'en'])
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
                host._da_say = True        # QA 0.31.13 V1: install lines are this page's reply
                try:
                    await self.install()
                finally:
                    host._da_say = False
                return True
        if not self.gw and (not self.free() or self.model not in await asyncio.to_thread(zero_retention_today)):   # N1
            await self.end()
            return False
        text = getattr(send, 'text', '') or ''
        word = len(text) <= 40 and BACK.match(text)
        if (word or self.due()) and await self.back(locked=True, owner=bool(word)):
            return False
        if word:
            host.agent_notice(self.t['wait'].format(h=_name(self.kind)))
        if self.gw and self.gw.due():     # R8: refused, < 10 min or < $0.10 left (review F8: a stand-in notice alone never)
            if await self.renew():
                return True
            if not self.model:
                await self.end()
                return False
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
        for t in (self.watch, self.job, self.hbt):
            if t is not None and t is not asyncio.current_task():
                t.cancel()
        self._close()
        await self._stop()
        if self.home:
            await asyncio.to_thread(scratch.remove, self.home)
        if self.inst is not None and self.step != 'wait_reply':   # only a switched install outlives the session
            from .default_agent_install import discard
            _r14(self.host, False)
            await asyncio.to_thread(discard, self.host.st)

    async def _stop(self):
        oc, self.oc = self.oc, None
        if oc is not None:
            with contextlib.suppress(Exception):
                await oc.halt(False)
                for t in list(oc.tasks):
                    t.cancel()
                await oc._stop_control_paths()
