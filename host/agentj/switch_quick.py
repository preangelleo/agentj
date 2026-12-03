"""0390 (st_XSyV): the phone's switch command while the main Agent is failing — run by the host, never by the failing model.

A paired phone's `/switch-harness <harness>` or a short, exact 「切换到 Codex」 / "switch to Codex" is recognised here only
when serve already sees the main Agent failing (the last turn failed, the harness is down or its error is a sign-in).
Then serve answers within seconds and launches the same gated switch job `agentj agent switch` uses (probe, rollback,
receipt). Anything longer, vaguer or with other words keeps going to the main Agent unchanged (P155). No model names are
guessed: 「GPT 6.2」 means Codex with the model Codex had last; the receipt names it.
"""
from __future__ import annotations

import os
import re

# harness id → the words that name it (case-insensitive, whole phrase). A trailing version / model token is tolerated.
_NAMES = (
    ("codex", r"codex(?:\s*cli)?|open\s*ai|chat\s*gpt|gpt"),
    ("claude", r"claude(?:\s*code)?|cc|克劳德"),
    ("opencode", r"open\s*code"),
    ("kimi", r"kimi(?:\s*code)?"),
    ("qwen", r"qwen(?:\s*code)?|通义千问|千问"),
    ("dsh", r"deep\s*seek(?:\s*harness)?|dsh"),
    ("core", r"agent\s*j\s*harness"),
)
_VERSION = r"(?:[\s-]*v?\d+(?:\.\d+)*(?:[\s-]*[a-z][a-z0-9.]*)?)?"      # 「GPT 6.2」 · 「gpt-6.2-sol」 · 「Claude 5」
_ZH_VERB = r"(?:请|麻烦)?(?:你)?(?:帮我|给我)?(?:马上|直接|立即)?(?:切换|切|换|改用|改成|转)(?:到|至|回|成|为|去|回到)?"
_EN_VERB = r"(?:please\s+)?(?:switch|change|go)\s+(?:back\s+)?to(?:\s+the)?"
_TAIL = r"[\s。.!！~～吧啊呀哦]*"
_MAX = 40


def _target(words: str) -> str | None:
    w = words.strip()
    for kind, names in _NAMES:
        if re.fullmatch(r"(?:" + names + r")" + _VERSION + _TAIL, w, re.I):
            return kind
    return None


def _phrase(words: str) -> str | None:
    """「切换到 Codex」 / "switch to Codex" — the verb, then exactly one harness name."""
    w = words.strip()
    m = re.fullmatch(r"(?:" + _ZH_VERB + r"|" + _EN_VERB + r")\s*(.+)", w, re.I | re.S)
    return _target(m.group(1)) if m else None


def parse(text) -> tuple[str, str | None] | None:
    """→ ("slash", kind | None) for `/switch-harness [harness]` (None = bare or not exactly a harness: the host lists the
    choices), ("plain", kind) for an exact short sentence, else None (the message goes to the main Agent as before)."""
    if not isinstance(text, str):
        return None
    t = text.strip()
    m = re.match(r"^[/／]switch[-_]harness(?=\s|$)(.*)$", t, re.S | re.I)
    if m:
        arg = m.group(1).strip()
        if len(arg) > _MAX:
            return "slash", None
        return "slash", (_target(arg) or _phrase(arg)) if arg else None
    if len(t) > _MAX or "\n" in t:
        return None
    kind = _phrase(t)
    return ("plain", kind) if kind else None


def installed(kinds) -> list:
    """The kinds this host can start (saved pin, else PATH): file lookups only — never a version call or probe, so serve
    may ask on its loop. Olares: unknown here, all listed."""
    from . import binaries as b, olares_probe
    if olares_probe.required():
        return list(kinds)
    e = os.environ
    return [k for k in kinds if b._resolve(k, e)["path"] or b._resolve(k, {n: v for n, v in e.items() if not n.endswith(f"_{k.upper()}_BIN")})["path"]]


def choices(current: str | None, off, lang: str, kinds) -> str:
    """The host's own answer for a bare `/switch-harness` while the main Agent is failing (no model involved)."""
    from .harness import LABEL
    names = [k for k in kinds if k != current and k not in off]
    cur = LABEL.get(current or "", current or "")
    if lang == "en":
        return (f"{cur} is failing right now, so Agent J handles the switch itself (no model needed). Send one of:\n"
                + "\n".join(f"/switch-harness {k} — {LABEL.get(k, k)}" for k in names)
                + "\nThe host checks the target first and switches only if it answers.")
    return (f"{cur} 现在出错，切换改由 Agent J 主机直接处理（不经模型）。发下面任意一条：\n"
            + "\n".join(f"/switch-harness {k} — {LABEL.get(k, k)}" for k in names)
            + "\n主机会先检查目标能不能用，能用才切。")


def started(current: str | None, target: str, lang: str) -> str:
    from .harness import LABEL
    F, T = LABEL.get(current or "", current or ""), LABEL.get(target, target)
    if lang == "en":
        return (f"{F} is failing, so Agent J switches to {T} itself (no model needed). Checking {T} first; "
                "the result follows here.")
    return f"{F} 现在出错，由 Agent J 主机直接切换到 {T}（不经模型）。正在先检查 {T} 能不能用，结果稍后在这里显示。"


def hint(current: str | None, off, lang: str, kinds) -> str | None:
    """One line under a failed turn: how to leave the failing harness without that harness's help."""
    from .harness import LABEL
    names = [k for k in kinds if k != current and k not in off]
    if not names:
        return None
    first = names[0] if "codex" not in names else "codex"
    if lang == "en":
        return (f"While {LABEL.get(current or '', current or 'the main Agent')} keeps failing, Agent J switches by itself: in the Agent J app send "
                f"“switch to {LABEL.get(first, first)}” or /switch-harness {first} (works with any of: "
                + ", ".join(LABEL.get(k, k) for k in names) + ").")
    return (f"{LABEL.get(current or '', current or '主 Agent')} 一直出错时，切换由主机直接执行：在 Agent J 遥控器里发「切换到 {LABEL.get(first, first)}」"
            f"或 /switch-harness {first}（可选：" + "、".join(LABEL.get(k, k) for k in names) + "）。")


def origin(host, s, turn):
    """0391: who asked — bound to the job (switch_report.bind), so its receipt returns to this card, also after a restart."""
    from types import SimpleNamespace
    return SimpleNamespace(epoch=host.hist.epoch, device=s.device, agent=host.agent, source={"message_id": turn, "channel": "cmd"},
                           signing_key=host.st.sign_key(s.device) or b"")


def follow(host, job, r, turn, by):
    """0391: the job runs: a scheduled switch updates the interim card; the job's receipt closes it (switch_report.deliver)."""
    from . import slash, switch_harness as sw, switch_report
    if r.get("ok") and not r.get("complete"):
        host.cmd_card("switch-harness", slash.Result(sw._say(r, host.lang), "info"), by, turn, interim=True)
    switch_report.watch(host, job)


# ---- the switch job's side (kept here, outside switch_harness's P155 byte allocation)
OFF = ("{x} 已在这台主机上停用（设置 →「停用的 AI」）",     # phone text: no CLI (avon outcome rule)
       "{x} is turned off on this host (Settings → Turned-off AIs)")


def disabled(prefs=None, st=None) -> frozenset:
    """Harnesses the owner turned off on this host — never a switch / hand-off / quick-switch target."""
    from .preferences import disabled_harnesses
    return disabled_harnesses(prefs, st)


def skip_handoff(st, ctl, frm: str, to: str, reason: str) -> str:
    """The old harness failed its probe AND serve sees its live session failing (e.g. its provider answers 401): asking
    it for a handoff only burns 3 minutes. Switch at once with the local redacted excerpt, and say so."""
    from .harness import LABEL
    from .switch_harness import _lang_of
    st.log("harness_handoff", step="write", result="skipped", frm=frm, to=to)
    F, T = LABEL.get(frm, frm), LABEL.get(to, to)
    try:
        ctl({"cmd": "send", "text": (f"{F} failed its check just now ({reason}), so Agent J does not wait for it to write a "
             f"handoff. Switching to {T} right away with a local redacted conversation excerpt; it may omit progress."
             if _lang_of(st) == "en" else
             f"{F} 刚才的检查没通过（{reason}），不再等它写交接；直接切到 {T}，并提供本地脱敏对话摘录，摘录可能遗漏进度。")})
    except Exception:  # noqa: BLE001 — a notice never aborts a switch
        pass
    return "skipped"


def recovery(rec: dict, T: str, F: str, lang: str, reason) -> str:
    """After a switch whose handoff did not come through or whose old harness is broken: who answers now, what the new
    one got instead of a handoff, why the old one is unavailable."""
    ho, back = rec.get("handoff"), rec.get("back")
    if ho in (None, "ok", "ok_busy", "unchanged") and not back:
        return ""
    en = lang == "en"
    parts = [f"Recovered: {T} answers from now on." if en else f"已恢复：现在由 {T} 回答。"]
    got = {"timeout": ("The handoff wait timed out", "交接等待超时"),
           "skipped": (f"{F} was unavailable, so no handoff was waited for", f"{F} 不可用，没有等交接"),
           "missing": (f"{F} did not write a handoff", f"{F} 没写交接"),
           "refused": (f"{F} could not be asked for a handoff", f"没能请 {F} 写交接")}.get(ho)
    if got:
        parts.append(got[0] + "; it got a local redacted excerpt of recent conversation, so confirm any missing decision."
                     if en else got[1] + "，新 Agent 拿到的是本地脱敏对话摘录，缺的决定请再确认。")
    if isinstance(back, str):
        why = reason(back, rec.get("from") or "", lang).rstrip("。. ")
        parts.append(f"{F} is still unavailable: {why}." if en else f"{F} 目前仍不可用：{why}。")
    return "\n" + (" ".join(parts) if en else "".join(parts))
