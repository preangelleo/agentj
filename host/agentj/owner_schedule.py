"""Live proof for an owner-created Claude timer. No prompt or authority persisted."""
import contextlib
import contextvars
import hashlib
import re

from . import native_owner_launch, provenance, trust_taint


def _digest(prompt):
    if isinstance(prompt, str) and prompt.strip():
        return hashlib.sha256(prompt.encode("utf-8", "surrogatepass")).digest()


def observe(agent, name, event):
    if event.get("agent_id") or event.get("parent_tool_use_id"):
        return
    if name in ("SessionStart", "SessionEnd"):
        agent.__dict__.pop("_timer_calls", None)
        agent.__dict__.pop("_timer_tick", None)
        if event.get("source") != "compact":
            agent.__dict__.pop("_owner_timers", None)
        return
    tool = event.get("tool_name")
    if tool not in ("CronCreate", "ScheduleWakeup", "CronDelete") or event.get("_agentj_main_hook") is not True:
        return
    args = event.get("tool_input")
    call = native_owner_launch._call(agent, event)
    if not call or not isinstance(args, dict):
        return
    key, digest = call
    jobs = agent.__dict__.setdefault("_owner_timers", {})
    if tool == "CronDelete":
        if isinstance(tid := args.get("id"), str):
            jobs.pop(tid, None)
        return
    pending = agent.__dict__.setdefault("_timer_calls", {})
    clean = not (trust_taint.tainted(agent) or agent.peer_low or agent.untrusted_foreign)
    if name == "PreToolUse":
        from .approval_review import snapshot
        owner = native_owner_launch.capture(agent, snapshot(agent.host)) if clean else None
        pending[key] = (digest, agent.turn_gen, owner)
        while len(pending) > 32:
            pending.pop(next(iter(pending)))
        return
    if name not in ("PostToolUse", "PostToolUseFailure"):
        return
    receipt = event.get("tool_response")
    before = pending.pop(key, None)
    if not isinstance(receipt, dict):
        return
    tid = receipt.get("id") or receipt.get("jobId") or receipt.get("taskId")
    if not isinstance(tid, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", tid):
        return
    jobs.pop(tid, None)
    prompt = _digest(args.get("prompt"))
    if (name != "PostToolUse" or not clean or not before or before[:2] != (digest, agent.turn_gen)
            or not before[2] or not before[2].live(agent) or not prompt or agent.cur_send is not before[2].send
            or receipt.get("is_error") or receipt.get("error") or receipt.get("success") is False
            or receipt.get("interrupted") or args.get("noop")):
        return
    jobs[tid] = (before[2], prompt, tool == "CronCreate" and args.get("recurring", True) is True)
    while len(jobs) > 64:
        jobs.pop(next(iter(jobs)))


def tick(agent, item, text):
    tid = item.get("scheduledTaskId")
    prompt = item.get("promptId")
    if (not isinstance(tid, str) or not isinstance(prompt, str) or not prompt
            or item.get("sessionId") != (agent.session or {}).get("sessionId")
            or item.get("turnOrigin") != "scheduled" or item.get("isMeta") is not True
            or item.get("origin") not in (None, {"kind": "scheduled"})
            or item.get("message", {}).get("content") not in (text, [{"type": "text", "text": text}])
            or any(item.get(k) for k in
                 ("synthetic", "ignored", "isSidechain", "isCompactSummary", "agentId", "parentToolUseID"))
            or agent.cur_send is not None or agent.phone_turn or agent.untrusted()
            or agent.untrusted_foreign or agent.peer_low or trust_taint.tainted(agent)):
        return False
    jobs = agent.__dict__.get("_owner_timers", {})
    job = jobs.get(tid)
    if not job or job[1] != _digest(text) or not job[0].live(agent):
        return False
    if not job[2]:
        jobs.pop(tid)
    agent._timer_tick = (agent.turn_gen + 1, prompt, job[0], tid if job[2] else None)
    return True


_READ = contextvars.ContextVar("owner_timer_read", default=None)
_DRIVE = {"mcp__" + server + "__list_files" for server in ("claude_ai_Google_Drive", "google_drive", "google-drive")}
_MAIL = {"mcp__" + server + "__" + action for server in ("claude_ai_Gmail", "gmail")
         for action in ("search_threads", "search_messages")}


def _connector(tool, args):
    if not isinstance(tool, str) or not isinstance(args, dict):
        return False
    fields = {"query", "q", "page_token", "pageToken", "max_results", "maxResults", "pageSize", "page_size"}
    if tool in _DRIVE:
        fields.update(("folder_id", "folderId", "order_by", "orderBy", "fields"))
    elif tool not in _MAIL:
        return False
    return set(args) <= fields and all(isinstance(v, str) or type(v) is int for v in args.values())


def live(agent, tick):
    return (tick is not None and tick is getattr(agent, "_timer_tick", None)
            and (agent.turn_gen, agent.turn_prompt_id) == tick[:2] and not agent.turn_closed
            and agent.cur_send is None and not agent.phone_turn and not agent.peer_low
            and not agent.untrusted_foreign and not trust_taint.tainted(agent)
            and provenance.unattended_turn(agent) == "system" and tick[2].live(agent)
            and (not tick[3] or agent._owner_timers.get(tick[3], (None,))[0] is tick[2]))


@contextlib.contextmanager
def request(agent, event):
    tick = getattr(agent, "_timer_tick", None)
    if (tick and isinstance(event, dict) and event.get("hook_event_name") == "PermissionRequest"
            and event.get("session_id") == (agent.session or {}).get("sessionId")
            and event.get("prompt_id") == tick[1] and not event.get("agent_id")
            and not event.get("parent_tool_use_id") and event.get("_agentj_timer_hook") is True
            and _connector(event.get("tool_name"), event.get("tool_input"))
            and live(agent, tick)):
        token = _READ.set((tick, event["tool_name"], event["tool_input"]))
        try:
            yield tick
        finally:
            _READ.reset(token)
    else:
        yield


def read(agent, tool, args):
    value = _READ.get()
    if value and value[1:] == (tool, args) and live(agent, value[0]):
        return value[0]
