"""R-0109 R14: Default Agent install checklist (S0); see ARCHITECTURE R-0109 R14/R15."""
import asyncio
import json
import os
import re
import time

from .harness import LABEL

KIND = {'ark': 'opencode', 'bailian': 'opencode'}
CLIS = ('claude', 'codex', 'opencode')
SAY = re.compile(r"\s*(?:(好了|好啦|弄好了|注册好了|买好了|done|i'?m done)|(先这样|就这样吧?|not now|leave it))[\s。.!！~]*$", re.I)
WAIT = ('offer', 'wait_owner', 'wait_reply', 'idle', 'manual')
T = {'zh': {'offer': '选一个 AI 订阅：在你自己的浏览器里注册付款，弄好后回我「好了」', 'later': ('先这样', '主力先用 OpenCode 免费模型'),
            'inst_ok': '选它后，你回「好了」，我会在这台 Agent J 主机上从官方源安装 {h} 命令行',
            'login': '登录 {h}：点下面的「重新登录」，授权只在这台手机上完成。', 'r': '安装回执：', 'inst': '✓ 装了 {h}',
            'log': '✓ 登录了 {h}', 'main': '✓ 主力：{h}（探测通过才切换，失败自动切回）',
            'doc': 'doctor：{ok} 项正常、{warn} 项提醒、{fail} 项失败', 'note': '安装期已完成：装了 {i}、登录了 {l}。',
            'free': '安装期已完成：主力先用 OpenCode 免费模型。', 'sep': '、',
            'still': '安装助手：{s}还没有新进展，弄好后回我「好了」，我再查一次。', 'steps': {'install': '安装 {h} ', 'login': '登录 {h} ', 'switch': '切换到 {h} '}},
     'en': {'offer': 'Pick an AI subscription: sign up and pay in your own browser, then reply "done"',
            'later': ('Leave it', 'Main AI uses the OpenCode free model for now'),
            'inst_ok': 'If you pick this and reply "done", I install the {h} command line on this computer from its '
                       'official source',
            'login': 'Sign in to {h}: tap Sign in again below; it completes on this phone only.', 'r': 'Install receipt:',
            'inst': '✓ installed {h}', 'log': '✓ signed in {h}', 'main': '✓ main AI: {h} (switched after a probe, rolls back '
            'on failure)', 'doc': 'doctor: {ok} ok, {warn} warnings, {fail} failed',
            'note': 'Install phase complete: installed {i}, signed in {l}.',
            'free': 'Install phase complete: the main AI uses the OpenCode free model for now.', 'sep': ', ',
            'still': 'Install assistant: {s}no progress yet; reply "done" when ready and I check again.',
            'steps': {'install': 'installing {h}: ', 'login': 'signing in to {h}: ', 'switch': 'switching to {h}: '}}}


def _lang(host):
    return 'en' if str(getattr(host, 'lang', 'zh')).startswith('en') else 'zh'


def new():
    return {'t0': time.time(), 'route': None, 'offered': False, 'pick': None, 'done': False, 'later': False,
            'pick_device': None, 'installed': [], 'logged': [], 'main': None, 'receipt': None, 'replied': False, 'noted': False, 'asked': None}


FILE = 'default-agent-install.json'     # survives the serve restart of a real switch; removed after the step-down
MAX_AGE = 86400


def _target(s):
    return 'opencode' if s['later'] else KIND.get(s['pick'], s['pick'])


def load(st):
    """The saved state only while fresh, well-formed and the main harness is the one it started on or switched to."""
    from .switch_harness import current_kind
    try:
        with os.fdopen(os.open(st.root / FILE, os.O_RDONLY | os.O_NOFOLLOW)) as fh:
            s = json.load(fh)
    except FileNotFoundError:
        return None
    except Exception:  # noqa: BLE001
        return discard(st)
    try:
        ok = (not s['noted'] and 0 <= time.time() - s['t0'] < MAX_AGE and s['pick'] in (None, *(
            i['id'] for i in s['route']['guide']['items'])) and isinstance(s['pick_device'], (str, type(None)))
            and all(type(s[k]) is bool for k in ('done', 'later', 'replied', 'offered'))
            and current_kind(st) in (s['cur'], _target(s)))
    except Exception:  # noqa: BLE001
        ok = False
    return s if ok else discard(st)


def discard(st):
    from .state import _write_private
    try:
        (st.root / FILE).unlink(missing_ok=True)
    except OSError:
        try:
            _write_private(st.root / FILE, b'{"noted": true}')      # load() rejects it
        except OSError:
            pass


def save(st, s):
    from .state import _write_private
    if s['noted']:
        return discard(st)
    try:
        _write_private(st.root / FILE, json.dumps(s).encode())
    except OSError:
        pass


def still(s, step, lang='zh'):
    """V1: the true line for an owner turn the checklist took without showing anything (never an empty reply)."""
    t, h = T[lang], LABEL.get(_target(s)) if s['pick'] or s['later'] else None
    x = t['steps'].get(step) if h else None
    return t['still'].format(s=x.format(h=h) if x else '')


def say(host, text, own=False, **kw):
    f = getattr(host, 'owner_failure', None) if own or getattr(host, '_da_say', False) else None
    if f and f(text):
        from .login_flow import mark
        return mark(host, host.cur_turn, kw.get('login'))
    host.agent_notice(text, **kw)


def owner_says(s, text):
    m = SAY.match(text) if isinstance(text, str) and len(text) <= 20 else None
    if m:
        k = 'done' if m.group(1) else 'later'
        s[k] = True
        return k


def next_step(s, f):
    """Pure: state + host facts {subs, installed, logged_in, current, switched, guide} → {step, harness?, cmd?}."""
    cur, subs = f.get('current'), f.get('subs') or []
    if s['noted']:
        return {'step': 'idle'}
    if s['later']:
        return {'step': 'step_down' if cur == 'opencode' else 'later', 'harness': 'opencode'}
    pick = s['pick'] or (cur if cur in subs else subs[0] if subs and cur is None else None)   # no switch without a card
    if not pick:
        return {'step': 'offer'}
    k = KIND.get(pick, pick)

    def st(n, **x):
        return {'step': n, 'harness': k, **x}
    if pick not in subs and not s['done']:
        return st('wait_owner')
    if f.get('switched') != k and not (pick in subs and cur == k):
        if pick in KIND or k not in CLIS and k not in f['installed']:
            from .ai_route import domestic_routes
            return st('manual', cmd={d['id']: d['setup'] for d in domestic_routes()}.get(pick))
        return st('install' if k not in f['installed'] else 'login' if k not in f['logged_in'] else 'switch')
    return st('doctor') if s['receipt'] is None else st('step_down' if s['replied'] else 'wait_reply')


def receipt(s, rows, lang='zh'):
    from .privacy import owner_text
    from .text import clean_line
    t = T[lang]
    n = {x: sum(r.get('status') == x for r in rows) for x in ('ok', 'warn', 'fail')}
    out = [t['r'], *(t['inst'].format(h=h) for h in s['installed']), *(t['log'].format(h=h) for h in s['logged']),
           *([t['main'].format(h=s['main'])] if s['main'] else []), t['doc'].format(**n),
           *('! ' + str(r.get('summary')) for r in sorted(rows, key=lambda r: r.get('status') != 'fail')
             if r.get('status') in ('warn', 'fail'))]
    return '\n'.join(clean_line(owner_text(x), 100) for x in out[:10])


def facts(host, s):
    from . import harness, switch_harness as sw
    d = harness.detect()['harnesses']
    rec = sw.read_receipt(host.st) or {}
    on = [h['name'] for h in d if h['installed'] and h['logged_in'] is True]
    return {'installed': [h['name'] for h in d if h['installed']], 'logged_in': on, 'subs': [k for k in on if k != 'opencode'],
            'current': sw.current_kind(host.st), 'guide': s['route']['guide'],
            'switched': rec.get('target') if rec.get('status') == 'ok' and rec['at'] >= s['t0'] else None}


async def offer(host, s, f):
    from .ai_route import GUIDE, link_line
    z = _lang(host)
    g, name = GUIDE[z == 'en'], lambda i: i.get('name_zh' if z == 'zh' else 'name', i['name'])  # noqa: E731
    items = [i for i in f['guide']['items'] if not i['soon']][:3]
    # V8: one header line (a multi-line one is a no-wrap terminal screen on the phone); the link rides in each option
    o = [{'l': LABEL.get(i['id']) or name(i), 'd': (T[z]['inst_ok'].format(h=LABEL[i['id']]) + '\n' if i['id'] in CLIS else '')
          + i['fit'][z] + ' · ' + i['price'][z] + '\n' + link_line({'link': i['url'], 'invite': i.get('invite')}, z)} for i in items]
    qs = [{'q': T[z]['offer'], 'h': g[0] + T[z]['sep'].join(name(i) + (f' [{g[2]}]' if i['soon'] else '') for i in f['guide']['items']),
           'm': False, 'o': o + [dict(zip('ld', T[z]['later']))]}]
    m = {}
    d, p = await host.question(qs, None, keep=True, meta=m)
    p = p[0] if d == 'answer' and p else None
    s['offered'] = d == 'answer'           # timeout / no device: offer again next time
    if isinstance(p, list) and len(p) == 1 and p[0] in range(1, len(o) + 2):
        s.update({'pick': items[p[0] - 1]['id'], 'pick_device': m.get('device')} if p[0] <= len(o) else {'later': True})


async def install(host, s, step, f):
    from .setup_errors import RuntimeErrorCode
    from .setup_native import NativePlatform
    try:
        await NativePlatform(host).install(step['harness'], 'official', s['pick_device'])   # rechecks the live pairing
    except RuntimeErrorCode as e:
        return e.code


async def login(host, s, step, f):
    import secrets
    k = step['harness']
    await asyncio.to_thread(host.auth_rescue._health_mark, k, {'ok': False, 'cls': 'login'})
    say(host, T[_lang(host)]['login'].format(h=LABEL[k]),
        login={'agent': k, 'why': 'expired', 'health': secrets.token_hex(8)})
    return 'pending'


async def switch(host, s, step, f, **kw):
    from . import harness, switch_harness as sw

    def go():
        m = None
        if step['step'] == 'later':        # zero retention only: today's verbatim terms check
            from .fallback import zero_retention_today
            fm = next((h.get('free_models') or [] for h in harness.detect()['harnesses'] if h['name'] == 'opencode'), [])
            m = next((x for x in fm if x in zero_retention_today()), None) if fm else None
            if not m:
                return {'reason': 'manual'}
        return sw.request(host.st, step['harness'], m, **kw)
    r = await asyncio.to_thread(go)
    if r.get('privacy'):
        say(host, r['privacy'])
    return None if r.get('ok') and r.get('complete') else r.get('reason') or 'pending'


async def doctor(host):
    from . import doctor as d
    return await asyncio.to_thread(d.run, host.st, True)


def notify(host, text):
    from . import provenance
    host._da_note = provenance.envelope('agentj-host', text, provenance.system())


def route(host):
    from . import ai_route
    return ai_route.run(host.st)


OPS = {'route': route, 'facts': facts, 'offer': offer,
       'install': install, 'login': login, 'switch': switch, 'doctor': doctor, 'notify': notify}


async def run(host, s, tr=None, ops=None):
    """Advance until a step waits on the owner / the main harness or fails; feeds R15. → the step it stopped at."""
    try:
        return await _run(host, s, tr, ops)
    finally:
        await asyncio.to_thread(save, host.st, s)


async def resume(host, s, ops=None):
    """After the main harness's first real reply: only the doctor receipt / step-down of a switched install."""
    o = {**OPS, **(ops or {})}
    s['replied'] = True
    f = await asyncio.to_thread(o['facts'], host, s)
    if next_step(s, f)['step'] in ('doctor', 'step_down'):
        return await run(host, s, None, ops)
    await asyncio.to_thread(discard, host.st)


async def _run(host, s, tr, ops):
    from .default_agent_stuck import Tracker
    o, tr, z = {**OPS, **(ops or {})}, tr or Tracker(), _lang(host)
    if s['route'] is None:
        s['route'] = await asyncio.to_thread(o['route'], host)
    for _ in range(12):
        f = await asyncio.to_thread(o['facts'], host, s)
        s.setdefault('cur', f.get('current'))
        step = next_step(s, f)
        n = step['step']
        if n == 'offer' and not s['offered']:
            s['offered'] = True
            tr.wait()
            await o['offer'](host, s, f)
            if s['pick'] or s['later']:
                continue
            return step
        if n in WAIT:
            tr.feed(n, False, 'no_change') if n == 'manual' and s['asked'] == step else tr.wait()
            s['asked'] = step
            return step
        code = None
        await asyncio.to_thread(save, host.st, s)
        if n == 'doctor':
            s['main'] = s['main'] or LABEL.get(f.get('switched'))
            s['receipt'] = receipt(s, await o['doctor'](host), z)
            say(host, s['receipt'])
        elif n == 'step_down':
            t = T[z]
            o['notify'](host, t['free'] if s['later'] else t['note'].format(i=t['sep'].join(s['installed']) or '—',
                                                                            l=t['sep'].join(s['logged']) or '—'))
            s['noted'] = tr.reported = True
        elif n == 'install' and s.get('pick_device') not in host._approvers():
            code = 'no_device'             # the remote that signed the pick is no longer paired
        elif not (n == 'login' and s['asked'] == step):
            code = await o['switch' if n == 'later' else n](host, s, step, f)
        s['asked'] = step
        ok = next_step(s, await asyncio.to_thread(o['facts'], host, s)) != step
        tr.feed(n, ok, '' if ok else code or 'no_change')
        if not ok:
            return {**step, 'step': 'manual'} if code == 'manual' else step
        h = LABEL.get(step.get('harness'))
        if n in ('install', 'login'):
            s['installed' if n == 'install' else 'logged'].append(h)
        elif n == 'switch':
            s['main'] = h
    return step

