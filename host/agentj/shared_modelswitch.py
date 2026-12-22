"""Shared Claude model/effort: read native picker rows, verify cursor, press session-only `s`.

Two ways to the terminal, one sequence: `Own` = the terminal Agent J opened itself (its own screen and PTY, no Herdr needed);
`Herdr` = the owner's terminal in Herdr. A session in neither has no way in: `apply` says which (no_herdr / no_pane).

A known model the picker does not list (5.6 before Claude Code 2.1.354, 5.5 from there on) is typed as `/model <full id>`;
Claude Code saves that as the owner's default, so DefaultGuard puts the default back. Nothing else types a model id or
writes settings. Refuse busy/blocked panes, permission dialogs and nonempty drafts.
A second warning belongs to its own signed choice on the menu desk. Success requires the session status-line receipt (shared.py).
"""
from __future__ import annotations
import json
import re
import sys
import time
from pathlib import Path

from . import shared_controls
from .owner_tool import run
from .shared_interrupt import herdr_bin, locate, no_herdr, no_pane, _run, _QUIET, _BLOCKED

LEGACY = ("Opus (1M context)", "Sonnet", "Fable", "Opus", "Haiku")
FAMILIES = ("opus", "sonnet", "fable", "haiku")
ID_RE = re.compile(r"^[a-z0-9][a-z0-9.-]{0,63}$")


def slug(label):
    return re.sub(r"[^a-z0-9.]+", "-", str(label).lower()).strip("-")


EFFORTS = ("low", "medium", "high", "xhigh", "max")
RING = ("low", "medium", "high", "xhigh", "max", "ultracode")   # the picker's ←/→ order; it wrapped once, 2.1.337 and later stop at the ends

SENT, BUSY, BLOCKED, NO_PANE, UNAVAILABLE, FAILED = "sent", "busy", "blocked", "no_pane", "unavailable", "failed"
GONE = "gone"                # the terminal went away in the middle (Herdr quit, the session's process ended)
STEP_S = 0.35
OPEN_TRIES = 20
SETTLE_TRIES = 20
LAND_TRIES = 8               # looks for one key's effect
TYPED_WAIT_S = 30.0          # a typed `/model <full id>`: until Claude Code says so / saves it, however slow the computer is

# Why no terminal can take the switch, and what to do about it — one sentence for the owner, never "unsupported".
_KEEP = ("你的默认模型不会变。", "Your default model stays as it was. ")
WHY = {
    "no_herdr": ("没切成：Agent J 主机上没装 Herdr，手机按不到你自己终端窗口里的键；请到那个窗口输入 /model 切换。想以后在手机上切，就运行 "
                 "`curl -fsSL https://herdr.dev/install.sh | sh` 装好 Herdr，在里面用 `claude --continue` 接着这段对话。",
                 "Not switched: Herdr is not installed on the Agent J host, so the phone cannot press keys in your own terminal window. Type "
                 "/model in that window; to switch from the phone later, run `curl -fsSL https://herdr.dev/install.sh | sh` and continue this "
                 "conversation inside Herdr with `claude --continue`."),
    "no_pane": ("没切成：Herdr 已经装了，但这段对话不是开在 Herdr 里的，手机按不到它的键；请到它的窗口输入 /model 切换，或退出那个窗口，到 Herdr 里运行 "
                "`claude --continue` 接着这段对话再切。",
                "Not switched: Herdr is installed, but this conversation is not open inside it, so the phone cannot press keys there. Type "
                "/model in its own window, or exit that window, run `claude --continue` inside Herdr and switch again."),
    "herdr_gone": ("没切成：切到一半，Herdr 里的这个窗口断开了。" + _KEEP[0] + "在 Herdr 里重新打开这段对话，再切一次。",
                   "Not switched: its Herdr window went away in the middle. " + _KEEP[1] + "Reopen the conversation in Herdr and switch again."),
    "own_gone": ("没切成：切到一半，这段对话的终端断开了。" + _KEEP[0] + "等它重新接上，再切一次。",
                 "Not switched: this conversation's terminal went away in the middle. " + _KEEP[1] + "Switch again once it is back."),
    "detached": ("没切成：Agent J 暂时接不上这段对话的终端；请到 设置 → 紧急修复 →「重启 Agent」，对话会接着原来的，然后再切一次。",
                 "Not switched: Agent J cannot reach this conversation's terminal right now. Use Settings → Emergency repair → Restart Agent "
                 "(the conversation continues), then switch again."),
    "no_session": ("没切成：主会话现在没连上；先发一条消息让它接上，再切一次。",
                "Not switched: the main session is not connected. Send a message to bring it back, then switch again."),
    "no_reading": ("没切成：还读不到现在用的是哪个模型，没法只改思考强度；请先选一个模型，再改强度。",
                   "Not switched: the current model is not known yet, so the effort cannot be changed on its own. Choose a model first."),
}
# Herdr is there but cannot be used, and why (vr-mac-herdr-lookup-1222): the same sentences as for /clear and /compact.
WHY.update({w: tuple(shared_controls.failed(lang, "model", w) for lang in ("zh", "en"))
            for w in shared_controls.ROUTELESS if w not in ("no_herdr", "no_exact_pane", "claude_too_old")})


def session_config(session):
    """The CLAUDE_CONFIG_DIR (or HOME/.claude) this session's own process runs with; None = unknown. Its registry row was then
    found in serve's own directory, which is what serve's own settings file belongs to."""
    import os
    from . import claude_live
    from .shared import _same_process
    env = claude_live.process_env((session or {}).get("pid"))
    if not env or not _same_process(session):
        return None
    d = env.get("CLAUDE_CONFIG_DIR") or (os.path.join(env["HOME"], ".claude") if env.get("HOME") else None)
    return os.path.join(session.get("cwd") or "/", d) if d else None


def why_text(lang, why):
    return WHY[why][1 if lang == "en" else 0]


_ROW = re.compile(r"^\s*(❯)?\s*(\d+)\.\s+(\S.*?)(?:\s+✔)?(?:\s{2,}(\S.*?))?\s*$")
_EFFORT = re.compile(r"\b(Low|Medium|High|xHigh|Max|Ultracode) effort\b")
_DIALOG = re.compile(r"Do you want|\(y/n\)|Allow once|Don.t allow|Yes, and don|❯ *1\.")
_INPUT = re.compile(r"^\s*❯(?:[ \xa0](.*))?$")          # Claude Code draws a no-break space after ❯


def id_name(mid):
    """The status-line name of a full model id ("claude-opus-5-6" → "Opus 5.6"; `[1m]` → "… (1M context)"), else None. An
    older Claude Code shows a model it does not know by its bare id."""
    from .agent import pretty_model
    full = pretty_model(mid)
    return full[:-len(" (1M)")] + " (1M context)" if full and full.endswith(" (1M)") else full


def full_ids():
    """Our id → the full model id Claude Code takes on every version, in the order they are offered."""
    from .agent import CLAUDE_FULL_IDS
    return {slug(id_name(x)): x for x in CLAUDE_FULL_IDS}


class DefaultGuard:
    """`/model <full id>` also saves the model as the owner's default for new sessions (measured on 2.1.337 and 2.1.354).
    The phone switches this session only: the default is noted before typing and put back once that write shows up. The
    running session keeps the typed model. The note is a file, so a write that comes later (the owner answers "Switch
    model?" first) or after a serve restart is put back too."""
    TTL = 15 * 60            # like a queued switch (MODEL_TTL); a default saved after it is the owner's own choice, never undone

    def __init__(self, st, config=None):
        self.st, self.config = st, config   # config(): the config directory the switched session itself uses, None = serve's own
        self.clear = False   # nothing (left) to put back; False at first: a note may survive from the last serve

    @property
    def path(self):
        return Path(self.st.root) / "claude-model-default.json"

    def _settings(self):
        """The settings file of the session about to be switched; None = its directory is not safe to write to."""
        import os
        from . import claude_live, harness_setup
        own = Path(os.path.realpath(harness_setup.claude_settings()))
        d = self.config() if self.config else None
        if not d:
            return own
        p = Path(os.path.realpath(Path(d) / "settings.json"))
        return p if p == own or claude_live._safe_dir(str(p.parent)) else None

    def hold(self, typed):
        """Note the default. False = the settings cannot be read, so they could not be put back either: do not type."""
        self.restore()
        settings = self._settings()
        if settings is None:
            return False
        try:
            d = json.loads(settings.read_text(encoding="utf-8"))
        except FileNotFoundError:
            d = {}
        except (OSError, ValueError):
            return False
        if not isinstance(d, dict):
            return False
        self.clear = d.get("model") == typed          # already the default: nothing changes
        if self.clear:
            self.path.unlink(missing_ok=True)
            return True
        self.st.write_private(self.path, json.dumps({"typed": typed, "had": "model" in d, "model": d.get("model"),
                                                     "at": time.time(), "settings": str(settings)}).encode())
        return True

    def drop(self):
        """Nothing was typed: no write to undo, and the owner may choose that model as the default right now."""
        self.path.unlink(missing_ok=True)
        self.clear = True

    def restore(self):
        """Put the default back if the typed model has been saved. True = nothing is left to put back."""
        from . import harness_setup
        try:
            note = json.loads(self.path.read_text())
            typed, had, model, at = note["typed"], note["had"], note["model"], float(note["at"])
            # the file named when the id was typed: by now another session, or none, may be attached
            settings = Path(note["settings"]) if note.get("settings") else DefaultGuard(self.st)._settings()
        except (OSError, ValueError, KeyError, TypeError):
            self.clear = True
            return True

        over = not 0 <= time.time() - at <= self.TTL
        try:
            if over and settings.stat().st_mtime > at + self.TTL:
                self.path.unlink(missing_ok=True)         # written after the window: the owner's own choice
                self.clear = True
                return True
        except OSError:
            pass

        def change(d):
            if d.get("model") != typed:
                return []
            if had:
                d["model"] = model
            else:
                del d["model"]
            return ["model"]
        try:
            done = harness_setup._merge_json(settings, change)
        except (harness_setup.Skip, OSError):         # being written right now / unreadable: the next look decides
            done = []
        self.clear = bool(done) or over
        if self.clear:
            self.path.unlink(missing_ok=True)
        return self.clear


def key_of(display_name):
    """Model id for a status-line display name ("Opus 5.5 (1M context)" → "opus-5.5-1m-context"), or None."""
    if not isinstance(display_name, str) or not display_name.strip():
        return None
    return slug(re.sub(r"\s*\(default\)\s*$", "", display_name, flags=re.I)) or None


def valid_id(model):
    return model == "default" or (isinstance(model, str) and bool(ID_RE.match(model)))


def resolve(word, rows):
    """`/model` words → id: an exact id / label, a family name (first row of that family as the picker orders them),
    `opus1m` (the 1M row), a full model id (`claude-opus-5-6`) or `default`. None when unknown."""
    w = slug(id_name(word) or word)
    labels = [r for r in (rows or LEGACY) if not r.startswith("Default")]
    if w == "default":
        return "default"
    for lab in labels:
        if slug(lab) == w:
            return w
    if w in ("opus1m", "opus-1m"):
        return next((slug(l) for l in labels if l.startswith("Opus") and "1M" in l), "opus-1m-context")
    if w in FAMILIES:
        return next((slug(l) for l in labels if slug(l).startswith(w) and "1m" not in slug(l)), None)
    return w if re.fullmatch(r"(opus|sonnet|fable|haiku)-\d+(\.\d+)?(-1m-context)?", w) else None


def matches(model, key):
    """Does the status line's model id `key` satisfy the requested `model`? A version-less LEGACY row ("fable") is met by
    any version of that family with the same context size; everything else must be exact."""
    if not key or not model:
        return False
    if model == key:
        return True
    fam = model.split("-")[0]
    return model in {slug(l) for l in LEGACY} and key.startswith(fam + "-") and ("1m" in model) == ("1m" in key)


def screen(binary, pane):
    """What the pane shows right now (Herdr's visible snapshot, plain text) — Relay's proven route."""
    import subprocess
    try:
        p = run([binary, "agent", "read", pane, "--source", "visible"], 4.0)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return p.stdout if p.returncode == 0 else None


def keys(binary, pane, *names):
    return bool(names) and _run(binary, "agent", "send-keys", pane, *names) is not None


def prompt(binary, pane, text):
    return _run(binary, "agent", "prompt", pane, text) is not None


class Herdr:
    """The owner's terminal, reached through Herdr."""

    def __init__(self, session, binary, pane, status):
        self.session, self.binary, self.pane, self._status = session, binary, pane, status

    def status(self):
        return self._status

    def refresh(self):
        """Look for the pane again → its status, or None when it is gone."""
        pane, status = locate(self.session, self.binary)
        self._status = status if pane == self.pane else None
        return self._status

    def screen(self):
        return screen(self.binary, self.pane)

    def draft(self, text):
        return draft_of(text)

    def keys(self, *names):
        return keys(self.binary, self.pane, *names)

    def prompt(self, text):
        return prompt(self.binary, self.pane, text)


_KEY_BYTES = {"esc": b"\x1b", "up": b"\x1b[A", "down": b"\x1b[B", "right": b"\x1b[C", "left": b"\x1b[D", "s": b"s"}


class Own:
    """Agent J's own terminal: the screen its menu desk keeps and the PTY it holds. Every look and every write runs on the
    event loop, so a check and the write it allows are one step: `/model` goes only into the empty prompt of an idle session,
    a key only into an open model picker. Nothing is written once the terminal is another one, ended, or the owner stopped."""
    CALL_S = 10.0
    READY_S = 6.0                # a picker just closed: until the session says idle again
    ECHO_S = 3.0

    def __init__(self, agent, loop):
        from . import native_advisory
        self.agent, self.loop, self.ident = agent, loop, native_advisory.pty_identity(agent)

    def _call(self, fn):
        """fn() on the event loop, for the switch's thread; None when the loop is gone. A late one never runs."""
        from concurrent.futures import Future, TimeoutError as Late
        f = Future()

        def go():
            if f.set_running_or_notify_cancel():
                try:
                    f.set_result(fn())
                except Exception as e:  # noqa: BLE001 — handed to the thread that asked
                    f.set_exception(e)
        try:
            self.loop.call_soon_threadsafe(go)
            return f.result(self.CALL_S)
        except (RuntimeError, OSError):
            return None
        except Late:
            f.cancel()
            return None

    def _same(self):
        from . import native_advisory
        return (self.ident is not None and native_advisory.pty_identity(self.agent) == self.ident
                and not self.agent.menu_desk.stopping)

    def _status(self):
        from . import native_advisory
        a = self.agent
        if not self._same():
            return None
        if a.halting or a.host.stopped() is True:
            return "stopped"
        reg = (native_advisory.registry(a) or {}).get("status")
        if a.state.status == "waiting" or getattr(a.menu_desk, "current", None) or reg == "waiting":
            return "blocked"
        go, _ = a._control_gate(reg)                 # the same gate a phone /compact passes: background work does not count
        return "idle" if go and native_advisory.settled(a) else "working"

    def status(self):
        return self._call(self._status)

    refresh = status

    def _write(self, data):
        import os
        try:
            return os.write(self.agent.master, data) == len(data)
        except OSError:
            return False

    def screen(self):
        return self._call(lambda: self.agent.menu_desk.surface.text() if self._same() else None)

    def repaint(self, rows):
        self._call(lambda: self.agent._repaint(rows) if self._same() else None)

    def draft(self, text):
        """What is typed in the prompt. Claude Code's own grey suggestion there is nobody's draft."""
        return self._call(lambda: input_text(self.agent.menu_desk.surface.text(ghost=False)) if self._same() else None)

    def _unread(self):
        """Something is drawn that our screen does not show yet: no key on the strength of an old screen. Anything but "nothing
        there" counts; poll() does not serve terminals on macOS."""
        import select
        fd = self.agent.master
        try:
            if sys.platform != "linux":
                return bool(select.select([fd], [], [], 0)[0])
            p = select.poll()
            p.register(fd, select.POLLIN)
            return bool(p.poll(0))
        except (OSError, ValueError, TypeError):
            return True

    def keys(self, *names):
        def go():
            if not self._same() or not picker_open(self.agent.menu_desk.surface.text()):
                return False
            return None if self._unread() else self._write(b"".join(_KEY_BYTES[n] for n in names))
        for _ in range(40 if names else 0):
            done = self._call(go)
            if done is not None:
                return done
            time.sleep(.03)
        return False

    def _ready(self, typed=""):
        s = self.agent.menu_desk.surface
        t = s.text()
        return (self._status() == "idle" and not self.agent.open_cards and not self.agent._asks_open() and not self._unread()
                and not picker_open(t) and not confirm_open(t) and not dialog_on_screen(t)
                and input_text(s.text(ghost=False)) == typed)

    def prompt(self, text):
        """True = typed and sent · None = nothing was typed (the session is not idle any more)."""
        from .native_advisory import single_chunk
        whole = single_chunk(self.agent.session)
        deadline = time.monotonic() + self.READY_S
        while not self._call(lambda: self._ready() and self._write(text.encode() + (b"\r" if whole else b""))):
            if self.status() not in ("idle", "blocked") or time.monotonic() >= deadline:
                return None
            time.sleep(.1)
        if whole:
            return True
        deadline = time.monotonic() + self.ECHO_S    # older versions take the Enter apart from the text
        while time.monotonic() < deadline:
            time.sleep(.1)
            if self._call(lambda: self._ready(text) and self._write(b"\r")):
                return True
        self._call(lambda: self._same() and input_text(self.agent.menu_desk.surface.text(ghost=False)) == text
                   and self._write(b"\x7f" * len(text)))
        return None


def picker_open(text):
    return "Select model" in text and "use this session only" in text


def confirm_open(text):
    return ("Switch model?" in text or "Change effort level?" in text) and "Yes, switch to" in text


def _picker_part(text):
    i = text.rfind("Select model")
    return text[i:] if i >= 0 else ""


def rows(text):
    out = []
    for line in _picker_part(text).splitlines():
        m = _ROW.match(line)
        if m:
            out.append((m.group(3).strip(), bool(m.group(1)), (m.group(4) or "").strip()))
    return out


_VERSIONED = re.compile(r"^(Opus|Sonnet|Fable|Haiku)\s+(\d+(?:\.\d+)?)\b", re.I)


def row_name(label, desc=""):
    """P538 (#302): the row's model WITH its version, as the terminal status line names it. Claude Code 2.1.3xx labels
    the newest of each family bare ("Opus") and says the version in the description column ("Opus 5.5 · Best for …");
    "Default (recommended)" says which model it is the same way. A label that already has a version stays as it is."""
    label, desc = str(label).strip(), str(desc or "").strip()
    if id_name(label):               # a typed full id this Claude Code does not know is listed by that id
        return id_name(label)
    v = _VERSIONED.match(desc)
    if not v:
        return label
    full = v.group(1).capitalize() + " " + v.group(2)
    if label.startswith("Default"):
        return "Default (" + full + ")"
    fam = label.split()[0].lower() if label.split() else ""
    if re.search(r"\d", re.sub(r"\(.*?\)", "", label)) or fam != v.group(1).lower():   # "(1M context)" is no version
        return label
    rest = label[len(label.split()[0]):].strip()        # context belongs to the model, including description-only rows
    if not rest and re.search(r"\b1M\s+context\b", desc, re.I):
        rest = "(1M context)"
    return full + (" " + rest if rest else "")


def names(text):
    """The picker's rows as versioned names (row_name), in its order."""
    return [row_name(lab, desc) for lab, _, desc in rows(text)]


def row_index(text, model):
    """A versioned id matches its versioned row; a bare id ("opus", from Relay's LEGACY rows or a typed family) its bare
    row — so "opus" picks the row Claude Code calls "Opus", never "Opus 4.8"."""
    for i, (lab, _, desc) in enumerate(rows(text)):
        if not lab.startswith("Default") and model in (slug(row_name(lab, desc)), slug(lab)):
            return i
    return None


def family_index(text, family):
    """The first row of `family` as this picker orders them (never a 1M row): what Claude Code itself means by the alias."""
    for i, name in enumerate(names(text)):
        if slug(name).startswith(family + "-") and "1m" not in slug(name):
            return i
    return None


def default_index(text):
    return next((i for i, (lab, _, _) in enumerate(rows(text)) if lab.startswith("Default")), None)


def cursor_index(text):
    return next((i for i, (_, cur, _) in enumerate(rows(text)) if cur), None)


def effort_on_screen(text):
    found = _EFFORT.findall(_picker_part(text))
    return found[-1].lower() if found else None


def input_text(text):
    """The draft in the input box ("" = empty), or None when no prompt is on screen. The box sits between the last two rules;
    a draft may start on its second line, and one taller than the screen shows only the lower rule."""
    lines = text.splitlines()
    edge = [i for i, line in enumerate(lines) if line.startswith("─" * 10)]
    if edge:
        box = lines[edge[-2] + 1:edge[-1]] if len(edge) > 1 else []
        return "\n".join(box)[1:].strip() if box and box[0].startswith("❯") else None
    last = None
    for line in lines:
        m = _INPUT.match(line)
        if m and not _ROW.match(line):
            last = (m.group(1) or "").strip()
    return last


def draft_of(text):
    """input_text, without the grey `Try "…"` Claude Code itself shows in the empty box of a new or just cleared conversation."""
    got = input_text(text)
    return "" if got and re.fullmatch(r'Try "[^"\n]*"', got) else got


def dialog_on_screen(text):
    return bool(_DIALOG.search("\n".join(text.splitlines()[-16:])))


class _Gone(Exception):
    pass


def _pick(via, find, effort, sleep, seen, picked):
    try:
        return _pick_row(via, find, effort, sleep, seen, picked)
    except _Gone:
        return "terminal_gone"


def _pick_row(via, find, effort, sleep, seen, picked):
    def look():
        sleep(STEP_S)
        text = via.screen()
        if text is None and via.refresh() is None:
            raise _Gone
        return text or ""

    def until(ok, tries=LAND_TRIES):
        """A loaded computer draws late: look again before calling a key lost."""
        for _ in range(tries):
            text = look()
            if ok(text) or not picker_open(text):
                break
        return text

    def bail(why):
        t = via.screen() or ""
        if confirm_open(t):
            return "model_confirmation"
        if picker_open(t):
            via.keys("esc")
        return why

    typed = via.prompt("/model")
    if not typed:
        return "prompt_refused" if typed is False else "not_typed"
    for _ in range(OPEN_TRIES):
        text = look()
        if picker_open(text) and rows(text):
            break
    else:
        return bail("no_picker")
    seen[:] = names(text)
    want, at = find(text), cursor_index(text)
    if want is None:
        return bail("row_missing")
    picked[:] = [names(text)[want]]
    if at is None:
        return bail("no_cursor")
    if want != at:
        via.keys(*(["down"] * (want - at) if want > at else ["up"] * (at - want)))
        text = until(lambda t: cursor_index(t) == want)
        if cursor_index(text) != want or find(text) != want:
            return bail("cursor_missed")
    if effort is not None:
        for _ in range(len(RING) + 1):
            cur = effort_on_screen(text)
            if cur == effort:
                break
            if cur is None:
                return bail("no_effort")
            via.keys("right" if RING.index(cur) < RING.index(effort) else "left")
            text = until(lambda t: effort_on_screen(t) not in (cur, None))
        else:
            return bail("effort_missed")
    if not picker_open(text) or cursor_index(text) != want or not via.keys("s"):
        return bail("picker_moved")
    for _ in range(SETTLE_TRIES):
        text = look()
        if confirm_open(text):
            return "model_confirmation"
        if not text or picker_open(text):
            continue
        return None
    return bail("did_not_settle")


def _type_full_id(via, full, guard, sleep):
    """`/model <full id>` for a model the picker does not list; the owner's default is put back (DefaultGuard)."""
    if not guard.hold(full):
        return "settings_unreadable"
    noted, said = not guard.clear, False
    for _ in range(OPEN_TRIES):                 # right after the picker's Esc a "/" would be read as Alt+/ and swallowed
        sleep(STEP_S)
        text = via.screen() or ""
        if via.draft(text) == "" and not (picker_open(text) or confirm_open(text) or dialog_on_screen(text)):
            break
    else:
        guard.drop()
        return "not_typed"
    typed = via.prompt("/model " + full)
    if not typed:
        if typed is None:
            guard.drop()                        # nothing reached the terminal: nothing will be saved
            return "not_typed"
        return "prompt_refused"
    deadline = time.monotonic() + TYPED_WAIT_S
    while True:
        sleep(STEP_S)
        text = via.screen()
        if text is None and not via.refresh():
            guard.restore()                     # already saved → back now; saved later → the note does it
            return "terminal_gone"
        text = text or ""
        if confirm_open(text):
            return "model_confirmation"         # the guard stays: saying yes there saves the default as well
        said = said or "Set model to" in text.rpartition("/model " + full)[2]
        if guard.restore() and (noted or said):
            return None
        if time.monotonic() >= deadline:
            return None if said else "did_not_settle"


def _herdr(session):
    """→ (Herdr | None, the refusal when there is none)."""
    binary = herdr_bin()
    if not binary:
        return None, {"result": UNAVAILABLE, "why": no_herdr(), "rows": None}
    pane, status = locate(session, binary)
    if not pane:
        return None, {"result": NO_PANE, "why": no_pane(binary), "rows": None}
    return Herdr(session, binary, pane, status), None


def _own_screen(own, sleep):
    """The own terminal's screen. Just taken over again after a restart it holds nothing, or only the bits drawn since: an idle
    Claude Code that shows neither its prompt nor any menu is asked to redraw."""
    def whole(text):
        return text is None or input_text(text) is not None or dialog_on_screen(text) or picker_open(text) or confirm_open(text)
    for _ in range(3):               # a frame being drawn right now has no prompt line either
        text = own.screen()
        if whole(text):
            return text
        sleep(STEP_S)
    for rows_ in (39, 40):           # two sizes: the second one is the terminal's own
        own.repaint(rows_)
        for _ in range(4):
            sleep(STEP_S)
            text = own.screen()
            if text is None:
                return None
    return text


def apply(session, model, effort, sleep=time.sleep, guard=None, alias=None, own=None):
    """Switch `session` to (model id | "default", effort | None) for this session only. `guard`: a DefaultGuard, which allows
    typing the full id of a known model the picker does not list. `alias`: the owner said only "opus" / "sonnet" and `model` is
    what an earlier picker meant by it — when that row is gone (Claude Code was updated) this picker's own row is meant.
    `own`: the session runs in Agent J's own terminal (Own); Herdr is not asked then, installed or not.
    → {"result": sent|busy|blocked|no_pane|unavailable|failed|gone, "why", "rows", "direct" (typed by its full id: an effort asked
    for with it is set only after the owner's "Switch model?"), "picked"}; nothing half-typed stays behind."""
    if not valid_id(model) or (effort is not None and effort not in EFFORTS):
        return {"result": FAILED, "why": "not_in_catalogue", "rows": None}
    via, no = (own, None) if own is not None else _herdr(session)
    if via is None:
        return no
    kind, status = ("own" if own is not None else "herdr"), via.status()
    if own is not None and status is None:
        return {"result": GONE, "why": "terminal_gone", "rows": None}
    if status in _BLOCKED:
        return {"result": BLOCKED, "why": kind + "_blocked", "rows": None}
    if status not in _QUIET:
        return {"result": BUSY, "why": f"{kind}_{status}", "rows": None}
    text = via.screen() if own is None else _own_screen(own, sleep)
    if text is None:
        return {"result": UNAVAILABLE if own is None and via.refresh() else GONE, "why": "unreadable", "rows": None}
    if dialog_on_screen(text) or picker_open(text) or confirm_open(text):
        return {"result": BLOCKED, "why": "dialog_on_screen", "rows": None}
    draft = via.draft(text)
    if draft is None:
        return {"result": BUSY, "why": "no_prompt_line", "rows": None}
    if draft:
        return {"result": BUSY, "why": "input_not_empty", "rows": None}
    seen, picked, direct = [], [], False
    if model == "default":
        why = _pick(via, default_index, effort, sleep, seen, picked)
    else:
        def find(t):
            i = row_index(t, model)
            return family_index(t, alias) if i is None and alias else i
        why = _pick(via, find, effort, sleep, seen, picked)
        full = full_ids().get(model)
        direct = why == "row_missing" and guard is not None and bool(full) and not alias
        if direct:
            why = _type_full_id(via, full, guard, sleep)
            if why is None:
                picked[:] = [id_name(full)]
                if effort is not None:           # the running model has a row now, whatever this version calls it
                    listed = list(seen)
                    why = _pick(via, lambda t: row_index(t, model), effort, sleep, seen, picked)
                    seen[:] = listed
        if why == "row_missing" and model.endswith("1m-context"):
            # The 1M row may only be offered while the session runs its default model: Default + `s` (still
            # session-only) first; the status line receipt decides whether it landed.
            why = _pick(via, default_index, None, sleep, seen, picked)
            if why is None:
                why = _pick(via, lambda t: row_index(t, model), effort, sleep, seen, picked)
    if why is None:
        result = SENT
    elif why == "model_confirmation":
        result = BLOCKED
    elif why in ("row_missing", "settings_unreadable"):
        result = FAILED
    else:                                        # a turn that began or a terminal that went away in between is not a failure
        now = via.refresh()
        result = GONE if now is None else BLOCKED if why == "not_typed" and now in _BLOCKED else BUSY if why == "not_typed" else FAILED
    return {"result": result, "why": why, "rows": seen or None, "direct": direct,
            "picked": key_of(picked[-1]) if picked and not picked[-1].startswith("Default") else None}
