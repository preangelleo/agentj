"""Buttons, choosers and step cards of a reply, outside the Web App (vr-button-local-1222).

`[x](settings:do/<id>[=value])` runs only on the paired page (web/public/js/actbtn.js). WeChat, mail and Telegram get
words instead (`outbound`), a voice gets what it can read (`spoken`); nothing here runs a button or taps for the owner.
Ids, names and values: button_registry.json, generated from web/button-registry.json. `agentj button` only prints."""
from __future__ import annotations

import functools
import json
import re
import sys
from difflib import get_close_matches
from pathlib import Path
from urllib.parse import quote

from . import reply_choices as rc

PAGE_ONLY = {'resume'}          # while everything is stopped no channel message reaches the Agent: only the page's tap helps
LOCATOR = re.compile(r'do/([a-z][a-z0-9-]{0,39})(?:=([a-z0-9-]{1,24}))?')
MAX_CHARS = 16000
MARK = {'done': '✓', 'active': '▶', 'waiting': '●', 'failed': '✕', 'pending': '○'}
STATE = {'zh': {'waiting': '等你', 'failed': '没成功', 'done': '已完成', 'active': '进行中', 'pending': '还没开始'},
         'en': {'waiting': 'waiting for you', 'failed': 'did not work', 'done': 'done', 'active': 'in progress', 'pending': 'not started'}}
T = {'zh': {'tap': '{n}：请在手机网页上点', 'say': '，或直接回复我『{n}』', 'end': '。', 'single': '单选', 'multi': '可多选', 'pick': '请用文字回复你的选择。',
            'or': '、', 'colon': '：', 'open': '（{x}）', 'stop': '。'},
     'en': {'tap': '{n}: tap it in the phone web app', 'say': ', or reply "{n}"', 'end': '.', 'single': 'pick one', 'multi': 'pick any', 'pick': 'Please reply with your choice in words.',
            'or': ', ', 'colon': ': ', 'open': ' ({x})', 'stop': '. '}}


@functools.lru_cache(1)
def registry() -> dict:
    rows = json.loads((Path(__file__).parent / 'button_registry.json').read_text('utf-8'))
    return {r['id']: r for r in rows}


def lookup(ref: str):
    """`id[=value]` → (row, face) of an enabled button, else None."""
    m = LOCATOR.fullmatch('do/' + str(ref))
    row = registry().get(m.group(1)) if m else None
    face = row['faces'].get(m.group(2) or '') if row and row['enabled'] else None
    return (row, face) if face else None


def _one(v) -> str:
    """A card's string as one line of plain words: it can not become a link of its own."""
    return re.sub(r'\s+', ' ', v).strip().replace('[', '［').replace(']', '］')


def _card(src: str):
    """The choose / steps object of one agentj block, or None (the page shows a malformed one as source too).
    Same limits as the page (web/reply-components.json): an oversized card stays source and costs nothing here."""
    try:
        v = json.loads(src) if len(src) <= MAX_CHARS else None
        kind = v.get('component') if isinstance(v, dict) else None
        text = lambda cap, *xs: all(isinstance(x, str) and x.strip() and len(x) <= cap for x in xs)      # noqa: E731
        if kind == 'steps':
            ok = text(200, v['title']) and 0 < len(v['items']) <= 12 and all(text(120, x['label'], x.get('note', '-')) and x['status'] in MARK for x in v['items'])
        elif kind == 'choose':
            ok = text(200, v['title']) and 0 < len(v['questions']) <= 5 and all(
                text(200, q['label']) and 1 < len(q['options']) <= 12 and text(100, *q['options']) and q['type'] in ('single', 'multi') for q in v['questions'])
        else:
            ok = False
        json.dumps(v, ensure_ascii=False).encode()          # half an emoji can not be sent: such a card stays source
        return v if ok else None
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return None


def _steps(v, lang, speech):
    w, out = T[lang], [_one(v['title'])]
    for x in v['items']:
        label, state, note = _one(x['label']), x['status'], _one(x.get('note', ''))
        said = w['colon'] + STATE[lang][state] if speech or state in ('waiting', 'failed') else ''
        out.append(('' if speech else MARK[state] + ' ') + label + said + (w['open'].format(x=note) if note else '') + (w['stop'].strip() if speech else ''))
    return '\n'.join(out)


def _choose(v, lang, speech, tap, cap):
    w, qs, out = T[lang], v['questions'], [_one(v['title'])]
    options = [_one(o) for o in qs[0]['options']]
    for q in qs:
        out.append(_one(q['label']) + w['open'].format(x=w[q['type']]) + w['colon'] + w['or'].join(_one(o) for o in q['options']) + (w['stop'].strip() if speech else ''))
    plain = '\n'.join(out)
    # An option with a credential in it stays plain words, for the channel to mask: encoded in a link it would slip through.
    if tap and not speech and len(qs) == 1 and qs[0]['type'] == 'single' and len(options) <= rc.MAX and rc._open(plain) and all(
            len(o) <= cap and rc._open(o) and rc.words('reply:' + quote(o, safe='')) == o for o in options):
        return f"{out[0]}{w['colon']}{_one(qs[0]['label'])}\n" + '\n'.join(f"[{re.sub('[`*_~]', '', o) or o}](reply:{quote(o, safe='')})" for o in options)
    return plain + ('' if speech or not tap else '\n' + w['pick'])


def _links(line, lang, speech, tap):
    out, last = [], 0
    for a, b, label, dest in rc._links(line, 0, 'settings:'):
        hit = lookup(dest[len('settings:do/'):]) if dest.startswith('settings:do/') else None
        words = label
        if hit:
            name, w = hit[1]['label'][lang], T[lang]
            words = name if speech or not tap else w['tap'].format(n=name) + (
                '' if hit[0]['fingerprint'] or hit[0]['id'] in PAGE_ONLY else w['say'].format(n=name)) + w['end']
        out += [line[last:a], words]
        last = b
    return ''.join(out) + line[last:]


def _convert(text, lang, speech=False, tap=True, cap=rc.WORDS_MAX):
    lang, lines, out, i = 'en' if lang == 'en' else 'zh', str(text or '').split('\n'), [], 0
    while i < len(lines):
        f = rc._FENCE.match(lines[i])
        if f:
            mark, end = f.group(1), i + 1
            while end < len(lines) and not re.fullmatch(r'\s{0,3}%s{%d,}\s*' % (re.escape(mark[0]), len(mark)), lines[end]):
                end += 1
            card = _card('\n'.join(lines[i + 1:end])) if end < len(lines) and lines[i].strip()[len(mark):].strip().lower() == 'agentj' else None
            if card:
                out.append(_steps(card, lang, speech) if card['component'] == 'steps' else _choose(card, lang, speech, tap, cap))
            else:
                out += lines[i:end + 1]
            i = end + 1
            continue
        line = lines[i]
        if not tap and 'reply:' in line.lower():            # a guest answers nothing by link, and the masking can not read an encoded one
            for a, b, label, _dest in reversed(rc._links(line, 0)):
                line = line[:a] + label + line[b:]
        out.append(line if rc._QUOTE.match(line) or 'settings:' not in line else _links(line, lang, speech, tap))
        i += 1
    return '\n'.join(out)


def outbound(text, lang, *, owner=True, cap=rc.WORDS_MAX) -> str:
    """A reply on its way to WeChat / mail / Telegram. `owner` False (a guest, a group): names only, nothing to press or answer.
    A lone single-choice question becomes reply: links — reply_choices then numbers them (or makes Telegram buttons)."""
    return _convert(text, lang, tap=owner, cap=cap)


def spoken(text, lang) -> str:
    """The same reply for a voice: a button is its name, a chooser its questions and options, a step its state."""
    return _convert(text, lang, speech=True)


# ------------------------------------------------------------------ agentj button list | show
def add_parser(sub) -> None:
    p = sub.add_parser('button', help='回复里能放的按钮，只打印：list 列出 · show 编号[=值] 打印那一行 / buttons a reply can carry, print only')
    p.add_argument('action', choices=['list', 'show'], help='list 列出 · show 打印能贴进回复的那一行 / list them, or print the line to paste into a reply')
    p.add_argument('ref', nargs='*', help='show：编号[=值]，可写多个 / id[=value], one or more')
    p.add_argument('--json', action='store_true')
    p.set_defaults(fn=command)


def command(a) -> int:
    from . import preferences
    rows = [r for r in registry().values() if r['enabled']]
    lang = 'en' if preferences.get(preferences.effective(), 'appearance.language', 'zh') == 'en' else 'zh'
    every = {r['id'] + (v and '=' + v): f['label'][lang] for r in rows for v, f in r['faces'].items()}
    if a.action == 'list':
        if a.json:
            print(json.dumps([{'id': r['id'], 'name': r['name'][lang], 'values': r['values'], 'fingerprint': r['fingerprint']} for r in rows], ensure_ascii=False))
        else:
            for ref, name in every.items():
                print(f"{ref}\t{name}" + ('\t' + ('要指纹' if lang == 'zh' else 'fingerprint') if lookup(ref)[0]['fingerprint'] else ''))
        return 0
    bad = [x for x in a.ref if x not in every]
    if bad or not a.ref:
        near = [*dict.fromkeys(n for x in bad for n in get_close_matches(x, every, 3, 0))][:3] or list(every)[:3]
        head = ('没有这个按钮：' if lang == 'zh' else 'no such button: ') + ' '.join(bad) if bad else ('要写编号' if lang == 'zh' else 'an id is needed')
        print(head + ('。最接近的：' if lang == 'zh' else '. Closest: ') + ' · '.join(near), file=sys.stderr)
        return 2
    lines = [f'[{every[x]}](settings:do/{x})' for x in a.ref]
    print(json.dumps(lines, ensure_ascii=False) if a.json else ' '.join(lines))
    return 0
