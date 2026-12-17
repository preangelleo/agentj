"""Bind a shared Claude secret request to its native main Bash result during child overlap or reattachment."""
import argparse
import asyncio
import copy
import os
import secrets
import shlex
import sys
import time

from . import approval_material, provenance


def concurrent(agent):
    """In-process child calls can have the same kernel ancestry as the main Claude's calls."""
    from .shared import SharedClaudeAgent

    if not isinstance(agent, SharedClaudeAgent):
        return False
    if provenance.normalize(getattr(agent.cur_send, "source", None)) != provenance.phone():
        return False
    return bool(agent._foreground_open() or agent.sub_pending or agent.bg_nested
                or any(kind != "shell" for kind in agent.bg_live.values()))


def _parse(event):
    if event.get("tool_name") != "Bash":
        return None
    inp, cwd = event.get("tool_input"), event.get("cwd")
    if (not isinstance(inp, dict) or not isinstance(cwd, str) or not os.path.isabs(cwd)
            or inp.get("run_in_background") not in (None, False)):
        return None
    command = inp.get("command")
    if not isinstance(command, str) or not command.strip().startswith("agentj secret ") or len(command) > 8192:
        return None
    from . import elevate, static_shell

    statements = static_shell._statements(command)
    if not statements or len(statements) != 1 or statements[0][1] or any(w[3] for w in statements[0][0]):
        return None
    try:
        words = shlex.split(command)
        if words[:3] != ["agentj", "secret", "request"]:
            return None
        parser = argparse.ArgumentParser(add_help=False, exit_on_error=False)
        elevate.add_secret_parser(parser.add_subparsers(dest="cmd"))
        args, unknown = parser.parse_known_args(words[1:])
        if unknown or args.id is not None or args.command:
            return None
        return elevate.secret_request_payload(args, cwd)
    except (ValueError, argparse.ArgumentError, SystemExit):
        return None


def _body(req):
    return {k: v for k, v in req.items() if k not in ("early", "wait")}


def _reattached(agent, call):
    """Only a pre-existing harness awaiting its first Stop. Never mark its inventory clean."""
    from . import application_ingress
    from .core.process_evidence import row, start_matches

    host, stamp = agent.host, call["started"]
    pid, token = call["generation"]
    if (agent.bg_known is not None or agent.bg_clean or agent.bg_parent or agent._foreground_open() or agent.peer_low
            or host.__dict__.get("_turn_started") is not call["turn_stamp"]
            or not agent._empty_background_inventory() or not approval_material._secret_turn(agent, call["send"])
            or approval_material.snapshot(host, call["origin"]) is not None
            or call["att"].send is not call["send"] or call["att"].session_id != agent.session.get("sessionId")):
        return False
    anchor = row(pid)
    floor = host.__dict__.get("_nonowner_floor")
    if floor is None:  # The first PreToolUse can precede the first CLI request that sets this floor.
        me = row(os.getpid())
        if not me:
            return False
        floor = me[1]
    margin = application_ingress.SPAN_MARGIN
    return (start_matches(token, anchor) and anchor[1] < floor and stamp >= floor + margin
            and not any(end is None or end + margin >= stamp for _, end in host.__dict__.get("_nonowner_spans", ())))


def _live(agent, row):
    host = agent.host
    att = agent.native_request
    send = agent.cur_send
    return (host.agent is agent and agent.session is row["session"] and agent._generation() == row["generation"]
            and agent.hook_token == row["hook_token"] and agent.turn_gen == row["turn_gen"]
            and send is row["send"] and att is row["att"]
            and att.consumed and att.attested_prompt == agent.turn_prompt_id == row["prompt"]
            and agent.phone_turn and agent.phone_seen and not agent.untrusted()
            and provenance.normalize(agent.native_source) == provenance.phone()
            and provenance.normalize(send.source) == provenance.phone()
            and type(send.turn) is int and send.turn == host.cur_turn
            and approval_material._turn_began(host, send) is not None
            and getattr(send, "phone_binding", None) is not None and approval_material.feedback_pairing_live(host, send)
            and send.state not in ("cancelled", "failed") and not host.stopped() and not host.stopping.is_set()
            and str(host.hist.epoch) == str(row["origin"].get("session"))
            and row["origin"].get("message_id") == send.turn
            and row["origin"] == getattr(send, "approval_origin", None) == host.__dict__.get("_approval_origins", {}).get(send.turn)
            and row["origin"].get("channel") == "phone" and row["origin"].get("verified") is True
            and not row["origin"].get("suspicious") and time.monotonic() < row["expires"]
            and (not row["reattached"] or _reattached(agent, row)))


async def observe(agent, event, answer):
    """Called only for the served harness's authenticated direct hook after its regular guards."""
    if (event.get("agent_id") or event.get("parent_tool_use_id") or event.get("agent_type") or event.get("isSidechain")
            or event.get("session_id") != (agent.session or {}).get("sessionId")):
        return
    name, call = event.get("hook_event_name"), event.get("tool_use_id")
    if not isinstance(call, str) or not 1 <= len(call) <= 256:
        return
    scope = agent.__dict__.get("_secret_request_calls")
    if scope is None or scope[0] is not agent.cur_send or scope[1] != agent.turn_gen:
        scope = agent._secret_request_calls = (agent.cur_send, agent.turn_gen, {})
    calls = scope[2]
    if name in ("PostToolUse", "PostToolUseFailure"):
        row = calls.get(call)
        if row and not row.get("settled"):
            row["settled"] = True
            if name == "PostToolUse":
                await _complete(agent, event, row)
        return
    if (name != "PreToolUse" or call in calls or len(calls) >= 64
            or (answer.get("hookSpecificOutput") or {}).get("permissionDecision") == "deny"):
        return
    reattached = not concurrent(agent)
    if reattached and (agent.bg_known is not None or agent.native_request is None):
        return
    req = _parse(event)
    if req is None or agent.native_request is None:
        return
    if not agent.native_request.consumed and agent.transcript is not None:
        agent.read_transcript()  # a just-delivered web prompt may not have reached the watcher yet
    send, att = agent.cur_send, agent.native_request
    origin, prompt = getattr(send, "approval_origin", None), event.get("prompt_id")
    if not isinstance(origin, dict) or not isinstance(prompt, str) or not prompt:
        return
    from .core.process_evidence import now

    row = {"reattached": reattached, "request": _body(req), "input": copy.deepcopy(event["tool_input"]),
           "send": send, "att": att, "session": agent.session, "generation": agent._generation(),
           "hook_token": agent.hook_token, "turn_gen": agent.turn_gen, "origin": copy.deepcopy(origin), "prompt": prompt,
           "started": now(), "expires": time.monotonic() + 120}
    if reattached:
        row["turn_stamp"] = agent.host.__dict__.get("_turn_started")
    if _live(agent, row):
        # Transcript readback above can establish the native prompt generation.
        if scope[1] != agent.turn_gen:
            scope = agent._secret_request_calls = (agent.cur_send, agent.turn_gen, {})
        scope[2][call] = row


def _fresh_descendant(peer, root, token, started, *, reattached_host=None):
    from . import application_ingress
    from .core.process_evidence import row, start_matches

    pinned, chain = row(root), {}
    if not start_matches(token, pinned):
        return False
    # macOS exposes an exact kernel birth timestamp through darwin_row, and
    # Linux records in ticks. Compare at the kernel's available resolution.
    if sys.platform.startswith("linux"):
        hz = os.sysconf("SC_CLK_TCK")
        started = int(started * hz) / hz
    if reattached_host is not None:
        began = approval_material._turn_began(reattached_host, reattached_host.agent.cur_send)
        if began is None:
            return False
        started = max(started, began)
    current = peer
    while type(current) is int and current > 1 and current != root and current not in chain and len(chain) < 64:
        record = row(current)
        if not record or record[1] < started:
            return False
        if reattached_host is not None and application_ingress._guest_born(reattached_host, record[1]):
            return False
        chain[current] = record
        current = record[0]
    return (current == root and bool(chain) and row(root) == pinned
            and all(row(pid) == value for pid, value in chain.items()))


def receipt(host, req, peer):
    """A CLI reply is only a receipt. It has no authority to open a card."""
    agent = host.agent
    scope = getattr(agent, "_secret_request_calls", None)
    if not scope or scope[0] is not agent.cur_send or scope[1] != agent.turn_gen:
        return None
    body = _body(req)
    matches = [row for row in scope[2].values()
               if not row.get("settled") and row["request"] == body and _live(agent, row)]
    if len(matches) != 1:
        return None
    row = matches[0]
    pid, start = row["generation"]
    if (row.get("receipt") or not _fresh_descendant(peer, pid, start, row["started"],
                reattached_host=host if row["reattached"] else None) or not _live(agent, row)):
        return None
    row["receipt"] = {"result": "native_pending", "ticket": secrets.token_hex(16)}
    return row["receipt"]


async def _complete(agent, event, row):
    from .owner_broker import _contains

    response = event.get("tool_response")
    if (not row.get("receipt") or not _live(agent, row) or event.get("tool_name") != "Bash"
            or event.get("tool_input") != row["input"] or event.get("cwd") != row["request"]["cwd"]
            or event.get("prompt_id", row["prompt"]) != row["prompt"] or not isinstance(response, dict)
            or response.get("is_error") or response.get("interrupted")
            or response.get("exitCode", response.get("exit_code", 0)) != 0
            or not _contains(response, row["receipt"])):
        return
    elevator = agent.host.elevate
    published = asyncio.get_running_loop().create_future()
    task = asyncio.create_task(elevator.native_secret_request(
        row["request"], agent, row["origin"], lambda: _live(agent, row), published))
    elevator.bg.add(task)
    task.add_done_callback(elevator.bg.discard)
    try:
        done, _ = await asyncio.wait((task, published), timeout=8, return_when=asyncio.FIRST_COMPLETED)
        if task in done:
            await task
        if not done:
            agent.host.st.log("secret_source_refused", code="native_main_call", outcome="publish_timeout", status="source_changed")
    finally:
        if not published.done() and not task.done():
            task.cancel()
        if not published.done():
            published.cancel()
