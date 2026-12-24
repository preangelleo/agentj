"""Host turn classification used by ADR-0307 off-list policy."""
from __future__ import annotations

import asyncio
import contextlib
import contextvars

# Listing branches only: jcards_todo.command / jcards_cal.command (read-only).
DUE = (("card", "todo", "due"), ("card", "cal", "due"))
DUE_COMMANDS = tuple("agentj " + " ".join(shape) for shape in DUE)
_NATIVE_COMPLETION = contextvars.ContextVar("native_completion", default=None)


def _main_send(host):
    from . import approval_review, provenance
    agent = getattr(host, "agent", None)
    if (agent is None or provenance._paired_source() is not provenance._UNSET or provenance._REQUEST.get() is not provenance._UNSET
            or provenance.task_scope() is not None or approval_review.ORIGIN.get() is not None
            or provenance._shared_child(agent) is not provenance._UNSET):
        return None
    return getattr(agent, "cur_send", None)


def is_native_completion(host):
    native = _NATIVE_COMPLETION.get()
    return native is not None and native[0] is host and native[1] is asyncio.current_task()


def is_completion(host):
    """A main-thread completion, including a source-unknown status-only retry."""
    if is_native_completion(host):
        return True
    from .background_done import CompletionSend
    return type(_main_send(host)) is CompletionSend


def is_host_completion(host):
    return _NATIVE_COMPLETION.get() is None and kind(host) == 'background_done'


@contextlib.contextmanager
def native_completion_request(host):
    token = _NATIVE_COMPLETION.set((host, asyncio.current_task()))
    try:
        yield
    finally:
        _NATIVE_COMPLETION.reset(token)


def kind(host):
    """The host-known kind of the main turn running now, or None. Any task / paired / peer / child scope → None."""
    from . import approval_review, compose, provenance
    from .background_done import CompletionSend
    from .heartbeat import HeartbeatSend
    send = _main_send(host)
    if send is None or provenance.normalize(getattr(send, "source", None))["kind"] != "system" or getattr(send, "hook_notice", None):
        return None
    if type(send) is HeartbeatSend:
        return "heartbeat"
    if type(send) is CompletionSend:
        return "background_done"
    if type(send) is not compose.Send:
        return None
    if send.by == "compact_resume" and getattr(send, "compact_resume", None) is True:
        return "compact_resume"
    meta = getattr(send, "approval_review", None)
    if send.by == "approval-review" and isinstance(meta, dict):
        item = approval_review._outbox(host).get(meta.get("event_id"))
        if item is not None and item.get("target") == approval_review.thread_ref(host.agent) and item.get("request_id") == meta.get("id"):
            return "approval_review"
    return None
