"""Claude native modals: local screen → existing signed question → freshly verified fixed keys.

P538 (#303): a TUI menu is shown on the owner's paired phones as it stands — title, numbered rows with their description
column, the ❯ row — and a tapped row is reached with ↑/↓ and confirmed, each step re-read from the screen first. The model
picker is offered with versioned names and confirmed with `s` (this session only, the same as the phone's model label).
A modal whose rows cannot be read is shown as its screen text with an ↑ ↓ Enter Esc keypad, never as Esc alone.
Menu and screen text go only into the end-to-end signed question (credentials redacted, privacy.owner_text); nothing of
it is logged (approvals.log keeps hashes). Rewind and compact wait for a signed choice. Generic menus exclude
permissions. Native dialogs have a separate signed route with a live registry and screen check. A native question box the hooks
stopped waiting on (host restart, hook timeout) can still be answered from a paired phone as an ordinary menu.
P539: the "Session paused" card names only model names that pass a strict pattern; 「改一改再发」 hands the owner's OWN
phone message back to that phone.
vr-cloud-menu-rewind-1224: dialogs are read by their frame (_frame): the /rewind list offers its records, /config and
/permissions are Esc-only panels, unnumbered lists are the whole screen with the keypad.
"""
from __future__ import annotations
import asyncio
import codecs
import os
import re
import time
import unicodedata
from .text import pick
from . import shared_read_dialog as outside, shared_dialog


class _Dim(str):
    """A cell drawn grey (inverse too or not): a hint, or the suggestion Claude Code shows in its empty prompt."""


class _Inverse(str):
    """A cell drawn inverse and not grey: the cursor standing on it, or a selection in the owner's own words."""


class Screen:
    """Bounded visible PTY surface, not scrollback. Incremental UTF-8/CSI/OSC. 0378: a harmless or unknown well-formed
    sequence (charset designators, keypad modes, private-prefix CSI such as `ESC [ > 0 q`) is skipped — it used to leave
    the surface invalid or pending for good, so no dialog could be read at all. Only a scroll region we do not model
    keeps the text withheld, until the next full clear."""
    _CSI = re.compile(r'\x1b\[([<=>?]?)([0-9;:]*)([ -/]*)([@-~])')
    _CSI_PART = re.compile(r'\x1b\[[<=>?]?[0-9;:]*[ -/]*')
    _STR = re.compile(r'\x1b[\]P_^X].*?(?:\x07|\x1b\\)', re.S)
    _NF = re.compile(r'\x1b[ -/]+[0-~]')

    def __init__(self, rows=40, cols=120):
        self.rows, self.cols = rows, cols
        self.grid = [[' '] * cols for _ in range(rows)]
        self.y = self.x = 0
        self.saved = (0, 0)
        self.pending = ''
        self.decoder = codecs.getincrementaldecoder('utf-8')('replace')
        self.valid = True
        self.dim = self.inverse = False
        self.skip = False             # inside an over-long OSC/DCS string: dropped up to its terminator

    def _line(self): return [' '] * self.cols

    def _down(self):
        self.y += 1
        if self.y >= self.rows:
            self.grid.pop(0); self.grid.append(self._line()); self.y = self.rows - 1

    def feed(self, data):
        s = self.pending + self.decoder.decode(data)
        self.pending = ''
        if self.skip:
            m = re.search(r'\x07|\x1b\\', s)
            if not m: return
            self.skip = False; s = s[m.end():]
        i = 0
        while i < len(s):
            c = s[i]
            if c == '\x1b':
                rest = s[i:i+2]
                if len(rest) < 2:
                    self.pending = s[i:]; break
                k = rest[1]
                if k == '[':
                    m = self._CSI.match(s, i)
                    if m:
                        self._csi(m[1], m[2], m[3], m[4]); i = m.end(); continue
                    if self._CSI_PART.fullmatch(s, i) and len(s) - i <= 256:
                        self.pending = s[i:]; break          # cut by the read boundary: the rest comes with the next chunk
                    i += 2; continue                         # malformed: drop the introducer, never stall on it
                if k in ']P_^X':
                    m = self._STR.match(s, i)
                    if m:
                        i = m.end(); continue
                    if len(s) - i <= 8192: self.pending = s[i:]
                    else: self.skip = True
                    break
                if ' ' <= k <= '/':
                    m = self._NF.match(s, i)                 # ESC ( B · ESC ) 0 · ESC # 8 …: nothing we show
                    if m:
                        i = m.end(); continue
                    if len(s) - i <= 8:
                        self.pending = s[i:]; break
                    i += 2; continue
                if k == '7': self.saved = (self.y, self.x)
                elif k == '8': self.y, self.x = self.saved
                elif k == 'D': self._down()
                elif k == 'E': self.x = 0; self._down()
                elif k == 'M':
                    if self.y: self.y -= 1
                    else: self.grid.pop(); self.grid.insert(0, self._line())
                elif k == 'c':
                    self.grid = [self._line() for _ in range(self.rows)]; self.y = self.x = 0; self.valid = True
                i += 2; continue                             # ESC = · ESC > · anything else two bytes long: skipped
            if c == '\r': self.x = 0
            elif c == '\n': self._down()
            elif c == '\b': self.x = max(0, self.x - 1)
            elif c == '\t': self.x = min(self.cols - 1, (self.x // 8 + 1) * 8)
            elif c >= ' ' and c != '\x7f' and not unicodedata.combining(c):
                if self.x >= self.cols:
                    self.x = 0; self.y = min(self.rows - 1, self.y + 1)
                self.grid[self.y][self.x] = _Dim(c) if self.dim else _Inverse(c) if self.inverse else c
                w = 2 if unicodedata.east_asian_width(c) in ('W', 'F') else 1
                if w == 2 and self.x+1 < self.cols: self.grid[self.y][self.x+1] = ''
                self.x += w
            i += 1

    def _csi(self, prefix, args, inter, cmd):
        if prefix in ('<', '=', '>') or inter or ':' in args:
            return                                           # device queries, key protocols, cursor style: no screen change
        try: a = [int(n or 0) for n in args.split(';')][:16]
        except ValueError: return
        n = a[0] or 1
        if prefix == '?':
            if cmd not in ('J', 'K'): return                 # DEC private modes / reports (`?25l`, `?2004h`, `?u`)
        if cmd in ('H', 'f'): self.y, self.x = min(self.rows-1,n-1), min(self.cols-1,(a[1] or 1)-1 if len(a)>1 else 0)
        elif cmd == 'A': self.y = max(0,self.y-n)
        elif cmd in ('B', 'e'): self.y = min(self.rows-1,self.y+n)
        elif cmd in ('C', 'a'): self.x = min(self.cols-1,self.x+n)
        elif cmd == 'D': self.x = max(0,self.x-n)
        elif cmd == 'E': self.y, self.x = min(self.rows-1,self.y+n), 0
        elif cmd == 'F': self.y, self.x = max(0,self.y-n), 0
        elif cmd in ('G', '`'): self.x = min(self.cols-1,n-1)
        elif cmd == 'd': self.y = min(self.rows-1,n-1)
        elif cmd in ('J','K'):
            mode=a[0]
            for y in range(self.rows) if cmd=='J' else [self.y]:
                for x in range(self.cols):
                    if mode in (2,3) or (mode==0 and (y,x)>=(self.y,self.x)) or (mode==1 and (y,x)<=(self.y,self.x)):
                        self.grid[y][x]=' '
            if cmd=='J' and mode in (2,3): self.valid=True
        elif cmd == 's': self.saved=(self.y,self.x)
        elif cmd == 'u': self.y,self.x=self.saved
        elif cmd == 'X':
            for x in range(self.x, min(self.cols, self.x+n)): self.grid[self.y][x]=' '
        elif cmd in ('@', 'P'):
            row, x, n = self.grid[self.y], min(self.x, self.cols), min(n, self.cols)
            row[x:] = ([' ']*n + row[x:])[:self.cols-x] if cmd == '@' else row[x+n:] + [' ']*min(n, self.cols-x)
        elif cmd in ('L', 'M', 'S', 'T'):
            at = self.y if cmd in ('L', 'M') else 0
            for _ in range(min(n, self.rows)):
                if cmd in ('L', 'T'): self.grid.pop(); self.grid.insert(at, self._line())
                else: self.grid.pop(at); self.grid.append(self._line())
        elif cmd == 'r':
            # a partial scroll region moves lines in ways this surface does not model: withhold the text until a full clear
            if not (a[0] in (0, 1) and (len(a) < 2 or a[1] in (0, self.rows))): self.valid=False
        elif cmd == 'm' and not prefix: self._sgr(a)
        # everything else (colours, modes `h`/`l`, reports `n`/`c`/`t`, …) changes nothing that is read here

    def _sgr(self, a):
        """Only dim and inverse are kept (text(ghost=False)); a colour's own numbers are stepped over."""
        i = 0
        while i < len(a):
            n = a[i]
            if n in (38, 48, 58): i += {5: 2, 2: 4}.get(a[i + 1] if i + 1 < len(a) else 0, 0)
            elif n == 0: self.dim = self.inverse = False
            elif n == 2: self.dim = True
            elif n == 7: self.inverse = True
            elif n == 22: self.dim = False
            elif n == 27: self.inverse = False
            i += 1

    def text(self, ghost=True):
        """ghost=False: a grey suggestion in the prompt line reads as blank."""
        return '\n'.join(''.join(self._typed(row) if not ghost else row).rstrip() for row in self.grid) if self.valid and not self.pending and not self.skip else ''


    @staticmethod
    def _typed(row):
        at = next((i for i, c in enumerate(row) if c.strip()), None)
        rest = [c for c in row[at + 1:] if c.strip()] if at is not None and row[at] == '❯' else []
        # a suggestion is grey all through; only its first cell may be plain inverse, the cursor standing in front of it.
        # Inverse alone is never a suggestion: that is the cursor on, or a selection of, what the owner typed.
        if isinstance(rest[-1] if rest else None, _Dim) and all(isinstance(c, _Dim) for c in rest[1:]) \
                and isinstance(rest[0], (_Dim, _Inverse)):
            return row[:at + 1]
        return row


def detect(text):
    """Only active, anchored native dialogs. Never a historical quote above a new input prompt."""
    if not isinstance(text, str): return None
    text = text[-12000:]
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines: return None
    if outside.TITLE in lines[-24:] or outside.QUESTION in lines[-12:]:
        return None  # a changed or partial permission dialog never becomes a keypad
    frame = _frame(text)
    settings = frame and _settings(frame)      # before the secret check: /status names where the API key comes from
    if settings: return settings
    if _SECRET_PROMPT.search('\n'.join(lines[-18:])): return None
    offer = _autocompact_offer(lines) or _panel(lines) or _toggles(text) or (frame and (_rewind(frame) or _list(frame)))
    if offer: return offer
    hint, n = _foot(lines)
    if n > 1: lines[-n:] = [hint]              # a narrow terminal wraps the key hint
    if any(re.match(r'^[❯>](?!\s*\d{1,2}\.)', line) for line in lines[-2:]): return None
    tail = '\n'.join(lines[-18:])
    if not _ESC.search(tail): return None
    end = max(i for i, line in enumerate(lines) if _ESC.search(line))
    if end < len(lines) - 2 or any(_RULE.match(x) or re.match(r'^[❯>](?!\s*\d{1,2}\.)', x) for x in lines[end + 1:]):
        return None
    if re.search(r'^(?:❯\s*)?Rewind\s*$', tail, re.M) and 'Restore the code and/or conversation' in tail:
        return {'kind':'rewind','reset':'','keys':[]}
    quota = re.search(r"You[’']ve hit your (?:(?:session|weekly|usage) )?limit[^\n]*?resets\s+(\d{1,2}(?::\d{2})?\s*(?:am|pm)\b|\d{1,2}:\d{2}\b)",tail,re.I)
    if quota and 'What do you want to do?' in tail:
        labels = []
        cursor = None
        known = (r'Stop and wait', r"Don[’']t continue", r'(?:Use )?(?:extra )?usage credits', r'Upgrade(?: your plan)?')
        for line in lines[-12:]:
            m = re.fullmatch(r'(?:❯\s*)?([1-4])\.\s+(.+)',line)
            if m:
                num=int(m[1])
                if line.startswith('❯'): cursor = num
                if re.fullmatch(known[num-1],m[2],re.I): labels.append(m[1])
                else: return None
        if labels == ['1','2','3','4']:
            return {'kind':'quota','reset':quota[1].strip(),'keys':labels,'cursor':cursor}
    paused = _paused(lines)
    if paused:
        return paused
    start = max((i for i in range(end) if _RULE.match(lines[i]) or re.match(r'^[❯>](?!\s*\d{1,2}\.)', lines[i])), default=-1)
    if end - start < 2: return None             # a hint right under a rule is a status line, not a modal
    region = lines[start + 1:end + 1]
    if _PERMISSION.search('\n'.join(region[-24:])) or any(_ANSWER.match(m[3]) for m in map(_MROW.match, region) if m):
        return None
    if _PAID.search('\n'.join(region[-24:])) or any(x.strip(_BOX) == 'Session paused' for x in region): return None
    wide = frame and frame['foot'] and frame['lines'][0] in region       # a narrow terminal wraps one row over many lines
    return parse_menu(region) or (wide and parse_menu(frame['lines'] + [frame['foot']], gap=8)) or screen_card(region)


_SECRET_PROMPT = re.compile(r'(?:password|passphrase|api key|access token|verification code|验证码|密码)\s*[:?：？]|'
                           r'(?:enter|paste|type) (?:your |the )?(?:api key|password|passphrase|access token)', re.I)
_PERMISSION = re.compile(r"Do you want to|Would you like to proceed|Allow (?:once|always)|Don.t allow|Yes, and don.t ask|\(y/n\)|"
                         r"tell Claude what to do|auto-accept|approve edits|bypass permissions|Yes, I accept|"
                         r"trust (?:the files|this folder)|New MCP server|MCP servers? (?:found|in this project)", re.I)
_ANSWER = re.compile(r"(?:Yes|No|Allow|Deny|Approve|Reject|Trust|Don.t|Always|Never)\b", re.I)
_PAID = re.compile(r"usage credits|extra usage|Upgrade (?:your )?plan", re.I)
_MROW = re.compile(r'^(❯\s*)?(\d{1,2})\.\s+(\S.*?)(\s+✔)?(?:\s{2,}(\S.*?))?\s*$')
_RULE = re.compile(r'^[─━═—\-]{6,}$')
_ESC = re.compile(r'Esc(?:ape)? to (?:cancel|exit|close|go back)', re.I)
MAX_ROWS = 15                      # the phone card holds 16 options: rows + Esc
_BOX = '│┃|╭╮╰╯─━┌┐└┘ \t'
_NAME = r'[A-Za-z0-9][A-Za-z0-9 .\-]{0,39}'


_OFFER_HINT = re.compile(r'↑/↓ choose · ←/→ change size · enter confirm · esc not now', re.I)   # vr-cc2341: hints change case
_OFFER_ROW = re.compile(r'(❯\s*)?(?:Keep auto \([0-9.]+[km]? tokens\)|Autocompact at ‹ [0-9.]+[km]? › tokens)')


def _autocompact_offer(lines):
    """0378: Claude Code 2.1.323's one-time "We recommend compacting earlier" advisory, exactly: the title under the
    dialog's rule, its two rows (one ❯), and the `esc not now` key hint as the last line of the screen. It asks for no
    permission and Esc changes nothing ("Autocompact unchanged"). Fail closed on the WHOLE visible screen: anything
    permission-, answer-, paid- or "Session paused"-like, or any `Esc to cancel` hint anywhere, and it is not this
    (security F4: a real box above a forged block must never be reached by the advisory's Esc)."""
    if not _OFFER_HINT.fullmatch(lines[-1]): return None
    screen = '\n'.join(lines)
    if _PERMISSION.search(screen) or _PAID.search(screen) or _ESC.search(screen): return None
    if any(x.strip(_BOX) == 'Session paused' for x in lines): return None
    if any(_ANSWER.match(m[3]) for m in map(_MROW.match, lines) if m): return None
    end = len(lines) - 1
    start = max((i for i in range(end) if _RULE.match(lines[i])), default=-1)
    if start < 0: return None
    region = lines[start + 1:end]
    if not region or region[0] != 'We recommend compacting earlier' or len(region) > 16: return None
    rows = [m for m in map(_OFFER_ROW.fullmatch, region) if m]
    if len(rows) != 2 or sum(bool(m[1]) for m in rows) != 1: return None
    return {'kind': 'autocompact_offer', 'reset': '', 'keys': []}


_PANEL_TOP = re.compile(r'^(?:▔{6,}|─{6,})$')
_PANEL_HINT = re.compile(r'↑/↓ to navigate(?: · [^·]{1,40}){1,2} · Esc to cancel', re.I)   # 2.1.341: `esc to cancel`
PANEL_ROWS = 24


def _panel(lines):
    """0311 (st_wTy7): a Claude Code settings panel whose rows carry no numbers (2.1.336 `/auto-mode-setup`: "Teach auto
    mode about your environment?"): the ▔ top border, a title, rows with exactly one ❯, and the key hint as the last line
    of the screen. The generic reader took its ❯ row for an input prompt — no card at all with the ❯ on the last rows, a
    card without the title otherwise. Offered with Esc only: Enter on such a panel can mean "Continue". Fail closed on the
    WHOLE visible screen, as 0378's F4 (security r1 F1: a real box above a forged ▔ block must never get this Esc):
    anything permission-, answer-, paid- or "Session paused"-like, or another `Esc to …` hint, and it stays at the
    computer. A panel with numbered rows is a menu: left to the P538 reader (its rows, not only Esc)."""
    if not _PANEL_HINT.fullmatch(lines[-1]): return None
    whole = '\n'.join(lines)
    if _PERMISSION.search(whole) or _PAID.search(whole) or _ESC.search('\n'.join(lines[:-1])): return None
    if any(_ANSWER.match(x) for x in lines[-1].split(' · ')[1:-1]): return None
    if any(x.strip(_BOX) == 'Session paused' for x in lines): return None
    if any(_ANSWER.match(m[3]) for m in map(_MROW.match, lines) if m): return None
    if any(_ANSWER.match(x.strip().lstrip('❯ ')) for x in lines if x.strip().startswith('❯')): return None
    top = max((i for i, x in enumerate(lines) if _PANEL_TOP.fullmatch(x)), default=-1)
    region = lines[top + 1:-1]
    if top < 0 or not 2 <= len(region) <= PANEL_ROWS: return None
    cursor = [i for i, x in enumerate(region) if x.startswith('❯')]
    if len(cursor) != 1 or cursor[0] == 0 or any(_RULE.match(x) or x.startswith('>') for x in region): return None
    if any(_ANSWER.match(x.lstrip('❯ ')) for x in region): return None
    if any(_MROW.match(x) for x in region): return None
    return {'kind': 'panel', 'reset': '', 'keys': [], 'title': _clip(_owner(region[0]), 120),
            'lines': [x.rstrip()[:160] for x in region] + [lines[-1][:160]]}


# vr-cloud-menu-rewind-1224: dialogs of 2.1.354 / 2.1.357 read by their frame (top border … key hint as the last line of the
# screen), so a ❯ row that looks like typed text is not taken for the input prompt. The prompt itself always has its own
# closing border and status line under it, whatever is typed in it.
_FOOT = re.compile(r'(?:(?:↑/↓|←/→|[↑↓/]|enter|space|tab|shift\+tab|ctrl\+[a-z]|[a-z]) to [^·↑↓←→]{1,40} · )*'
                   r'esc(?:ape)? to (?:cancel|close|exit|go back)', re.I)
_TOP = re.compile(r'▔{6,}|─{6,}|(?:▔+ )?[^▔]{10,} ▔+')   # a burst of arrow keys makes 2.1.35x write a tip into the ▔ border
_CUT = re.compile(r'(?:.*\s)?↓(?: \d+ more)?|(?:[^·]{1,40} · )+esc(?: to)?', re.I)       # the hint is below the screen's edge
_SETTINGS = re.compile(r'(Settings)\s{2,}Status\b.*|(Permissions)\s{2,}\S.*')
_MORE = re.compile(r'([↑↓]) (\d{1,5}) more')
_REWIND_SUB = 'Restore the code and/or conversation to the point before…'
_REWIND_ASK = 'Restore to the point before you sent this message:'
_REWIND_ZH = {'No code changes': '没有改代码', 'Code changes unknown': '代码改动未知', '(current)': '（当前）',
              'Restore code and conversation': '代码和对话都回退', 'Restore conversation': '只回退对话', 'Restore code': '只回退代码',
              'Summarize from here': '从这里往后压缩成摘要', 'Summarize up to here': '把这里之前压缩成摘要', 'Never mind': '不回退'}
REWIND_ROWS = 13                   # the phone card holds 16 options: rows + earlier + later + Esc


def _foot(lines):
    """(the key hint that ends the screen, how many lines it is wrapped over); (None, 0) without one."""
    for n in range(min(4, len(lines)), 0, -1):
        hint = ' '.join(lines[-n:])
        if _FOOT.fullmatch(hint): return hint, n
    return None, 0


def _frame(text):
    """The dialog at the bottom of the screen: the lines between its top border and its key hint. None for the input box."""
    raw = [x.rstrip() for x in text.splitlines()]
    while raw and not raw[-1].strip(): raw.pop()
    top = max((i for i, x in enumerate(raw) if _TOP.fullmatch(x.strip())), default=-1)
    if top < 0: return None
    above = [x.strip() for x in raw[:top] if x.strip()]
    rule = max((i for i, x in enumerate(above) if _RULE.match(x)), default=-1)
    # maybe the closing border of the input box, with a status line under it: only a dialog known by its words counts then
    boxed = '─' in raw[top] and rule >= 0 and above[rule + 1:] and above[rule + 1].startswith('❯')
    body = raw[top + 1:]
    at = [i for i, x in enumerate(body) if x.strip()]
    foot, n = _foot([body[i].strip() for i in at])
    if n: body, at = body[:at[-n]], at[:-n]
    lines = [body[i].strip() for i in at]
    if len(lines) < 2 or lines[0][0] in '❯>': return None
    return {'above': above, 'body': body, 'lines': lines, 'foot': foot, 'boxed': bool(boxed)}


def _live_above(above):
    """Another dialog may still be open above the border (0378 F4 / 0311 F1): nothing below it is offered then."""
    whole = '\n'.join(above)
    return bool(_PERMISSION.search(whole) or _PAID.search(whole) or _ESC.search(whole)
                or any(x.strip(_BOX) == 'Session paused' for x in above)
                or any(_ANSWER.match(m[3]) for m in map(_MROW.match, above) if m))


def _settings(f):
    """/config · /status · /usage (one tabbed panel) and /permissions: Esc only, as every settings panel."""
    lines, foot = f['lines'], f['foot']
    m = _SETTINGS.fullmatch(lines[0])
    if not m or not (foot or (m[1] and _CUT.fullmatch(lines[-1]))) or _live_above(f['above']): return None
    if sum(x.startswith('❯') for x in lines) > 1 or any(x.startswith('>') or _RULE.match(x) for x in lines): return None
    return {'kind': 'panel', 'reset': '', 'keys': [], 'title': m[1] or m[2],
            'lines': [x[:160] for x in lines + ([foot] if foot else [])],
            # the key hint of a cut screen is out of view: one Esc may only leave the search field there too
            **({'back': True} if not foot or re.search(r'go back$', foot, re.I) else {})}


def _rewind(f):
    """/rewind: its list (each prompt with what it changed, the ❯ row, how many more are out of view), the empty list, or
    the step after a choice. The rows are the owner's own words, so they are read by position, never by what they say."""
    lines, foot = f['lines'], f['foot']
    if not foot or lines[0] != 'Rewind' or _live_above(f['above']): return None
    base = {'kind': 'rewind', 'reset': '', 'keys': []}
    if re.fullmatch(r'Nothing to rewind to(?: yet)?\.', ' '.join(lines[1:])):
        return dict(base, rows=[], up=0, down=0)
    if ' '.join(lines[1:5]).startswith(_REWIND_ASK): return _rewind_step(lines, foot)
    blocks = [[]]
    for x in f['body']:
        if x.strip(): blocks[-1].append(x)
        elif blocks[-1]: blocks.append([])
    blocks = [b for b in blocks if b]
    if len(blocks) < 3 or len(blocks[0]) != 1 or ' '.join(x.strip() for x in blocks[1]) != _REWIND_SUB: return None
    more = {'↑': 0, '↓': 0}
    for arrow, b, i in (('↑', 2, 0), ('↓', -1, -1)):
        m = _MORE.fullmatch(blocks[b][i].strip()) if blocks[b] else None
        if m and m[1] == arrow: more[arrow] = int(m[2]); blocks[b].pop(i)
    col = len(blocks[0][0]) - len(blocks[0][0].lstrip())
    rows = []
    for b in filter(None, blocks[2:]):
        if any(x[:col].strip() or x[col:col + 2] not in ('❯ ' if k == 0 else '  ', '  ') or not x[col + 2:].strip()
               for k, x in enumerate(b)): return None
        rows.append({'l': b[0][col + 2:].strip(), 'd': ' '.join(x.strip() for x in b[1:]), 'cur': b[0][col:col + 2] == '❯ '})
    if sum(r['cur'] for r in rows) != 1 or any(not r['d'] for r in rows[:-1]): return None
    if (rows[-1]['d'] or rows[-1]['l'] != '(current)') and not more['↓']: return None
    info = dict(base, rows=rows, up=more['↑'], down=more['↓'])
    at = next(i for i, r in enumerate(rows) if r['cur'])
    lo = max(0, min(at - REWIND_ROWS // 2, len(rows) - REWIND_ROWS))
    shown = range(lo, min(len(rows), lo + REWIND_ROWS))
    info['keys'] = [('pick', i) for i in shown]
    if lo or info['up']: info['keys'].append(('scroll', -(at - lo + min(lo + info['up'], len(shown)))))
    left = len(rows) - 1 - shown[-1] + info['down']
    if left: info['keys'].append(('scroll', shown[-1] - at + min(left, len(shown))))
    return info


def _rewind_step(lines, foot):
    """The numbered step after a choice ("Restore conversation" … "Never mind"), with the message and the warning it shows."""
    lines = [re.sub(r'^[↑↓] (?=\d{1,2}\. )', '', x) for x in lines]        # a short terminal marks its edge rows
    info = parse_menu(lines + [foot], foot=12)
    if not info or any(r['l'] not in _REWIND_ZH or r['d'] for r in info['rows']): return None
    at = [i for i, x in enumerate(lines) if _MROW.match(x)]
    text = [x.lstrip('│ ') for x in lines[1:at[0]] + lines[at[-1] + 1:]]
    return dict(info, title='Rewind', sub=' '.join(text), rewind=True)


def _list(f):
    """A dialog whose rows carry no numbers (/resume, /memory, /hooks, /tasks …): its whole text with the ↑ ↓ Enter Esc keypad.
    Permission, paid and yes/no dialogs, and anything with a text field, stay where they were."""
    lines, foot = f['lines'], f['foot']
    if not foot or f['boxed'] or _live_above(f['above']): return None
    text = '\n'.join(lines)
    if _PERMISSION.search(text) or _PAID.search(text) or any(x.strip(_BOX) == 'Session paused' for x in lines): return None
    if any(_MROW.match(x) or x.startswith('>') or _RULE.match(x) for x in lines): return None
    if lines[0] != 'Resume session' and any(_ANSWER.match(x.lstrip('❯ ')) for x in lines if x.startswith('❯')): return None
    if any(re.fullmatch(_ANSWER.pattern + r'(?:[,.].*)?', x.lstrip('❯ '), re.I) for x in lines): return None
    return screen_card(lines + [foot])


_TOGGLE_HINT = re.compile(r'(?:↑/↓ to navigate · )?←/→ to change · Enter to continue · Esc to cancel', re.I)
_VALUE = re.compile(r'(\S.*?)\s{2,}(\S.*)')
TOGGLE_ROWS = 12


def _toggles(text):
    """R-0107: a Claude Code step of value rows and an action row (`/auto-mode-setup` "Also scan your other repos  false"
    · "Continue"), hint `←/→ to change · Enter to continue · Esc to cancel` as the last line. Rows = the lines indented
    as the ❯ row's text, around it (blank lines between allowed); the lines above them under the ▔/─ top border are the
    title. The generic reader took the ❯ row for an input prompt and cut it off the card. Fail closed on the whole
    screen as `_panel`; any other shape stays the four-key keypad."""
    raw = [x.rstrip() for x in text.splitlines()]
    lines = [x.strip() for x in raw if x.strip()]
    if not lines or not _TOGGLE_HINT.fullmatch(lines[-1]): return None
    whole = '\n'.join(lines)
    if _PERMISSION.search(whole) or _PAID.search(whole) or _ESC.search('\n'.join(lines[:-1])): return None
    if any(x.strip(_BOX) == 'Session paused' for x in lines): return None
    if any(_ANSWER.match(m[3]) for m in map(_MROW.match, lines) if m): return None
    if any(_ANSWER.match(x.lstrip('❯ ')) for x in lines if x.startswith('❯')): return None
    end = max(i for i, x in enumerate(raw) if x.strip())
    top = max((i for i in range(end) if _PANEL_TOP.fullmatch(raw[i].strip())), default=-1)
    region = raw[top + 1:end]
    if top < 0 or not 3 <= sum(bool(x.strip()) for x in region) <= PANEL_ROWS: return None
    cur = [i for i, x in enumerate(region) if x.lstrip().startswith('❯')]
    if len(cur) != 1 or not region[cur[0]].lstrip().startswith('❯ '): return None
    c = cur[0]
    col = len(region[c]) - len(region[c].lstrip()) + 2
    row = lambda x: x.strip() and len(x) - len(x.lstrip()) == col
    lo = hi = c
    for i in range(c - 1, -1, -1):
        if row(region[i]): lo = i
        elif region[i].strip(): break
    for i in range(c + 1, len(region)):
        if row(region[i]): hi = i
        elif region[i].strip(): return None             # nothing but the rows between the ❯ and the key hint
    head = [x.strip() for x in region[:lo] if x.strip()]
    rows = []
    for i in range(lo, hi + 1):
        s = region[i].strip()
        if not s: continue
        s = s[1:].strip() if i == c else s
        if _MROW.match(s) or _RULE.match(s) or _ANSWER.match(s): return None
        m = _VALUE.fullmatch(s)
        rows.append({'l': _clip(m[1] if m else s, 80), 'v': _clip(m[2], 40) if m else None, 'cur': i == c})
    if not head or not 2 <= len(rows) <= TOGGLE_ROWS: return None
    if all(r['v'] is None for r in rows) or all(r['v'] is not None for r in rows): return None
    return {'kind': 'toggles', 'reset': '', 'keys': [], 'title': _clip(head[0], 120), 'rows': rows}


_ACTION_ZH = {'continue': '继续', 'done': '完成', 'next': '下一步', 'save': '保存', 'skip': '跳过', 'start': '开始'}


def toggle_keys(info, i):
    """The arrow keys from the ❯ row to row i and the key that acts there (→ on a value row, Enter on an action row)."""
    rows = info.get('rows') or []
    at = next((k for k, r in enumerate(rows) if r['cur']), None)
    if at is None or not isinstance(i, int) or isinstance(i, bool) or not 0 <= i < len(rows): return None
    return (['down'] * (i - at) if i > at else ['up'] * (at - i)), ('right' if rows[i]['v'] is not None else 'enter')


def ident(info):
    """Which menu a card is about (not where its ❯ is or what its values are): the R-0107 stuck count follows it."""
    if not info: return None
    if info['kind'] == 'toggles': return ('toggles', info['title'], tuple(r['l'] for r in info['rows']))
    return (info['kind'], (info.get('lines') or [''])[-1])


def stuck_card(qs, info, lang):
    """R-0107: the card after three operations on one menu brought nothing new on screen."""
    q = dict(qs[0])
    if info['kind'] == 'screen':
        q['q'] = pick(lang, 'Claude Code 停在终端画面，按了 3 次画面没变：可能停在开关行，建议「下移」到 Continue 再按 Enter，或点「退出菜单（Esc）」。',
                      'Claude Code is on a terminal screen; 3 keys changed nothing. It may be stuck on a toggle row: move down to Continue and press Enter, or tap "Exit menu (Esc)".')
    else:
        q['h'] = pick(lang, '按了 3 次画面没变：可能停在开关行，建议点「继续」或「取消」。',
                      '3 taps changed nothing on screen. It may be stuck on a toggle row; tap "Continue" or "Cancel".') + pick(lang, '', ' ') + q['h']
    return [q] + list(qs[1:])


def _paused(lines):
    """P539 (#299): Claude Code's "Session paused" refusal modal (2.1.296 `Yke`): title, body, then exactly the rows
    `1. Switch to <Fallback>` / `2. Edit prompt and retry[ with <Model>]` and the Esc hint. Its usage-credits sibling
    (same title, other rows) is not this."""
    rows = [line.strip(_BOX) for line in lines[-24:]]
    rows = [r for r in rows if r]
    if 'Session paused' not in rows:
        return None
    rows = rows[len(rows) - 1 - rows[::-1].index('Session paused'):]
    cursor, found = None, {}
    for r in rows:
        m = re.fullmatch(r'(❯\s*)?([1-9])\.\s+(.+)', r)
        if not m:
            continue
        n, label = int(m[2]), m[3].strip()
        if m[1]: cursor = n
        if n == 1 and (k := re.fullmatch(r'Switch to (?:the fallback model|(' + _NAME + r'))', label)):
            found[1] = k[1]
        elif n == 2 and (k := re.fullmatch(r'Edit prompt and retry(?: with (' + _NAME + r'))?', label)):
            found[2] = k[1]
        else:
            return None
    if sorted(found) != [1, 2] or cursor not in (1, 2):
        return None
    return {'kind': 'paused', 'reset': '', 'keys': ['1', '2'], 'cursor': cursor,
            'model': found[2] or '', 'fallback': found[1] or ''}


def _clip(text, n):
    text = ' '.join(str(text).split())
    return text if len(text) <= n else text[:n - 1] + '…'


def parse_menu(lines, gap=3, foot=4):
    """Title, rows (label, description, ✔), the ❯ row and the key hint of the modal ending at the last Esc hint; None when
    the rows are not one unbroken numbered list with exactly one ❯."""
    end = max((i for i, line in enumerate(lines) if _ESC.search(line)), default=None)
    if end is None: return None
    first = last = None
    rows = []
    for i in range(end - 1, max(-1, end - 40), -1):
        m = _MROW.match(lines[i])
        if m:
            rows.insert(0, {'n': int(m[2]), 'l': m[3].strip(), 'd': (m[5] or '').strip(), 'on': bool(m[4]), 'cur': bool(m[1])})
            first, last = i, last if last is not None else i
        elif rows and i < first - gap:
            break                                   # more than 3 unnumbered lines: the list is over
        elif not rows and end - i > foot:
            return None                             # the rows must sit right above the key hints
    if not rows or len(rows) > MAX_ROWS or sum(r['cur'] for r in rows) != 1: return None
    if [r['n'] for r in rows] != list(range(rows[0]['n'], rows[0]['n'] + len(rows))): return None
    # Unnumbered lines inside the list continue the row above them (wrapped descriptions).
    i, k = first, 0
    for j in range(first + 1, last + 1):
        if _MROW.match(lines[j]): k += 1
        else: rows[k]['d'] = (rows[k]['d'] + ' ' + lines[j]).strip()
    head = []
    for j in range(first - 1, max(-1, first - 5), -1):
        if _RULE.match(lines[j]) or _PANEL_TOP.fullmatch(lines[j]) or re.match(r'^[❯>](?!\s*\d{1,2}\.)', lines[j]): break
        head.insert(0, lines[j])   # vr-cc2341: the ▔ border (2.1.336+) ends the title too
    hint = ' · '.join(lines[last + 1:end + 1])
    title = head[0] if head else 'Claude Code'
    info = {'kind': 'menu', 'reset': '', 'keys': [], 'title': title, 'sub': ' '.join(head[1:]),
            'rows': rows, 'hint': hint}
    if title == 'Select model':
        from .shared_modelswitch import row_name
        info['model'] = True
        info['names'] = [row_name(r['l'], r['d']) for r in rows]
    return info


def screen_card(lines):
    # Keep the visible modal only, bounded by detect(). Never cut a credential in half.
    return {'kind': 'screen', 'reset': '', 'keys': [], 'lines': lines}


def row_keys(info, n):
    """The arrow keys from the ❯ row to row number n, then the confirming key; None for a row that is not there."""
    rows = info.get('rows') or []
    at = next((i for i, r in enumerate(rows) if r['cur']), None)
    to = next((i for i, r in enumerate(rows) if r['n'] == n), None)
    if at is None or to is None: return None
    return (['down'] * (to - at) if to > at else ['up'] * (at - to)), ('s' if info.get('model') else 'enter')


def _owner(text):
    """Owner-channel redaction, then no control / bidi-format characters (a label must read as it is on screen)."""
    return shared_dialog.clean(text)


def where(lang):
    """0311 (st_wTy7): the computer the owner's Claude window is on, as the owner calls it."""
    import sys
    mac = sys.platform == 'darwin'
    return pick(lang, 'Mac 上' if mac else 'Agent J 主机上', 'your Mac' if mac else 'the Agent J host')


def waiting_line(lang, title=''):
    """「Mac 上的 Claude 窗口在等你选择：<title>」 — the title is screen text (data: clipped, owner-redacted, no control or
    bidi characters — security r1 F2), left out when unknown."""
    title = _clip(_owner(title), 120) if isinstance(title, str) else ''
    head = pick(lang, f'{where(lang)}的 Claude 窗口在等你选择', f'The Claude window on {where(lang)} is waiting for your choice')
    return head + (pick(lang, '：', ': ') + title if title else pick(lang, '。', '.'))


# A phone message waiting behind a card (Desk.wait_clear): what holds it and what lets it through.
_WAIT_TAIL = {'panel': ('点下面卡片上的「取消这个面板（发 Esc）」，这条消息随后自动送进去。',
                        'Tap "Cancel this panel (send Esc)" on the card below; this message then goes in by itself.')}
_WAIT_ANY = ('在下面的卡片上选一项或退出，这条消息随后自动送进去。', 'Choose or exit on the card below; this message then goes in by itself.')


def wait_text(info, lang):
    first = waiting_line(lang, info.get('title', '')) if info['kind'] == 'panel' else questions(info, lang)[0]['q']
    return _owner(first) + '\n' + pick(lang, *_WAIT_TAIL.get('' if info.get('back') else info['kind'], _WAIT_ANY))


def options(info, lang):
    """What each option of the card does, in order: a key name ('esc', '1'…'4', 'up', 'down', 'enter') or ('row', n)."""
    if info['kind'] == 'menu':
        return [('row', r['n']) for r in info['rows']] + ['esc']
    if info['kind'] == 'toggles':
        return [('trow', i) for i in range(len(info['rows']))] + ['esc']
    if info['kind'] == 'screen':
        return ['up', 'down', 'enter', 'esc']
    if info['kind'] == 'panel':
        return ['esc']
    if info['kind'] == 'paused':
        return ['1', 'retry', 'edit', 'new']
    return list(info['keys']) + ['esc']


def actions(info):
    """What each card option does, in order (the card's option n → actions(info)[n-1])."""
    return options(info, None)


def questions(info, lang):
    if info.get('manual'):
        return [dict(q=shared_dialog.clean(info['title']), h=shared_dialog.clean(info['body']), m=False,
                     o=[dict(l=_owner(label), d=detail) for label, detail in info['manual']])]
    if info['kind'] == shared_dialog.KIND:
        return shared_dialog.questions(info)
    if info['kind'] == outside.KIND:
        return outside.questions(info, lang)
    if info['kind'] == 'paused':
        from .refusal_flag import paused_question
        q = paused_question(info, lang)
        q['h'] = info.get('original', q['h'])
        return [q]
    if info['kind'] == 'rewind' and 'rows' in info:
        return _rewind_questions(info, lang)
    if info['kind'] == 'menu':
        model = info.get('model')
        o, seen = [], set()
        for k, r in enumerate(info['rows']):
            label = info['names'][k] if model else r['l']
            if r['on']: label += pick(lang, '（当前）', ' (current)')
            if r['cur']: label = '❯ ' + label
            label = _owner(label)
            while label in seen: label += ' '
            seen.add(label)
            d = r['d']
            if model:      # the description column without the version the label now says
                d = re.sub(r'^(?:Opus|Sonnet|Fable|Haiku)\s+\d+(?:\.\d+)?\s*(?:·\s*)?', '', d)
            if info.get('rewind'): d = pick(lang, _REWIND_ZH[r['l']], '')
            o.append({'l': label, 'd': _owner(d)})
        o.append({'l': pick(lang, '返回（Esc）', 'Back (Esc)') if re.search(r'go back$', info['hint'], re.I) else
                  pick(lang, '退出菜单（Esc）', 'Exit menu (Esc)'), 'd': ''})
        if model:
            q = pick(lang, 'Claude Code 停在选模型菜单（/model）', 'Claude Code is in the model menu (/model)')
            h = pick(lang, '点哪个就把本会话换成哪个（只改本会话，和手机模型标签一样）',
                     'Tap one to switch this session to it (this session only, like the phone’s model label)')
        else:
            q = _owner(pick(lang, 'Claude Code 停在菜单：', 'Claude Code is in a menu: ') + info['title'])
            h = _owner(' · '.join(x for x in (info['sub'], pick(lang, '点哪项就选哪项（终端里的 ↑↓ + Enter）',
                                                                       'Tap a row to choose it (↑↓ + Enter in the terminal)')) if x))
        return [{'q': q, 'h': h, 'm': False, 'o': o}]
    if info['kind'] == 'toggles':
        o, seen = [], set()
        for r in info['rows']:
            k = '→' if r['v'] is not None else 'Enter'
            if r['v'] is not None:      # labels stay one line on the card: the value and the ❯ go first in the description
                label, now = pick(lang, f"切换：{r['l']}", r['l']), pick(lang, f"当前 {r['v']}", f"Now {r['v']}")
            else:
                zh = _ACTION_ZH.get(r['l'].lower())
                label, now = pick(lang, f"{zh}（{r['l']}）" if zh else f"选择：{r['l']}", r['l']), ''
            d = pick(lang, f'光标在这一行，主机直接按 {k}', f'The cursor is here; the host presses {k}') if r['cur'] else \
                pick(lang, f'主机把 ❯ 移到这一行再按 {k}', f'The host moves the ❯ here and presses {k}')
            label = _owner(('❯ ' if r['cur'] else '') + label)
            while label in seen: label += ' '
            seen.add(label)
            o.append({'l': label, 'd': _owner(pick(lang, '；', '. ').join(x for x in (now, d) if x))})
        o.append({'l': pick(lang, '取消（Esc）', 'Cancel (Esc)'), 'd': pick(lang, '什么都不选，关掉这个菜单', 'Chooses nothing and closes this menu')})
        q = _owner(pick(lang, 'Claude Code 停在菜单：', 'Claude Code is in a menu: ') + info['title'])
        h = pick(lang, '点哪项，主机就替你移动光标再按键', 'Tap a row; the host moves the cursor and presses the key')
        return [{'q': q, 'h': h, 'm': False, 'o': o}]
    if info['kind'] == 'screen':
        q = pick(lang, 'Claude Code 停在终端画面，按键操作：', 'Claude Code is on a terminal screen; use the keys:')
        o = [{'l': pick(lang, '↑ 上移', '↑ Up'), 'd': ''}, {'l': pick(lang, '↓ 下移', '↓ Down'), 'd': ''},
             {'l': pick(lang, 'Enter 确认', 'Enter'), 'd': pick(lang, '选中 ❯ 指着的那一项', 'Chooses the ❯ row')},
             {'l': pick(lang, '退出菜单（Esc）', 'Exit menu (Esc)'), 'd': ''}]
        return [{'q': q, 'h': _owner('\n'.join(info['lines'])) + '\n', 'm': False, 'o': o}]
    if info['kind'] == 'panel':
        q = _owner(waiting_line(lang, info['title']))
        if info.get('back'):
            return [{'q': q, 'h': _owner('\n'.join(info['lines'])) + '\n', 'm': False,
                     'o': [{'l': pick(lang, '返回（发 Esc）', 'Back (send Esc)'), 'd': pick(lang, '退一级，不改设置', 'One level up; changes nothing')}]}]
        o = [{'l': pick(lang, '取消这个面板（发 Esc）', 'Cancel this panel (send Esc)'),
              'd': pick(lang, f'什么都不选；关掉后手机消息就能进去。要选里面的项，请到 {where(lang)}操作。',
                        f'Chooses nothing; once it is closed, phone messages get in. To pick something in it, use {where(lang)}.')}]
        return [{'q': q, 'h': _owner('\n'.join(info['lines'])) + '\n', 'm': False, 'o': o}]
    quota = info['kind']=='quota'
    text = pick(lang, 'Claude Code 额度已用完，恢复时间：', 'Claude Code limit reached; resets ') + info['reset'] if quota else pick(lang,'Claude Code 停在回退菜单。','Claude Code is in a menu; you can exit it.').replace('回退菜单', '菜单')
    if info['kind']=='autocompact_offer':
        text = pick(lang, 'Claude Code 停在「建议提早自动压缩」的提示上；退出即保持现有设置。',
                    'Claude Code is showing its "compact earlier" suggestion; exiting keeps your current setting.')
    labels = [pick(lang,'停止并等待恢复','Stop and wait'),pick(lang,'不再继续','Don’t continue'),
              pick(lang,'使用额外用量（可能收费）','Use extra credits (may cost money)'),
              pick(lang,'升级套餐（可能收费）','Upgrade (may cost money)')] if quota else []
    labels.append(pick(lang,'退出菜单（Esc）','Exit menu (Esc)'))
    return [{'q':text,'h':info.get('original', 'Claude Code'),'m':False,'o':[{'l':s,'d':''} for s in labels]}]


def _rewind_questions(info, lang):
    o, seen = [], set()
    for key in info['keys']:
        if key[0] == 'scroll':
            o.append({'l': pick(lang, '↑ 更早的记录', '↑ Earlier') if key[1] < 0 else pick(lang, '↓ 更晚的记录', '↓ Later'), 'd': ''})
            continue
        r = info['rows'][key[1]]
        now = r['l'] == '(current)' and not r['d']
        label = _owner(('❯ ' if r['cur'] else '') + (pick(lang, '（当前，不回退）', '(current, no rewind)') if now else r['l']))
        while label in seen: label += ' '
        seen.add(label)
        o.append({'l': label, 'd': _owner(pick(lang, _REWIND_ZH.get(r['d'], r['d']), r['d']))})
    o.append({'l': pick(lang, '取消（Esc）', 'Cancel (Esc)'), 'd': ''})
    if not info['rows']:
        return [{'q': pick(lang, '还没有可以回退的记录', 'Nothing to rewind to yet'), 'h': 'Claude Code · /rewind', 'm': False, 'o': o}]
    return [{'q': pick(lang, '回退到哪一条之前？', 'Rewind to before which message?'),
             'h': pick(lang, '点一条后还会再问一次，不会马上回退', 'Tap one; you are asked once more before anything changes'), 'm': False, 'o': o}]


def _manual(info, text):
    # Only a complete, non-permission advisory permits navigation. Include the cursor in the signed text.
    lines = [s.strip() for s in text.splitlines() if s.strip()]
    offer = info['kind'] == 'autocompact_offer'
    start = next((i for i in range(len(lines)-1, -1, -1)
                  if lines[i].lstrip('❯ ') == ('We recommend compacting earlier' if offer else 'Rewind')), None)
    if start is None or _PERMISSION.search(text) or _PAID.search(text):
        return None
    if not offer and any(_ESC.search(s) or _ANSWER.match(s.lstrip('❯ '))
                         or ((m := _MROW.match(s)) and _ANSWER.match(m[3])) for s in lines[:-1]):
        return None
    keys, labels = [], []
    if offer:
        for i, row in enumerate(filter(None, map(_OFFER_ROW.fullmatch, lines[start+1:]))):
            key = 'enter' if row[1] else ('up' if i == 0 else 'down')
            keys.append(key)
            labels.append((row[0].lstrip('❯ '), {'enter':'enter confirm','up':'↑ choose','down':'↓ choose'}[key]))
        keys.extend(('left', 'right'))
        labels.extend([('← change size', ''), ('→ change size', '')])
    elif (re.fullmatch(r'Enter to continue · Esc to (?:cancel|exit)', lines[-1], re.I)
          and sum(s.startswith('❯') for s in lines[start+1:]) == 1):
        keys.extend(('up', 'down', 'enter'))
        labels.extend([('↑', ''), ('↓', ''), ('Enter to continue', '')])
    labels.append((lines[-1].split(' · ')[-1], ''))
    return dict(info, title=lines[start], body='\n'.join(lines[start+1:]), keys=keys, manual=labels)


def prompt_ready(text):
    """The terminal shows its input prompt with text in it (the prompt Claude Code put back), no menu row."""
    if not isinstance(text, str): return False
    for line in [x.strip(_BOX) for x in text.splitlines() if x.strip(_BOX)][-8:]:
        if re.match(r'^[❯>]\s+(?![1-9]\.\s)\S', line): return True
    return False


class Desk:
    def __init__(self, agent):
        self.agent=agent
        self.stopping=False
        self.surface=Screen()
        self.current=None
        self.task=None
        self.gone=None
        self.poll_lock=asyncio.Lock()
        self.last_poll=0
        self.key=None
        self.attempted=False
        self.retry_at=0
        self.closed=asyncio.Event(); self.closed.set()
        self.closed_at=0.0           # 0311: monotonic time a menu we answered left the screen (a swallowed control may be typed again)
        self.keyed=False             # 0311 security N2: our key (the owner's card answer) reached the menu now on screen
        self.trail=None              # R-0107: {id, seen, pressed, stuck} — screens seen on one menu since the owner's first key
        self.sent=[]                 # R-0107: the keys this answer wrote (fixed key names only, for host.log)

    def blocked(self):
        stopped=getattr(self.agent.host,"stopped",None)
        return self.stopping or not callable(stopped) or bool(stopped())

    def _native(self):
        a=self.agent
        return bool(a.session and a.native and a.native.pid==a.session.get('pid') and a.native.returncode is None and a.master is not None)

    async def screen_text(self):
        """(visible text | None when unreadable, route) — local only, never logged or sent."""
        a=self.agent
        if not a.session: return None,None
        if self._native():
            return (self.surface.text() if self.surface.valid and not self.surface.pending else None),None
        from .shared_interrupt import herdr_bin,_agents
        from .shared_modelswitch import screen
        def read():
            binary=herdr_bin()
            sid=a.session.get('sessionId')
            pane=next((x.get('pane_id') for x in _agents(binary) if sid and (x.get('agent_session') or {}).get('value')==sid),None) if binary else None
            if not pane: return None,None
            return screen(binary,pane),(binary,pane)
        return await asyncio.to_thread(read)

    async def _switch_preview(self, text, route):
        """Text only when the switch warning has no verified registry episode."""
        if not shared_dialog.switch_lines(text):
            return None
        if route:
            pane = await asyncio.to_thread(outside._pane, route[0], self.agent.session)
            if not pane or pane[2] != route[1]:
                return None
        return dict(kind='switch_notice', body=shared_dialog.fallback(text))

    async def snapshot(self):
        a=self.agent
        if not a.session: return None,None
        text,route=await self.screen_text()
        info = detect(text) if text is not None else False
        if info is None:
            info = await self._switch_preview(text, route)
        if info and info['kind'] in ('autocompact_offer', 'rewind') and 'rows' not in info:
            info = _manual(info, text)
        if info and info['kind'] in ('quota', 'paused'):
            lines = [s.strip(_BOX) for s in text.splitlines() if s.strip(_BOX)]
            start = max((i for i, line in enumerate(lines)
                         if line == 'Session paused' or re.match(r"You[’']ve hit your .*limit", line, re.I)), default=None)
            if start is not None:
                info['original'] = _owner('\n'.join(lines[start:]))
        return info,route

    async def send(self, route, key, want=None):
        """want: 'screen' = Enter only on the P538 keypad screen; 'prompt' = Enter only on the prompt a P539 "Session
        paused" retry put back (no modal on screen); None = either."""
        a=self.agent
        if self.blocked() or a.state.status=='waiting': return False
        commands=['esc']
        if isinstance(key, tuple) and len(key)==2 and key[0]=='row' and isinstance(key[1], int):
            return await self._row(route, key[1])
        if isinstance(key, tuple) and len(key)==2 and key[0]=='trow':
            return await self._trow(route, key[1])
        if key in ('up','down','enter'):
            info,fresh_route=await self.snapshot()
            if fresh_route!=route: return False
            if info and info['kind']=='screen' and want in (None,'screen'): commands=[key]
            elif key=='enter' and info is None and want in (None,'prompt'):
                text,fresh_route=await self.screen_text()
                if text is None or fresh_route!=route or detect(text) is not None or not prompt_ready(text): return False
                commands=['enter']
            else: return False
        elif key != 'esc':
            if key not in ('1','2','3','4'): return False
            info,fresh_route=await self.snapshot()
            if not info or info['kind'] not in ('quota','paused') or fresh_route!=route: return False
            n=len(info['keys'])
            if info.get('cursor') not in range(1,n+1) or not 1<=int(key)<=n: return False
            commands=['down'] * ((int(key)-info['cursor']) % n) + ['enter']
        return await self._press(route, commands)

    async def _press(self, route, commands):
        ok=await self._keys(route, commands)
        if ok: self.sent+=commands
        return ok

    async def _row(self, route, n):
        """P538: reach row n from the ❯ row, see the ❯ on it, then confirm (Enter; `s` in the model picker)."""
        info,fresh_route=await self.snapshot()
        if not info or info['kind']!='menu' or fresh_route!=route: return False
        plan=row_keys(info,n)
        if plan is None: return False
        moves,confirm=plan
        if moves:
            if not await self._press(route, moves): return False
            for _ in range(8):
                await asyncio.sleep(.25)
                now,now_route=await self.snapshot()
                if now and now['kind']=='menu' and now_route==route and now['title']==info['title'] \
                        and [r['n'] for r in now['rows'] if r['cur']]==[n]:
                    break
            else:
                return False                            # the ❯ did not land where we aimed: no Enter
        if self.blocked() or self.agent.state.status=='waiting': return False
        # A new model/effort warning is a separate question, never part of this picker answer.
        return await self._press(route, [confirm])

    async def _rewind_go(self, route, info, key, still):
        """A signed tap on the /rewind list just re-read. ('scroll', n) only moves the ❯; ('pick', i) moves it to row i, sees
        that same row under it (the list scrolls: its place is counted from the first record), then Enter."""
        rows=info['rows']
        at=next(i for i,r in enumerate(rows) if r['cur'])
        to=at+key[1] if key[0]=='scroll' else key[1]
        moves=['down']*(to-at) if to>at else ['up']*(at-to)
        if moves and not await self._press(route, moves): return False
        if key[0]=='scroll': return True
        for _ in range(8 if moves else 0):
            await asyncio.sleep(.25)
            now,now_route=await self.snapshot()
            if not now or now['kind']!='rewind' or not now.get('rows') or now_route!=route: continue
            cur=next(i for i,r in enumerate(now['rows']) if r['cur'])
            if (now['up']+cur==info['up']+to and [now['rows'][cur][k] for k in 'ld']==[rows[to][k] for k in 'ld']
                    and now['up']+len(now['rows'])+now['down']==info['up']+len(rows)+info['down']):
                break
        else:
            if moves: return False                      # the ❯ did not land where we aimed: no Enter
        if not await still() or self.agent.state.status=='waiting': return False
        return await self._press(route, ['enter'])

    async def _trow(self, route, i):
        """R-0107: row i of a value-row menu — from the menu just re-read: move the ❯ there, see it there, then → (value
        row) or Enter (action row). The keys come only from the host's own reading; the phone sent only the option."""
        info,fresh_route=await self.snapshot()
        if not info or info['kind']!='toggles' or fresh_route!=route: return False
        plan=toggle_keys(info,i)
        if plan is None: return False
        moves,act=plan
        if moves:
            if not await self._press(route, moves): return False
            for _ in range(8):
                await asyncio.sleep(.25)
                now,now_route=await self.snapshot()
                if now and now['kind']=='toggles' and now_route==route and ident(now)==ident(info) and now['rows'][i]['cur']:
                    break
            else:
                return False                            # the ❯ did not land where we aimed: no → / Enter
        if self.blocked() or self.agent.state.status=='waiting': return False
        return await self._press(route, [act])

    def _seen(self, info):
        """R-0107: True when three operations on this menu in a row brought no screen it had not shown before."""
        import json
        state=json.dumps(info,sort_keys=True,ensure_ascii=False,default=str)
        t=self.trail
        if not t or t['id']!=ident(info):
            self.trail={'id':ident(info),'seen':{state},'pressed':False,'stuck':0}
            return False
        if t['pressed']:
            t['pressed']=False
            if state in t['seen']: t['stuck']+=1
            else: t['stuck']=0;t['seen'].add(state)
        return t['stuck']>=3

    async def _keys(self, route, commands):
        a=self.agent
        if self._native():
            try: os.write(a.master,b''.join({'esc':b'\x1b','up':b'\x1b[A','down':b'\x1b[B','right':b'\x1b[C','left':b'\x1b[D','enter':b'\r','s':b's'}[k] for k in commands))
            except OSError: return False
            return True
        if not route: return False
        from .shared_interrupt import _run
        binary,pane=route
        # The pane may have been reused since the snapshot; require the session-id match too.
        from .shared_interrupt import _agents
        def write():
            if self.blocked() or a.state.status=='waiting': return False
            if not any(x.get('pane_id')==pane and (x.get('agent_session') or {}).get('value')==a.session.get('sessionId') for x in _agents(binary)):
                return False
            return _run(binary,'agent','send-keys',pane,*commands) is not None
        return await asyncio.to_thread(write)

    def withdraw(self):
        if self.gone and not self.gone.done(): self.gone.set_result(None)

    async def poll(self, force=True):
        async with self.poll_lock:
            now=time.monotonic()
            if not force and now-self.last_poll<2: return
            self.last_poll=now
            await self._poll()

    async def _poll(self):
        a=self.agent
        if self.stopping or not a.session or not isinstance(a.session.get("pid"), int):
            self.withdraw();self.current=None;self.key=None;self.closed.set()
            return
        if a.native_lock.locked() and self.current and self.current['kind'] in (outside.KIND, shared_dialog.KIND):
            return  # choose holds the lock during its final read; do not withdraw its own answer
        # The delayed Notification/permission_prompt marks waiting even when no PermissionRequest hook ran.
        missed = (a.state.status == 'waiting' and getattr(a, '_reg_status', None) == 'waiting'
                  and not a.state.card and not a.open_cards and not a._asks_open())
        if a.native_lock.locked() or (a.state.status=='waiting' and not missed) or self.blocked():
            self.withdraw()
            self.current=None;self.key=None;self.closed.set()
            return
        read = await outside.capture(self) if getattr(a, '_reg_status', None) == 'waiting' else None
        if read:
            info, route = read[:2]
            if info and info['kind'] == shared_dialog.KIND and not shared_dialog.hookless(a, info) and (
                    (not shared_dialog.subject(info) and not shared_dialog.model_warning(info))
                    or (info['identity'], info['stamp']) == getattr(self, 'mismatched_dialog', None)):
                # No hook with concrete arguments. Send the visible question, never infer a UV decision.
                self.read_hint = (info['identity'], info['stamp'], time.monotonic(), shared_dialog.fallback(read[2]))
                info = None
            if info is None:
                from . import native_advisory
                row = await asyncio.to_thread(native_advisory.registry, a)
                if (row and row.get('status') == 'waiting' and row.get('waitingFor') == 'dialog open'
                        and not outside._episode(row)):
                    info = await self._switch_preview(*await self.screen_text())
                elif row and (body := outside.hint(a, row)):
                    key = (*self.read_hint[:2], body)
                    if key != getattr(self, 'last_hint', None) and not self.blocked() and not a.open_cards:
                        self.last_hint = key
                        a.local_only(body)
        elif missed or (self.current and self.current['kind'] in (outside.KIND, shared_dialog.KIND)):
            info, route = None, None  # loss of corroboration withdraws a permission card
        else:
            info, route = await self.snapshot()
        identity=tuple(a.session.get(k) for k in ('sessionId','pid','startedAt')) if a.session else None
        if info and info['kind'] == 'switch_notice':
            key = (identity, info['body'])
            if key != getattr(self, 'last_hint', None) and not self.blocked() and not a.open_cards:
                self.last_hint = key
                a.local_only(info['body'])
            info = None
        if info is False:
            if self.key and self.key[0]!=identity:
                self.withdraw();self.current=None;self.key=None;self.closed.set()
            return  # unreadable is not proof that a previously seen menu closed
        key=(identity,info)
        if key != self.key:
            self.withdraw()
            was=self.current
            if was and not info and self.keyed: self.closed_at=time.monotonic()
            if not info: self.trail=None
            self.keyed=False
            self.key=key;self.current=info;self.attempted=False;self.retry_at=0
            if info:
                self.closed.clear()
                if not was:
                    # 0311: which kind of native menu stopped the session — kind + an 8-hex title digest, never its text
                    import hashlib
                    a.host.st.log('shared_menu_seen',kind=info.get('kind'),
                                  **({'sha':hashlib.sha256(str(info.get('title','')).encode()).hexdigest()[:8]} if info.get('kind') in ('menu','toggles') else {}))
            else: self.closed.set()
        if self.task and self.task.done() and not self.task.cancelled():
            error=self.task.exception()
            if error:
                a.host.st.log('shared_menu_error',error=type(error).__name__)
                self.retry_at=time.monotonic()+30;self.attempted=False
            self.task=None
        if not info or (self.task and not self.task.done()) or self.attempted or time.monotonic()<self.retry_at: return
        self.attempted=True
        self.gone=asyncio.get_running_loop().create_future()
        from . import bg
        self.task=bg.spawn(self._act(info,route,identity,self.gone), "shared_menu", bg.host_log(a.host))

    async def _act(self, info, route, identity, gone):
        a=self.agent;lang=getattr(a.host,'lang','zh')
        if info['kind'] == shared_dialog.KIND:
            if shared_dialog.hookless(a, info):
                if not await shared_dialog.self_answer(self, info, route, gone) and self.gone is gone:
                    self.attempted = False
                    self.retry_at = time.monotonic() + 10
                return
            await shared_dialog.choose(self, info, route, gone)
            return
        if info['kind'] == outside.KIND:
            result = await outside.choose(self, info, route, gone)
            if self.gone is gone:
                self.attempted = False
                self.retry_at = time.monotonic() + (2 if result in ('key', 'stale') else 30)
                if result == 'protected':
                    a.local_only(pick(lang, '这次读取需要额外验证，请在 Agent J 主机上处理。',
                                     'This read needs verification. Review it on your computer.'))
            return
        a.host.turn_queued_note(False)
        if a.phone_turn:
            a.host.agent_notice(questions(info,lang)[0]['q'])
            a.phone_reply_seen=True
            a.done.set()  # End waiting for this blocked turn; no fake Stop or delivery receipt.
        if info['kind']=='menu' and info.get('model'):
            learn=getattr(a,'learn_picker_rows',None)
            if callable(learn): learn(info['names'])
        if info['kind']=='paused':
            from .refusal_flag import phone_draft
            self.draft=phone_draft(a,a.host)      # the flagged turn's own words, taken before anything moves on
        manual = info['kind'] in ('rewind', 'autocompact_offer')
        if manual:
            from . import native_advisory
            session, pty = a.session, native_advisory.pty_identity(a)
            stamp = await asyncio.to_thread(outside._stamp, a) if info.get('manual') or 'rows' in info else None
            pane = await asyncio.to_thread(outside._pane, route[0], session) if stamp and route else None
        meta={} if info['kind']=='panel' or manual else None
        qs=questions(info,lang)
        if info['kind'] in ('screen','toggles') and self._seen(info): qs=stuck_card(qs,info,lang)
        answer=await (a.host.question(qs,gone=gone,meta=meta,keep=True,native_menu=True) if meta is not None
                      else a.host.question(qs,gone=gone,native_menu=True))
        if not isinstance(answer, tuple) or len(answer) != 2: return
        decision,picks=answer
        if manual:
            device = meta.get('device')
            signer = device and a.host.st.sign_key(device)
            if not signer or not stamp or stamp[0] != 'dialog open':
                self.attempted=False;self.retry_at=time.monotonic()+2
            if not signer and decision in ('answer', 'cancel'):
                return
        acts=options(info,lang)
        if decision=='answer' and picks and len(picks)==1 and isinstance(picks[0],list) and len(picks[0])==1:
            n=picks[0][0]
            if not isinstance(n,int) or not 1<=n<=len(acts): return
            key=acts[n-1]
        elif decision=='cancel': key='esc'
        else:
            if self.gone is gone:
                self.retry_at=time.monotonic()+(2 if decision=='answer' else 30);self.attempted=False
                if decision=='answer':
                    a.host.agent_notice(pick(lang,'请点菜单按钮；自填文字不会送到终端，请重新选择。','Choose a menu button; text replies do not control the terminal.'))
            return
        if gone.done() or self.blocked() or a.state.status=='waiting': return
        async with a.native_lock:
            fresh,fresh_route=await self.snapshot()
            now=tuple(a.session.get(k) for k in ('sessionId','pid','startedAt')) if a.session else None
            if gone.done() or self.blocked() or a.state.status=='waiting' or now != identity or fresh != info or fresh_route != route:
                if self.gone is gone:
                    self.attempted=False;self.retry_at=time.monotonic()+2
                return
            then=None
            if info['kind']=='paused':
                then={'1':'switch','retry':'retry','edit':'edit','new':'new','esc':'edit'}[key]
                key={'retry':'2','edit':'esc','new':'esc'}.get(key,key)
            if info['kind']=='panel':
                await self._panel_esc(info,route,'card',(meta or {}).get('device'))
                return
            self.sent=[]
            if manual:
                async def still():
                    return not (not stamp or stamp[0] != 'dialog open' or session is not a.session
                                or await native_advisory.advisory(a, info) != 'card'
                                or (route and (not pane or pane[2] != route[1]
                                               or await asyncio.to_thread(outside._pane, route[0], session) != pane))
                                or native_advisory.pty_identity(a) != pty or a.open_cards or a.host.agent is not a
                                or self.blocked() or a.host.st.sign_key(device) != signer or outside._stamp(a) != stamp)
                # `gone` counts only before the first key: a poll that meets our own native_lock withdraws the answered card
                if not await still() or gone.done() or await self.snapshot() != (info, route):
                    return
                sent = await (self._press(route, [key]) if isinstance(key, str) else self._rewind_go(route, info, key, still))
            else:
                sent = await self.send(route,key,want='screen' if info['kind']=='screen' else None)
            if sent:
                self.keyed=True
                if self.trail and self.trail['id']==ident(info): self.trail['pressed']=True
                a.host.st.log('shared_menu_key',kind=info['kind'],key=key if isinstance(key,str) else 'row',
                              **({} if isinstance(key,str) else {'row':key[1]}),keys=','.join(self.sent))
                if key=='esc': a._stop_esc_at=time.monotonic()
                if then:
                    self.attempted=False;self.retry_at=time.monotonic()+2
                    await self._after_paused(then,info,route,identity)
                if manual or info['kind'] in ('menu','screen','panel','toggles'):
                    self.attempted=False;self.retry_at=time.monotonic()+2   # an unchanged screen is offered again
            elif self.gone is gone:
                self.attempted=False;self.retry_at=time.monotonic()+30
                a.host.agent_notice(pick(lang,'菜单操作未确认，请重试；仍无响应可在紧急修复中重启 Agent。','Menu action unconfirmed. Retry, or use Emergency repair to restart the Agent.'))

    async def _panel_esc(self, info, route, via, device):
        """0311 (st_wTy7): the one key a panel card (or 一键修复, `via`) sends — a fixed Esc on the panel just re-read
        under native_lock — then the screen re-read until the panel is gone. One host.log and one controls.log line (ids
        and the outcome only, never screen text), written even when the re-read raises (security r1 F5).
        → "closed" · "back" (one level up: `esc to go back`) · "still_open" · "not_sent"""
        a=self.agent;lang=getattr(a.host,'lang','zh')
        sent,result=False,'error'
        try:
            sent=await self.send(route,'esc')
            result='not_sent' if not sent else await self._stepped_back(route,info) if info.get('back') else \
                'closed' if await self._gone_from_screen(route,3.0) is not None else 'still_open'
        finally:
            a.host.st.log('shared_menu_key',kind='panel',keys='esc',via=via,result=result)
            if getattr(a.host.st,'controls_path',None) is not None:
                from . import controls
                controls.log(a.host.st,action='shared_panel_esc',device=device,result=result,extra={'via':via})
        if sent: a._stop_esc_at=time.monotonic()
        if result=='closed':
            self.current=None;self.key=None;self.closed.set()
        else:
            self.attempted=False;self.retry_at=time.monotonic()+2   # still there: the card is offered again
            if via=='card' and result!='back':
                a.host.agent_notice(pick(lang,f'面板没有关掉。请再点一次「取消这个面板（发 Esc）」，或到 {where(lang)}按 Esc。',
                                         f'The panel did not close. Tap "Cancel this panel (send Esc)" again, or press Esc on {where(lang)}.'))
        return result

    async def _stepped_back(self, route, info):
        """What one Esc did to a panel that said `esc to go back` (/config: the first one only leaves its search field)."""
        for _ in range(12):
            await asyncio.sleep(.25)
            if self.blocked(): break
            now,fresh_route=await self.snapshot()
            if now is not False and fresh_route==route and now!=info: return 'back' if now else 'closed'
        return 'still_open'

    async def _gone_from_screen(self, route, seconds=6.0):
        """Wait (bounded) until the screen is readable and shows no native modal; the fresh text, else None."""
        end=time.monotonic()+seconds
        while time.monotonic()<end:
            await asyncio.sleep(.25)
            if self.blocked(): return None
            text,fresh_route=await self.screen_text()
            if text is not None and fresh_route==route and detect(text) is None: return text
        return None

    async def _after_paused(self, then, info, route, identity):
        """P539 (#299): what follows the key on the "Session paused" modal, then one notice saying what was done."""
        a=self.agent;lang=getattr(a.host,'lang','zh')
        from . import refusal_flag as rf
        if then=='retry':
            # Claude Code puts the prompt back in its input box; submit it only once the modal is gone and it is there
            ok=False
            text=await self._gone_from_screen(route)
            for _ in range(8):
                if text is not None and prompt_ready(text) and await self.send(route,'enter',want='prompt'):
                    ok=True;break
                await asyncio.sleep(.25)
                text,fresh_route=await self.screen_text()
                if fresh_route!=route: break
            now=tuple(a.session.get(k) for k in ('sessionId','pid','startedAt')) if a.session else None
            if ok and now==identity:
                a.host.st.log('shared_menu_key',kind='paused',key='enter')
                a.host.agent_notice(rf.paused_done('retry',info,lang))
            else:
                a.host.agent_notice(pick(lang,'已选「原话重试」，但没能确认原话重新发出去了：在手机上把原话再发一次就行；仍无响应可在紧急修复中重启 Agent。',
                                         'Chose "retry as is", but could not confirm it was sent again: send your words once more from the phone; if nothing answers, use Emergency repair to restart the Agent.'))
            return
        if then=='edit':
            device,text=getattr(self,'draft',(None,''))
            n=rf.draft_restore(a.host,device,text)
            a.host.agent_notice(rf.paused_done('edit',info,lang,rf.restore_note(lang,bool(text) and n>0)))
            return
        if then=='new':
            await self._gone_from_screen(route,3.0)
            self.current=None;self.key=None;self.closed.set()
            a.host.agent_notice(rf.paused_done('new',info,lang))
            from .agent import Cmd
            a.submit(Cmd('clear','','Agent J',None))
            return
        a.host.agent_notice(rf.paused_done('switch',info,lang))

    async def wait_clear(self):
        await self.poll()
        note=getattr(self.agent.host,'turn_wait_note',None)
        shown=None
        try:
            while self.current:
                if self.agent.halting or self.blocked(): return False
                if callable(note) and self.current is not shown:
                    shown=self.current;note(wait_text(shown,getattr(self.agent.host,'lang','zh')))
                await asyncio.sleep(.25)
                await self.poll(force=False)
            return True
        finally:
            if shown is not None and callable(note): note(None)

    async def stop(self):
        self.stopping=True
        self.withdraw()
        if self.task and not self.task.done():
            # Let Host.question broadcast question_done before cancelling the old actor.
            try: await asyncio.wait_for(asyncio.shield(self.task), 2)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                self.task.cancel()
                try: await self.task
                except asyncio.CancelledError: pass
        self.current=None;self.closed.set()
