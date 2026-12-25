"""One context percentage for phone, heartbeat and compaction: the harness's own when it reports one.

Never substitute model aliases or cumulative spend for a missing native window.
Newer Claude Code measures its percentage against the auto-compaction window, not `max` (the whole window), so the two may
differ by any amount (vr-cloud-context-meter-1224); that window is configurable and is only ever derived from a reading.
"""
import math
import time

MAX_AGE = 2 * 3600


def number(v):
    return type(v) in (int, float) and math.isfinite(v) and v >= 0


def display_percent(ctx):
    """The percentage the harness reported itself, when it is a sane one."""
    if not isinstance(ctx, dict):
        return None
    value = ctx.get('pct')
    return value if number(value) and value <= 100 else None


def percent(ctx):
    """The one number for the water, the notices and compaction: the reported percentage, else used / max; None = broken."""
    if not isinstance(ctx, dict):
        return None
    if ctx.get('pct') is not None:
        return display_percent(ctx)
    used, maximum = ctx.get('used'), ctx.get('max')
    if not number(used) or not number(maximum) or maximum <= 0 or used > maximum:
        return None
    return 100 * used / maximum


def view(ctx):
    """`ctx` with `window`, the limit its percentage is measured against, so used / window / pct agree. When they cannot
    (no usable count, or a window larger than the whole one) only the percentage stays. Readings without one: unchanged."""
    if ctx.get('pct') is None:
        return ctx
    pct, used, maximum = ctx['pct'], ctx.get('used'), ctx.get('max')
    whole = maximum if number(maximum) and maximum > 0 else None
    window = None
    if number(used):
        # The reported percentage is a rounded one and may leave the last reply out: half a point from used / max means
        # max is the exact limit; so does a full point when the derived one would be larger than the whole window.
        off = abs(pct - 100 * used / whole) if whole else None
        derived = round(100 * used / pct) if used and pct else None
        if off is not None and off <= 0.5:
            window = whole
        elif derived and (whole is None or derived <= whole):
            window = derived
        elif off is not None and off <= 1:
            window = whole
    if window is None:
        return {k: v for k, v in ctx.items() if k not in ('used', 'max')}
    return {**ctx, 'window': window}


def current(host):
    ctx = (getattr(host, 'meter_state', None) or {}).get('ctx')
    if percent(ctx) is None:
        return None
    agent = getattr(host, 'agent', None)
    if not agent:
        return None
    from .heartbeat import session_key
    if ctx.get('session_key') is not None and ctx['session_key'] != session_key(agent):
        return None
    kind = getattr(agent, 'kind', None)
    if kind == 'codex':
        sid = getattr(agent, 'tid', None)
    elif kind in ('acp', 'kimi', 'qwen', 'dsh', 'opencode'):
        sid = getattr(agent, 'sid', None)
    else:
        sid = (getattr(agent, 'session', None) or {}).get('sessionId')
    if ctx.get('session_id') is not None and ctx['session_id'] != sid:
        return None
    at = ctx.get('at')
    if at is not None and (not number(at) or at > time.time() + 60 or time.time() - at > MAX_AGE):
        return None
    model = ctx.get('model_id')
    if model is not None:
        selected = (getattr(agent, 'cfg', None) or {}).get('model')
        if selected and (getattr(agent, 'cfg', None) or {}).get('session_mode') != 'shared' and model != selected:
            return None
        if (getattr(agent, 'cfg', None) or {}).get('session_mode') == 'shared':
            native = getattr(agent, '_native_last', None)
            if isinstance(native, dict) and native.get('source_at') != ctx.get('at'):
                return None
    return view(ctx)
