"""vr-1213 (c) / INCOMING-0317: a reply never asks the owner to type a Claude Code `! command` into a terminal.

A finished fenced block whose only line is a `!`-prefixed shell command (Claude Code's bang mode) is rewritten into the
run-button shape of agentj-reply-components: a `bash` fence holding the bare command, with the host label alone on the
line right above it. The page then shows its 「执行」 button; the line is still an Agent-written line (H1 card, host
approvals and protected-file checks unchanged) — this only changes how the reply is shown.
A block is rewritten only when no fence-like line follows it (a later block would inherit the label on the page). Blocks in
quotes, multi-line blocks, other languages and unfinished fences are left as they are.

0.31.18 (Jarvis 12-14, second miss): when the label ENDS the line right above a shell block (「…要加载的话，在 Agent J 主机上运行：」),
that label is split onto its own line, as the page expects. Only a trailing, non-negated label is moved; words after the label,
quoted lines and non-shell blocks stay as they are. Display only, like the `!` rewrite.
"""
from __future__ import annotations

import re

LABEL = {"zh": "在 Agent J 主机上运行：", "en": "On the Agent J host:"}
_LABELS = ("在 Agent J 主机上运行：", "请在 Agent J 主机的网页终端运行：", "On the Agent J host:")
_LANGS = ("", "sh", "bash", "shell", "zsh", "console")
_FENCE = re.compile(r"(?m)^(?P<ind>[ \t]*)(?P<f>`{3,}|~{3,})(?P<lang>[^\s`~]*)[^\n`]*\n"
                    r"(?P<body>(?:(?!(?P=ind)(?P=f)).*\n){1,3}?)(?P=ind)(?P=f)[ \t]*$")
_LATER_FENCE = re.compile(r"(?m)^[ \t]*(?:>[ \t]*)*(?:`{3,}|~{3,})")
_BANG = re.compile(r"^[ \t]*![ \t]*(?P<cmd>\S.*?)[ \t]*$")
_NEG_ZH = ("不", "别", "勿", "不要", "不能", "不可", "不用", "无需", "不必", "千万别")
_TAIL_ZH = re.compile(r"请?在\s*Agent J\s*主机(?:上|的网页终端中?)运行\s*[:：]$", re.I)
_TAIL_EN = re.compile(r"\b(?:(?:run\s+(?:it\s+|this\s+)?)?on the Agent J host|run in the Agent J host['’]s web terminal)\s*[:：]$", re.I)
_NEG_EN = re.compile(r"\b(?:not|never|don['’]t|do not)\s+(?:run\s+(?:it\s+|this\s+)?)?$", re.I)


def _tail_label(line: str):
    """The host label ending `line` (with its start) when it is not the whole line and not negated; else None."""
    m = _TAIL_ZH.search(line)
    if m and not line[:m.start()].endswith(_NEG_ZH):
        return m.start()
    m = _TAIL_EN.search(line)
    if m and not _NEG_EN.search(line[:m.start()]):
        return m.start()
    return None


def split_labels(text: str) -> str:
    """Put a trailing host label of the line above a finished shell fence on its own line (page run-button shape)."""
    if not isinstance(text, str) or ("```" not in text and "~~~" not in text) or ("Agent J" not in text):
        return text
    out, last = [], 0
    for m in _FENCE.finditer(text):
        if m.group("lang").lower() not in _LANGS or ">" in m.group("ind"):
            continue
        before = text[last:m.start()]
        body = before.rstrip("\n")
        cut = body.rfind("\n") + 1
        line = body[cut:]
        stripped = line.strip()
        if not stripped or stripped.startswith(">") or stripped in _LABELS:
            continue
        at = _tail_label(line.rstrip())
        if at is None or not line[:at].strip():
            continue
        head, label = line[:at].rstrip(), line[at:].strip()
        ind = line[:len(line) - len(line.lstrip())]
        out.append(text[last:last + cut] + head + "\n\n" + ind + label + before[len(body):] + text[m.start():m.end()])
        last = m.end()
    if not out:
        return text
    return "".join(out) + text[last:]


def rewrite(text: str, lang: str = "zh") -> str:
    text = split_labels(text)
    if not isinstance(text, str) or "!" not in text or ("```" not in text and "~~~" not in text):
        return text
    label = LABEL["en" if lang == "en" else "zh"]
    out, last = [], 0
    for m in _FENCE.finditer(text):
        if _LATER_FENCE.search(text, m.end()):
            continue          # review F3: any later fence-like line (md.js is wider than _FENCE) would inherit the label
        if m.group("lang").lower() not in _LANGS or ">" in m.group("ind"):
            continue
        lines = [ln for ln in m.group("body").split("\n") if ln.strip()]
        bang = _BANG.match(lines[0]) if len(lines) == 1 else None
        if not bang or "\t" in bang.group("cmd") or len(bang.group("cmd")) > 4096:
            continue
        ind, f = m.group("ind"), m.group("f")
        before = text[last:m.start()]
        prev = before.rstrip("\n").rsplit("\n", 1)[-1].strip()
        if prev.startswith(">"):
            continue
        head = "" if prev in _LABELS else f"{ind}{label}\n\n"
        if head and before and not before.endswith("\n\n"):
            head = ("\n" if before.endswith("\n") else "\n\n") + head
        out.append(before + head + f"{ind}{f}bash\n{ind}{bang.group('cmd')}\n{ind}{f}")
        last = m.end()
    if not out:
        return text
    return "".join(out) + text[last:]
