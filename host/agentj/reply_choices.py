"""R-0105 (chairman 12-11): the Agent's one-tap answers `[选项](reply:选项)` outside the Web App.

Parsed like md.js replyRef (one line, ≤ 200, no control / hidden character, never a /command; never inside a quote or
code). Telegram: the owner's private chat gets them as inline keyboard buttons (`Buttons`): callback_data is a short random
id the host made and keeps, never the words; only a tap from the enrolled owner's private chat on the very message the
host sent counts, once per set, and becomes the same message as the owner typing those words there (telegram.incoming).
WeChat / mail: a numbered list at the end (`listing`); the owner's next bare number on that channel, while the latest list
is unexpired, is those words (`take`). Neither ever answers a card: channel text never does."""
from __future__ import annotations

import re
import secrets
import time
import unicodedata
from pathlib import Path
from urllib.parse import unquote

MAX, WORDS_MAX, BUTTON_MAX = 8, 200, 64        # replybtn.GROUP_MAX, md.REPLY_MAX, a Telegram button shown whole
TTL, LIST_TTL, KEEP = 24 * 3600, 24 * 3600, 256
_ID = re.compile(r'aj1:[A-Za-z0-9_-]{16}')
_FENCE, _QUOTE = re.compile(r'^\s{0,3}(`{3,}|~{3,})'), re.compile(r'^\s{0,3}>')
_CODE = re.compile(r'(`{1,32}).+?\1')      # bounded: a long run of ticks may not cost cubic time
_PAREN = re.compile(r'\\.|[()]', re.S)
_HIDDEN = re.compile('[\u007f-\u00a0\u00ad\u034f\u061c\u115f\u1160\u1680\u17b4\u17b5\u180b-\u180f\u2000-\u200f\u2028-\u202f'
                     '\u205f-\u206f\u2800\u3164\ufe00-\ufe0d\ufeff\uffa0\ufff0-\ufffb\ue000-\uf8ff\U0001bca0-\U0001bca3'
                     '\U0001d159\U0001d173-\U0001d17a\U000e0000-\U000e0fff\U000f0000-\U0010ffff]')
_SEP = re.compile(r'[\s|｜/／、，,·•]*')
_NUM = re.compile(r'\s*([0-9０-９]{1,2})\s*[.。．、)）]?\s*')
T = {'zh': ('回复数字即可：', '已发送：', '这个按钮已失效（已回复过或已过期），请直接打字回复。'),
     'en': ('Reply with a number:', 'Sent: ', 'This button no longer works (already answered or expired); please type your reply.')}


def now():
    return time.time()


def _unseen(v):
    if _HIDDEN.search(v):
        return True
    prev = ''
    for c in v:
        cat = unicodedata.category(c)
        if c in '\ufe0e\ufe0f':
            if not prev or unicodedata.category(prev) != 'So':
                return True
        elif cat[0] in 'CM' or cat in ('Zl', 'Zp'):      # stricter than the phone: every combining mark stays words
            return True
        prev = c
    return False


def words(dest, label=''):
    """md.replyRef: the words a tap sends, or None."""
    v = dest[6:]
    if '%' in v:
        try:
            v = unquote(v, errors='strict')
        except UnicodeDecodeError:
            pass
    v = (v or re.sub(r'[*_`~]', '', label)).strip()
    if not v or len(v) > WORDS_MAX or re.search(r'[\x00-\x1f]|[ \u3000]{2}', v) or v[0] in '/／' or _unseen(v):
        return None
    return v


def _links(line, base, scheme='reply:'):
    """(start, end, label, dest) of each [label](reply:… | scheme…) in one line; code spans are masked."""
    s = _CODE.sub(lambda m: '\0' * len(m.group(0)), line)
    close, opened, out, i, k = {}, [], [], 0, -1
    for m in _PAREN.finditer(s):                       # each ( → its ), once per line: a line of unclosed links stays cheap
        if m.group(0) == '(':
            opened.append(m.start())
        elif m.group(0) == ')' and opened:
            close[opened.pop()] = m.start()
    while (i := s.find('[', i)) >= 0:
        k = k if k > i else s.find('](', i)
        if k < 0:
            break
        i, p = s.rfind('[', i, k), k + 2               # a label holds no bracket: only the last [ can open this link
        label = s[i + 1:k]
        if (i and s[i - 1] in '!\\') or re.search(r'[\]\0]', label):
            i += 1
            continue
        while p < len(s) and s[p] == ' ':
            p += 1
        if s[p:p + 1] == '<':
            st, e = p + 1, s.find('>', p)
            end, p = e, e + 1 if e > 0 else len(s)
        else:
            st, p = p, close.get(k + 1, len(s))
            end = p
        if s[p:p + 1] == ')' and s[st:min(end, st + len(scheme))].lower() == scheme:
            dest = s[st:end] if s[st - 1] == '<' else s[st:end].rstrip()
            out.append((base + i, base + p + 1, label, re.sub(r'\\([!-/:-@\[-`{-~])', r'\1', dest)))
            i = p + 1
        else:
            i += 1
    return out


def _open(w):
    """The words carry no credential: percent-encoding hid them from the masking the reply went through before this."""
    from .privacy import owner_text
    w = w.replace(str(Path.home()), '~')
    return owner_text(w) == w


def choices(text, cap=WORDS_MAX, keep=None):
    """→ (text with every reply link shown as its label and a trailing run of chosen ones removed, ≤ MAX unique words)."""
    text, spans, at, fence = str(text or ''), [], 0, None
    for line in text.split('\n'):
        f = _FENCE.match(line)
        if fence:
            fence = None if f and f.group(1)[0] == fence else fence
        elif f:
            fence = f.group(1)[0]
        elif not _QUOTE.match(line):
            spans += _links(line, at)
        at += len(line) + 1
    says, chosen = [], set()
    for n, (_a, _b, label, dest) in enumerate(spans):
        w = words(dest, label)
        if w and len(w) <= cap and len(says) < MAX and _open(w) and (keep is None or keep(w)):
            chosen.add(n)
            says += [w] if w not in says else []
    cut, end = set(), len(text.rstrip())
    for n in range(len(spans) - 1, -1, -1):
        if n not in chosen or _SEP.fullmatch(text[spans[n][1]:end]) is None:
            break
        cut.add(n)
        end = spans[n][0]
    if not text[:end].strip():
        cut = set()
    out, last = [], 0
    for n, (a, b, label, _d) in enumerate(spans):
        out += [text[last:a], '' if n in cut else label]
        last = b
    shown = ''.join(out) + text[last:]
    return (shown.rstrip() if cut else shown), says


def listing(says, lang, escape=False):
    head = T['en' if lang == 'en' else 'zh'][0]
    esc = (lambda w: re.sub(r'([\\`*_{}\[\]()#+\-.!|>~])', r'\\\1', w)) if escape else (lambda w: w)
    return ('\n\n' + head + ''.join(f'\n{n}. {esc(w)}' for n, w in enumerate(says, 1))) if says else ''


def offer(host, key, says):
    """The latest reply on this channel was sent: its list (or none) replaces the one before."""
    lists = host.__dict__.setdefault('_reply_lists', {})
    lists[key] = (list(says), now()) if says else None


def take(host, key, text):
    """A bare number answering the latest unexpired list → its words (used once); anything else → None."""
    m = _NUM.fullmatch(str(text or ''))
    lists = getattr(host, '_reply_lists', None) or {}
    got = lists.get(key) if m else None
    if not got or now() - got[1] > LIST_TTL:
        return None
    n = int(unicodedata.normalize('NFKC', m.group(1)))
    if not 1 <= n <= len(got[0]):
        return None
    lists[key] = None
    return got[0][n - 1]


def answer(say, lang):
    t = T['en' if lang == 'en' else 'zh']
    return t[2] if say is None else (t[1] + say)[:190]


class Buttons:
    """Telegram: id → (its set, index). A set is bound to the chat, message id and enrollment its message went out on."""

    def __init__(self):
        self.ids = {}

    def make(self, says):
        s = {'says': list(says), 'ids': ['aj1:' + secrets.token_urlsafe(12) for _ in says], 'used': False}
        return s, {'inline_keyboard': [[{'text': w, 'callback_data': i}] for w, i in zip(says, s['ids'])]}

    def bind(self, s, chat, mid, cfg):
        s.update(chat=chat, mid=mid, cfg=dict(cfg), at=now())
        for n, i in enumerate(s['ids']):
            self.ids[i] = (s, n)
        old = [i for i, (x, _n) in self.ids.items() if x['used'] or now() - x['at'] > TTL]
        old += list(self.ids)[:max(0, len(self.ids) - len(old) - KEEP)]
        for i in old:
            self.ids.pop(i, None)

    def tap(self, cq, cfg):
        """→ (words, True) a real tap; (None, False) the owner's private chat but no live button; (None, None) ignored."""
        frm, msg, owner = cq.get('from'), cq.get('message'), cfg.get('owner_id')
        if not (isinstance(frm, dict) and isinstance(msg, dict) and isinstance(cq.get('id'), str)) or 'inline_message_id' in cq:
            return None, None
        chat = msg.get('chat') if isinstance(msg.get('chat'), dict) else {}
        if (type(owner) is not int or type(frm.get('id')) is not int or frm.get('is_bot') or frm['id'] != owner
                or chat.get('id') != owner or type(chat.get('id')) is not int or chat.get('type') != 'private'):
            return None, None
        data = cq.get('data')
        hit = self.ids.get(data) if isinstance(data, str) and len(data.encode()) <= 64 and _ID.fullmatch(data) else None
        s = hit[0] if hit else None
        if (s is None or s['used'] or now() - s['at'] > TTL or s['chat'] != owner or type(msg.get('message_id')) is not int
                or s['mid'] != msg['message_id'] or s['cfg'] != cfg):
            return None, False
        s['used'] = True
        for i in s['ids']:
            self.ids.pop(i, None)
        return s['says'][hit[1]], True
