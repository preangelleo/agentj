"""The components of a reply (fenced `agentj` JSON) on the host: checked, submitted, worded (vr-cloud-form-submit-1224).

One contract: reply_components.json, generated from web/reply-components.json (the page has the same data in
components.gen.js). A form or a chooser of a reply becomes an `agentj.form/v1` spec (`spec`), so forms.check decides
about its answers — the same rules as the page's formwire.js; there is no second form engine.

- Submitting: a `say` with `card` {turn, title, n, answers} (PROTOCOL §29.4). The page of the reply keeps what was
  submitted (`turn.cards`), so every device, a reload and an old page show the same, and the first one wins. The owner's
  message is a normal one: `compose` writes it, nothing is approved by it.
- Wording: a page that does not know the new fields, WeChat, mail, Telegram and a voice get `words`; a component the Agent
  wrote wrongly becomes `salvage` — never JSON.
- A wrong component goes back to the Agent once (`rewrite` → `Rewrite`), with the place and the reason."""
from __future__ import annotations

import functools
import json
import re
import secrets
import time
import unicodedata
from pathlib import Path

from . import compose as compose_mod, forms, reply_choices as rc, wire

CAP = 'cardform1'                   # both ways: hello caps = this page draws every field; ready caps = this host takes `say.card`
MAX_CHARS = 16000
OLD_TYPES = ('text', 'select', 'checkbox', 'date')      # what a page without CAP can draw
TEXT_MAX, LONG_MAX = 500, 2000
SHOWN_MAX = 40                      # lines kept of a broken component
SECRET = re.compile(r'password|passphrase|secret|token|credential|api.?key|private.?key|密码|密钥|口令|验证码|私钥', re.I)
FIELD_ID = re.compile(r'[a-z][a-z0-9_-]{0,23}')
_CTRL = re.compile('[\x00-\x08\x0b-\x1f\x7f\u202a-\u202e\u2066-\u2069]')
_LINES = re.compile('[\r\n\t\u2028\u2029]')
_HAN = re.compile('[\u3400-\u9fff]')
_WORD = re.compile(r'"(title|message|label|note|question|text|options|choices)"\s*:\s*(?:"((?:[^"\\]|\\.)*)"|\[([^\]]*)\]?)')
_STR = re.compile(r'"((?:[^"\\]|\\.)*)"')
STATE = {'zh': {'pending': '还没开始', 'active': '进行中', 'done': '已完成', 'waiting': '等你', 'failed': '没成功'},
         'en': {'pending': 'not started', 'active': 'in progress', 'done': 'done', 'waiting': 'waiting for you', 'failed': 'did not work'}}
T = {'zh': {'colon': '：', 'sep': '；', 'or': '、', 'open': '（{x}）', 'stop': '。', 'single': '单选', 'multi': '可多选', 'optional': '选填',
            'number': '数字', 'date': '日期', 'filled': '已填 {x}', 'yesno': '是或否', 'yes': '是', 'no': '否', 'pick': '请用文字回复你的选择。',
            'fill': '请直接回复这几项内容。', 'none': '这里本来是一张卡片，没有生成好。请让 AI 用文字再说一遍。', 'range': '{a} 到 {b}', 'least': '至少 {a}', 'most': '最多 {b}'},
     'en': {'colon': ': ', 'sep': '; ', 'or': ', ', 'open': ' ({x})', 'stop': '. ', 'single': 'pick one', 'multi': 'pick any', 'optional': 'optional',
            'number': 'number', 'date': 'date', 'filled': 'filled in: {x}', 'yesno': 'yes or no', 'yes': 'Yes', 'no': 'No',
            'pick': 'Please reply with your choice in words.', 'fill': 'Please reply with these details.',
            'none': 'A card belongs here, but it was not written correctly. Please ask the AI to say it in words.', 'range': '{a} to {b}', 'least': 'at least {a}', 'most': 'up to {b}'}}


class CardError(Exception):
    def __init__(self, why: str):
        super().__init__(why)
        self.why = why


def one(v) -> str:
    """A component's string as one line of plain words: it can not become a link of its own."""
    return re.sub(r'\s+', ' ', str(v)).strip().replace('[', '［').replace(']', '］')


@functools.lru_cache(1)
def schemas() -> dict:
    return json.loads(Path(__file__).with_name('reply_components.json').read_text('utf-8'))


# ------------------------------------------------------------------ reading one block
def fences(text: str):
    """The top-level `agentj` blocks of a reply: (first line, line after the last, source, closed). Never inside a quote or
    another code block — those are shown as written."""
    lines, i, out = str(text or '').split('\n'), 0, []
    while i < len(lines):
        f = rc._FENCE.match(lines[i])
        if not f:
            i += 1
            continue
        mark, end = f.group(1), i + 1
        close = re.compile(r'\s{0,3}%s{%d,}\s*' % (re.escape(mark[0]), len(mark)))
        while end < len(lines) and not close.fullmatch(lines[end]):
            end += 1
        if lines[i].strip()[len(mark):].strip().lower() == 'agentj':
            out.append((i, min(end + 1, len(lines)), '\n'.join(lines[i + 1:end]), end < len(lines)))
        i = end + 1
    return out


def _walk(v, s, at, bad, strict):
    if len(bad) >= 5:
        return
    say = lambda zh, en: bad.append((at or 'component', zh, en))      # noqa: E731
    if 'enum' in s:
        if not any(v is x or (type(v) is type(x) and v == x) for x in s['enum']):
            allowed = ' / '.join(json.dumps(x) if isinstance(x, bool) else str(x) for x in s['enum'])
            say(f'只能是 {allowed}', f'must be one of: {allowed}')
    elif s['type'] == 'string':
        if not isinstance(v, str) or not v:
            say('要是非空文字', 'must be non-empty text')
        elif wire.units(v) > s['maxLength']:
            say(f"最多 {s['maxLength']} 字", f"at most {s['maxLength']} characters")
        elif _CTRL.search(v) or (strict and rc._HIDDEN.search(v)):
            say('有看不见的字符', 'contains invisible characters')
    elif s['type'] == 'number':
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not s['minimum'] <= v <= s['maximum']:
            say('要是数字，不加引号', 'must be a number, without quotes')
    elif s['type'] == 'array':
        if not isinstance(v, list) or not s['minItems'] <= len(v) <= s['maxItems']:
            return say(f"要 {s['minItems']}–{s['maxItems']} 项的列表", f"must be a list of {s['minItems']}–{s['maxItems']} items")
        for i, x in enumerate(v):
            _walk(x, s['items'], f'{at}[{i}]', bad, strict)
    else:
        if not isinstance(v, dict):
            return say('要是一个对象 {…}', 'must be an object {…}')
        dot = at + '.' if at else ''
        for k in s['required']:
            if k not in v:
                bad.append((dot + k, '缺这一项', 'is missing'))
        for k in v:
            if k not in s['properties']:
                bad.append((dot + str(k)[:40], '没有这个属性，可用的有 ' + '、'.join(s['properties']), 'is not a known property; use ' + ', '.join(s['properties'])))
            else:
                _walk(v[k], s['properties'][k], dot + k, bad, strict)


def _line_ok(s) -> bool:
    return bool(s.strip()) and not _LINES.search(s)


def _rules(v, bad):
    """What a schema can not say; the same checks as parseComponent (components.js)."""
    kind = v['component']
    if kind in ('form', 'choose'):
        if not _line_ok(v['title']) or v['title'].strip()[0] in '/／!！':
            bad.append(('title', '要一行文字，不能以 / 或 ! 开头', 'must be one line and not start with / or !'))
    if kind == 'choose':
        for name, xs in [('questions', [q['label'] for q in v['questions']])] + [(f'questions[{i}].options', q['options']) for i, q in enumerate(v['questions'])]:
            if not all(map(_line_ok, xs)) or len({unicodedata.normalize('NFC', x.strip()) for x in xs}) != len(xs):
                bad.append((name, '每项要一行文字，不能重复', 'each must be one line, without duplicates'))
    if kind == 'flowchart':
        ids = [n['id'] for n in v['nodes']]
        if len(set(ids)) != len(ids):
            bad.append(('nodes', 'id 重复', 'has a duplicate id'))
        for i, e in enumerate(v['edges']):
            if e['from'] not in ids or e['to'] not in ids:
                bad.append((f'edges[{i}]', 'from 和 to 要用 nodes 里已有的 id', 'from and to must be ids listed in nodes'))
    if kind == 'form':
        seen = set()
        for i, f in enumerate(v['fields']):
            at = f'fields[{i}]'
            if not FIELD_ID.fullmatch(f['id']) or f['id'] in seen:
                bad.append((at + '.id', '小写字母开头，只用小写字母、数字、_ 和 -，不能重复', 'must be unique, start with a lowercase letter and use only a-z, 0-9, _ and -'))
            seen.add(f['id'])
            if not _line_ok(f['label']):
                bad.append((at + '.label', '要一行文字', 'must be one line'))
            if SECRET.search(f['id'] + ' ' + f['label']):
                bad.append((at, '表单不收密码、密钥或验证码，改用密钥卡 agentj secret', 'forms never take passwords, keys or codes; use the key card, agentj secret'))
            if (f['type'] == 'select') != ('options' in f):
                bad.append((at + '.options', 'select 要有 options，其他类型不能有', 'select needs options; no other type has them'))
            if 'min' in f and 'max' in f and f['min'] > f['max']:
                bad.append((at + '.min', '不能大于 max', 'must not be above max'))


def read(src: str):
    """One block's source → (the component, []) or (None, [(place, reason zh, reason en), …])."""
    if len(src) > MAX_CHARS:
        return None, [('block', f'超过 {MAX_CHARS} 字符', f'over {MAX_CHARS} characters')]
    try:
        v = json.loads(src)
        json.dumps(v, ensure_ascii=False, allow_nan=False).encode()      # half an emoji can not be sent
    except json.JSONDecodeError as e:
        return None, [(f'line {e.lineno}, column {e.colno}', '不是有效的 JSON（检查引号、逗号和括号）', f'is not valid JSON ({e.msg})')]
    except (ValueError, RecursionError):
        return None, [('block', '不是有效的 JSON', 'is not valid JSON')]
    if not isinstance(v, dict):
        return None, [('block', '要是一个对象 {…}', 'must be one object {…}')]
    schema = schemas().get(v.get('component')) if isinstance(v.get('component'), str) else None
    if schema is None:
        names = ' / '.join(schemas())
        return None, [('component', f'只能是 {names}', f'must be one of: {names}')]
    bad: list = []
    _walk(v, schema, '', bad, v['component'] in ('confirm', 'form', 'choose'))
    if not bad:
        _rules(v, bad)
    return (None, bad[:5]) if bad else (v, [])


def needs_cap(v) -> bool:
    """A form only a page with CAP can draw."""
    return v['component'] == 'form' and any(f['type'] not in OLD_TYPES or set(f) - {'id', 'label', 'type', 'options'} for f in v['fields'])


# ------------------------------------------------------------------ one form engine: agentj.form/v1
def lang_of(v) -> str:
    """The language of the words around the answers: the form's own, so page and host write the same message."""
    return 'zh' if v['component'] == 'choose' or _HAN.search(v['title'] + ''.join(f['label'] for f in v['fields'])) else 'en'


def spec(v) -> dict:
    """A form / a chooser of a reply → agentj.form/v1 (web: formwire.cardSpec)."""
    lang = lang_of(v)
    opts = lambda xs: [{'value': x, 'label': x} for x in dict.fromkeys(xs)]      # noqa: E731
    qs = []
    if v['component'] == 'choose':
        for i, q in enumerate(v['questions']):
            qs.append({'id': f'q{i}', 'type': q['type'], 'label': q['label'], 'required': True, 'options': opts(q['options']),
                       **({'min': 1, 'max': len(q['options'])} if q['type'] == 'multi' else {})})
    else:
        for f in v['fields']:
            q = {'id': f['id'], 'type': f['type'], 'label': f['label']}
            if f['type'] == 'checkbox':
                q.update(type='multi', options=[{'value': 'yes', 'label': T[lang]['yes']}], min=0, max=1)
            elif f.get('optional') is not True:
                q['required'] = True
            if f['type'] == 'select':
                q.update(type='single', options=opts(f['options']))
            if f['type'] in ('text', 'longtext'):
                q['max_length'] = TEXT_MAX if f['type'] == 'text' else LONG_MAX
            if f['type'] == 'number':
                q.update({k: f[k] for k in ('min', 'max', 'unit') if k in f})
            if f.get('value'):
                d = f['value'] if f['type'] != 'number' else _number(f['value'])
                try:
                    q['default'] = forms.value_of(q, d, {}, 'value', None)
                except forms.FormError:
                    pass                       # a prefill that does not fit is left out
            qs.append(q)
    return {'schema': forms.SCHEMA, 'lang': lang, 'mode': 'light', 'title': v['title'].strip(), 'n': len(qs), 'sections': [{'id': 'main', 'questions': qs}]}


def _number(s):
    try:
        x = float(s)
        return int(x) if x.is_integer() else x
    except (ValueError, OverflowError):
        return None


def rows(v, sp: dict, clean: dict) -> list[list[str]]:
    w, out = T[sp['lang']], []
    for q in forms.questions(sp):
        a = clean.get(q['id'])
        if a is not None:
            said = f"{a} {q['unit']}" if q.get('unit') else forms.label_of(q, a, {}, sp['lang'])
        elif q['type'] == 'multi' and v['component'] == 'form':
            said = w['no']
        else:
            continue
        out.append([q['label'].strip(), said])
    return out


def compose(sp: dict, said: list) -> str:
    """The owner's message: `title：label value；label value`."""
    w = T[sp['lang']]
    return sp['title'] + w['colon'] + w['sep'].join(f'{a} {b}' for a, b in said)


# ------------------------------------------------------------------ words
def words(v, lang, *, speech=False, ask=True) -> str:
    """A form, a confirm card or a drawing in plain words. `ask` False (a guest): nothing to answer."""
    w, kind, out = T[lang], v['component'], [one(v['title'])]
    end = w['stop'].strip() if speech else ''
    if kind == 'form':
        for q, f in zip(forms.questions(spec(v)), v['fields']):
            notes = []
            if f['type'] in ('number', 'date'):
                notes.append(w[f['type']])
            if f['type'] == 'checkbox':
                notes.append(w['yesno'])
            if 'min' in q and f['type'] == 'number' or 'max' in q and f['type'] == 'number':
                notes.append(w['range' if 'min' in q and 'max' in q else 'least' if 'min' in q else 'most'].format(a=q.get('min'), b=q.get('max')))
            if q.get('unit'):
                notes.append(one(q['unit']))
            if f['type'] == 'select':
                notes.append(w['single'])
            if f.get('optional') is True:
                notes.append(w['optional'])
            if 'default' in q:
                notes.append(w['filled'].format(x=one(q['default'])))
            out.append(one(f['label']) + (w['open'].format(x=w['or'].join(notes)) if notes else '')
                       + (w['colon'] + w['or'].join(one(o) for o in f['options']) if f['type'] == 'select' else '') + end)
        return '\n'.join(out + ([w['fill']] if ask else []))
    if kind == 'confirm':
        out += [one(v['message']), w['or'].join(one(c) for c in v['choices']) + end]
        return '\n'.join(out + ([w['pick']] if ask else []))
    if kind == 'chart':
        out += [one(x['label']) + w['colon'] + str(x['value']) + end for x in v['items']]
    elif kind == 'flowchart':
        names = {n['id']: one(n['label']) for n in v['nodes']}
        out += [f"{names[e['from']]} → {names[e['to']]}" + end for e in v['edges']]
    elif kind == 'steps':
        out += [one(x['label']) + w['colon'] + STATE[lang][x['status']] + end for x in v['items']]
    elif kind == 'choose':
        out += [one(q['label']) + w['open'].format(x=w[q['type']]) + w['colon'] + w['or'].join(one(o) for o in q['options']) + end for q in v['questions']]
        out += [w['pick']] if ask else []
    return '\n'.join(out)


def salvage(src: str, lang: str) -> str:
    """What a broken component still says: its titles, labels and options, one per line; never its JSON."""
    out = []
    for m in _WORD.finditer(src[:4 * MAX_CHARS]):
        key, s, many = m.groups()
        xs = [s] if s is not None else _STR.findall(many or '')
        # whole or not at all: half a credential would no longer be recognised and masked on its way out
        said = [x for x in (one(rc._HIDDEN.sub('', _plain(x))) for x in xs[:12]) if x and len(x) <= LONG_MAX]
        if not said:
            continue
        if s is None and out:
            out[-1] += T[lang]['colon'] + T[lang]['or'].join(said)
        else:
            out.append(T[lang]['or'].join(said))
        if len(out) >= SHOWN_MAX:
            break
    return '\n'.join(out) or T[lang]['none']


def _plain(s: str) -> str:
    try:
        s = json.loads(f'"{s}"', strict=False)
        s.encode()
        return s
    except ValueError:
        return re.sub(r'\\.|[\ud800-\udfff]', ' ', s)


def display(text: str, lang: str, new_forms: bool, open_: bool = False) -> str:
    """A reply as a page may show it: a broken component in words, and (a page without CAP) a new form in words too."""
    if 'agentj' not in text.lower():
        return text
    lines = text.split('\n')
    for a, b, src, closed in reversed(fences(text)):
        v, _bad = read(src) if closed else (None, ())
        if v is not None and (new_forms or not needs_cap(v)) or not closed and open_:
            continue
        lines[a:b] = _para(words(v, lang) if v else salvage(src, lang))
    return '\n'.join(lines)


def _para(said: str) -> list[str]:
    """Plain lines as Markdown: a hard break after each, their marks inert, a blank line around."""
    return ['', *(re.sub(r'([\\`*_~#>|$<])', r'\\\1', x) + '  ' for x in said.split('\n')), '']


def project(obj: dict, lang: str, new_forms: bool) -> dict:
    """hist_page / hist_turn / an older phone's msg on its way to one page. Copies what it changes."""
    def turn(t):
        r = t.get('reply') if isinstance(t, dict) else None
        if not isinstance(r, dict) or not isinstance(r.get('text'), str):
            return t
        said = display(r['text'], lang, new_forms, t.get('end') == 'open')
        return t if said == r['text'] else {**t, 'reply': {**r, 'text': said}}
    if obj.get('t') == 'hist_page' and isinstance(obj.get('turns'), list):
        return {**obj, 'turns': [turn(t) for t in obj['turns']]}
    if obj.get('t') == 'hist_turn':
        return {**obj, 'turn': turn(obj.get('turn'))}
    if obj.get('t') == 'msg' and obj.get('from') == 'agent' and isinstance(obj.get('text'), str):
        return {**obj, 'text': display(obj['text'], lang, new_forms)}
    return obj


# ------------------------------------------------------------------ submitting
def _find(page, title: str, n: int):
    seen = 0
    for _a, _b, src, closed in fences((page.get('reply') or {}).get('text', '')):
        v = read(src)[0] if closed else None
        if v is not None and v['component'] in ('form', 'choose') and v['title'].strip() == title:
            if seen == n:
                return v
            seen += 1
    return None


def shape(card) -> bool:
    return (isinstance(card, dict) and type(card.get('turn')) is int and isinstance(card.get('title'), str)
            and type(card.get('n')) is int and 0 <= card['n'] < 20 and isinstance(card.get('answers'), dict))


def take(host, s, sid: str, card: dict):
    """A `say.card` → (its reply's page, the record to keep, the owner's words); None = that reply is gone, the words go
    on as an ordinary message. Raises CardError: answered | answer. Synchronous up to `record`: the first one wins."""
    page = host.hist.get(card['turn'])
    v = _find(page, card['title'].strip(), card['n']) if page else None
    if v is None:
        return None
    old = _record(page, card)
    if old is not None and (old.get('sid'), old.get('dev')) != (sid, s.device):
        raise CardError('answered')
    sp = spec(v)
    try:
        clean, _skipped = forms.check(sp, card['answers'])
    except forms.FormError as e:
        raise CardError('required' if e.why == 'required' else 'answer') from None
    said = rows(v, sp, clean)
    if old is not None:                     # this very say was cut off before its message was written: the page it left is void
        for stray in [t for t in host.hist.turns.values() if t.get('end') == 'open' and ((t.get('src') or {}).get('card') or {}).get('sid') == sid]:
            host.hist_update(stray['id'], end='stopped', card={'withdrawn': True})
    return page, {'title': sp['title'], 'n': card['n'], 'at': int(time.time() * 1000), 'by': (s.name or s.device)[:64],
                  'rows': said, 'sid': sid, 'dev': s.device}, compose(sp, said)


def _record(page, card):
    return next((c for c in page.get('cards') or [] if c.get('title') == card['title'].strip() and c.get('n') == card['n']), None)


def record(host, page: dict, rec: dict) -> None:
    host.hist_update(page['id'], cards=[c for c in page.get('cards') or [] if (c['title'], c['n']) != (rec['title'], rec['n'])] + [rec])


def ref(page: dict, rec: dict) -> dict:
    """What the owner's message page (`src.card`) keeps, to find the form again."""
    return {'turn': page['id'], 'title': rec['title'], 'n': rec['n'], 'sid': rec['sid']}


def reopen(host, turn):
    """The message of a submission was withdrawn, removed or could not be handed over: the form can be filled in again.
    → the record that went, for `again`."""
    hist = getattr(host, 'hist', None)
    return drop(host, (((hist and hist.get(turn)) or {}).get('src') or {}).get('card'))


def again(host, turn, rec) -> None:
    """The message ran after all: its submission counts again, unless the form was sent anew meanwhile."""
    page = host.hist.get((((host.hist.get(turn) or {}).get('src') or {}).get('card') or {}).get('turn'))
    if rec and page and not _record(page, rec):
        record(host, page, rec)


def drop(host, r):
    if not isinstance(r, dict):
        return None
    page = host.hist.get(r.get('turn'))
    had = (page or {}).get('cards') or []
    keep = [c for c in had if (c['title'], c['n'], c['sid']) != (r['title'], r['n'], r['sid'])]
    if len(keep) != len(had):
        host.hist_update(page['id'], cards=keep)
        host.st.log('card_reopen', id=page['id'])
    return next((c for c in had if c not in keep), None)


# ------------------------------------------------------------------ written wrongly: once more
def problems(text: str) -> list[dict]:
    out = []
    for i, (_a, _b, src, closed) in enumerate(fences(text), 1):
        bad = read(src)[1] if closed else [('block', '代码块没有结束行 ```', 'has no closing ``` line')]
        out += [{'block': i, 'at': at, 'zh': zh, 'en': en} for at, zh, en in bad]
    return out[:10]


class Rewrite(compose_mod.Send):
    """The one follow-up turn that asks the Agent to write a broken component again. No phone identity, no grants."""

    def __init__(self, host, origin: dict, bad: list):
        from . import local_service_notice, provenance
        zh = host.lang != 'en'
        detail = json.dumps([{'block': b['block'], 'at': b['at'], 'why': b['zh' if zh else 'en']} for b in bad], ensure_ascii=False)
        text = ('上一条回复里的组件写错了，主人看到的是文字版。请照下面的位置和原因改好，只重发改好的组件，前面最多加一句话，不重做别的事。'
                '只有这一次机会：拿不准就直接用文字写清楚，不再用组件。' if zh else
                'A component in your previous reply was written wrongly; the owner sees it in plain words. Fix it using the places and reasons '
                'below and send only the corrected component, with at most one sentence before it. Redo nothing else. This is the only retry: '
                'if you are not sure, say it in plain words without a component.') + '\nCOMPONENT_ERRORS: ' + detail
        page = local_service_notice.open_page(host, 'card_rewrite')
        super().__init__('card-rewrite', secrets.token_urlsafe(16), page['id'], text=text, source=provenance.system())
        self.host, self.origin, self.page, self.agent, self.epoch = host, origin, page, host.agent, host.hist.epoch

    def delivery_allowed(self):
        h = self.host
        return (h.agent is self.agent and not h.stopped() and h.hist.epoch == self.epoch
                and h.hist.get(self.origin['id']) is self.origin and h.hist.get(self.turn) is self.page and self.page.get('end') == 'open')

    async def wait_ready(self):
        if not self.delivery_allowed():
            self.state = 'cancelled'
            if self.host.hist.get(self.turn) is self.page:
                self.host.hist_update(self.turn, end='stopped')
            return False
        return await super().wait_ready()


def rewrite(host, page, send, ok: bool) -> None:
    """The Agent's turn ended. A finished answer to the owner's own phone message with a broken component goes back once;
    a rewrite that is wrong again stays as words, like every other page and channel."""
    if not page or not ok or isinstance(send, Rewrite) or (page.get('reply') or {}).get('part'):
        return                                # (a reply cut into several pages may end inside a block: not the Agent's mistake)
    bad = problems((page.get('reply') or {}).get('text', ''))
    if not bad:
        return
    host.st.log('card_broken', id=page['id'], count=len(bad))
    from . import silent
    if (page.get('src') or {}).get('k') == 'phone' and silent.owner_send(send) and not host.stopped():
        host.agent.submit(Rewrite(host, page, bad))
