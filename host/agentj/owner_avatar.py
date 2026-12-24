'Developer reference: documentation/notes/OLARES-20261101-HOST-REFERENCE.md.'
from __future__ import annotations

import asyncio
import contextlib

from .policy_registry import harness_tool

CARD_NOTICE_AFTER = 1.0          # s an avatar's approval card stays open before the channel is told where to confirm


async def ask_for(host, origin: str, on_card, tool: str, tool_input: dict, gone=None, **stricter) -> dict:
    """One avatar request through the main approval path; `on_card` once the card is actually waiting. `stricter`: an
    adapter's own require_passkey / risk_scope / ttl, passed on unchanged (batch is always off for an avatar)."""
    kw = {k: v for k, v in stricter.items() if k in ("require_passkey", "risk_scope", "ttl")}
    task = asyncio.ensure_future(host.ask(harness_tool(tool), tool_input, gone, avatar=origin, **{"_harness_permission": True, **kw}))
    try:
        done, _ = await asyncio.wait({task}, timeout=CARD_NOTICE_AFTER)
        if not done and callable(on_card):
            with contextlib.suppress(Exception):
                r = on_card()
                if asyncio.iscoroutine(r):
                    await r
        return await task
    except asyncio.CancelledError:
        task.cancel()
        raise


class _Host:
    """The real host for a runner (tasks.py style), except that the avatar's failures and status never touch the main
    conversation's page, and every approval is the avatar's (ask_for)."""

    def __init__(self, host, origin, on_card):
        object.__setattr__(self, "_h", host)
        object.__setattr__(self, "_origin", origin)
        object.__setattr__(self, "_on_card", on_card)
        object.__setattr__(self, "notes", [])

    def __getattr__(self, name):
        return getattr(self._h, name)

    def owner_failure(self, _text):
        return False

    def __setattr__(self, name, value):
        object.__setattr__(self, name, value)

    async def ask(self, tool, tool_input, gone=None, **kw):
        return await ask_for(self._h, self._origin, self._on_card, tool, tool_input, gone, **kw)

    def agent_notice(self, text, **_kw):
        self.notes.append(str(text)[:2000])

    agent_recovery_notice = local_only = agent_notice

    def turn_failed(self):
        pass

    def fallback_failure(self, _text, _kind=None):
        pass

    def agent_status(self, _s):
        pass

    def meter_update(self, **_kw):
        pass

    def status_changed(self):
        pass

    def auth_signal(self, *_a):
        pass

    busy = None
    auth_rescue = None
