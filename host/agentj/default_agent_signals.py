"""R-0109 R1: did the owner's main harness fail in a way the Default Agent takes over? Pure verdict, no wiring.

Only host-observed facts decide (fixed error signals, quota readings, the start result, connectivity); the failing model
never does. The matchers are the existing ones: fallback.credit_low, quota_resume, auth_rescue, the Codex failure words.
S0 no usable harness · S1 5-hour window / 429 · S2 weekly · S3 login · S4 billing / plan · S5 process did not start.
Offline (S6) and turns the owner did not start return None.
"""
from __future__ import annotations

import re
import time

from . import quota_resume as qr

WINDOW = 5 * 3600 + 600      # an unnamed limit resetting later than any 5-hour window can is the weekly one
_MISSING = re.compile(r"(?:没找到|找不到)\s*(?:Claude|Codex|OpenCode|Kimi|Qwen|DeepSeek)|command not found|spawn \S+ ENOENT|"
                      r"not installed on the Agent J host|executable missing", re.I)
_NOSTART = re.compile(r"没有启动|没能启动|did not start|could not start", re.I)
# 0.31.13: the failure type the adapter read from the harness itself (Codex codex_failure kinds, Claude login) → signal;
# None = provider unreachable. 'usage' only picks the limit rules below; other types fall through to the text.
RAW = {'rate': ('S1', 'rate_limit_429'), 'quota': ('S4', 'credit_low'), 'plan': ('S4', 'plan'), 'workspace': ('S4', 'plan'),
       'auth': ('S3', 'login'), 'login': ('S3', 'login'), 'region': None, 'network': None}


def _sig(signal, reason, retry_at=None):
    return {'signal': signal, 'reason': reason, 'retry_at': retry_at}


def _windows(q) -> dict:
    """Live meters {h5|week: {pct, reset}} or a quota.report() harness row (week at the top, h5 inside)."""
    if not isinstance(q, dict):
        return {}
    w = {k: q[k] for k in ('h5', 'week') if isinstance(q.get(k), dict)}
    if 'week' not in w and q.get('status') == 'ok' and 'used_pct' in q:
        w['week'] = {'used_pct': q['used_pct'], 'reset_at': q.get('reset_at')}
    return w


def classify(error: str = '', *, owner_turn: bool = True, harness_ready: bool = True, started: bool = True,
             online: bool = True, quota: dict | None = None, now: float | None = None, harness: str = '',
             rate: dict | None = None, raw: str | None = None) -> dict | None:
    """→ None or {'signal': 'S0'..'S5', 'reason': short code, 'retry_at': epoch s | None}. `rate` = this turn's Claude
    rate_limit_event info (rejected → names the window and its reset); `raw` = the adapter's failure type (RAW), read first."""
    if not owner_turn or not online:
        return None
    if not harness_ready:
        return _sig('S0', 'no_harness')
    if not started:
        return _sig('S5', 'not_started')
    from . import auth_rescue, claude_auth
    from .agent import _CODEX_PLAN, _CODEX_RATE, _CODEX_USAGE
    from .fallback import credit_low
    now = time.time() if now is None else now
    text = error if isinstance(error, str) else ''
    low, w = text.lower(), _windows(quota)
    if credit_low(text):
        return _sig('S4', 'credit_low')
    if raw in RAW:
        r = RAW[raw]
        return r and _sig(*r, qr.sane(qr.parse_when(text, now), now) if raw == 'rate' else None)
    lim = qr.limit_of(text, rate)
    if lim is None and (raw == 'usage' or any(x in low for x in _CODEX_USAGE)):
        lim = 'weekly' if 'weekly' in low else 'session' if '5-hour' in low else ''
    if lim is not None:
        model = lim in qr.MODEL_LIMITS
        at = qr.reset_time(harness, text, rate, None if model else w, None, now)
        if model:
            return _sig('S2', 'model_limit', at)
        if lim == 'session':
            return _sig('S1', 'rate_limit_5h', at)
        if lim == 'weekly' or qr.from_meters({'w': w.get('week')}, now) or at and at - now > WINDOW:
            return _sig('S2', 'weekly_limit', at)
        return _sig('S1', 'usage_limit', at)
    if re.search(r"\b429\b", text) or any(x in low for x in _CODEX_RATE):
        return _sig('S1', 'rate_limit_429', qr.sane(qr.parse_when(text, now), now))
    kind = auth_rescue.classify(harness, text)
    if kind == 'login':
        return _sig('S3', 'login')
    if kind == 'balance':
        return _sig('S4', 'credit_low')
    if kind == 'rate_limit':
        return _sig('S1', 'usage_limit', qr.reset_time(harness, text, None, w, None, now))
    pat = dict(claude_auth._SWITCH_PATTERNS)
    if any(x in low for x in _CODEX_PLAN) or re.search(pat['plan'], low):
        return _sig('S4', 'plan')
    if _MISSING.search(text):
        return _sig('S5', 'binary_missing')
    if _NOSTART.search(text):
        return _sig('S5', 'not_started')
    if re.search(pat['network'] + '|' + pat['region'], low):
        return None              # provider unreachable: not a used-up window even when a reading is high
    for key, signal, reason in (('week', 'S2', 'weekly_limit'), ('h5', 'S1', 'rate_limit_5h')):
        at = qr.sane(qr.from_meters({key: w.get(key)}, now), now)
        if at:                   # the turn failed and this window is used up (≥ 95 %, reset still ahead)
            return _sig(signal, reason, at)
    return None


def recovered(sig: dict, *, quota=None, now=None) -> bool:
    """May the main harness take over again? S1/S2: its reset time passed, or a reading shows a new window (its reset
    later than the one that refused, below 95 %). Unknown reset, S0 and S3–S5: False — the next real turn decides."""
    if not isinstance(sig, dict) or sig.get('signal') not in ('S1', 'S2') or not qr._num(sig.get('retry_at')):
        return False
    now, at = time.time() if now is None else now, sig['retry_at']
    if now >= at:
        return True
    if sig.get('reason') == 'model_limit':
        return False
    r = _windows(quota).get('h5' if sig['signal'] == 'S1' else 'week') or {}
    pct, reset = r.get('pct', r.get('used_pct')), qr._unix(r.get('reset', r.get('reset_at')))
    return bool(qr._num(pct) and pct < qr.EXHAUSTED and reset and reset > at + 60)


def owner_turn(agent) -> bool:
    """The owner started this turn: not a workflow CEO, friend / untrusted, scheduled or system turn (P401's rule)."""
    from . import provenance
    return not (getattr(agent, 'cfg', None) or {}).get('_workflow_ceo') and not provenance.untrusted_turn(agent) \
        and not provenance.unattended_turn(agent)
