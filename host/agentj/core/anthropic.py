"""Anthropic Messages wire codec for the native Harness (P431 C1; AGENTJ-CORE-SPEC 2.2 `core/llm`, Pi `anthropic.ts`).

Raw HTTP, standard library only (the spec rules out SDKs and new dependencies). Our session messages (OpenAI-shaped:
user / assistant + tool_calls / tool) become Messages content blocks: tool results are `tool_result` blocks of the next
user message, several in one message; tool calls are `tool_use` blocks with a parsed object input.

Replay: the assistant's content blocks — thinking with its signature, redacted thinking, text, tool_use — are kept in the
session as `_anthropic_blocks`, bound to the exact provider/model in `_anthropic_model`, and sent back unchanged only to that
model (thinking must accompany its tool_use; another model gets ordinary text + tool_use). Hosted / server tools are never
offered; any block type we did not ask for fails the reply closed, like a truncated stream or a tool_use cut by max_tokens.

0.30.73: thinking is tied to system, tools and every earlier message; what follows a change is removed (session.py).
0.30.84: Fable/Mythos 5.2 too (preserved thinking: earlier turns' blocks go back verbatim); no per-model blanket drop.
"""
from __future__ import annotations

import json
from hashlib import sha256

VERSION = "2023-06-01"
MAX_OUTPUT = 32000
KEEP = {"text": ("type", "text"), "tool_use": ("type", "id", "name", "input"),
        "thinking": ("type", "thinking", "signature"), "redacted_thinking": ("type", "data")}
THINKING = ("thinking", "redacted_thinking")
BOUND_MODELS = ("claude-fable-5-2", "claude-mythos-5-2")


def headers(preset, key: str, ua: str) -> dict:
    h = {"Content-Type": "application/json", "User-Agent": ua, "anthropic-version": VERSION}
    if preset.auth == "bearer":
        h["Authorization"] = "Bearer " + key
    else:
        h["x-api-key"] = key
    return h


def _args(text) -> dict:
    try:
        v = json.loads(text or "{}")
    except (ValueError, RecursionError):
        return {}
    return v if isinstance(v, dict) else {}


def thinking(block) -> bool:
    return isinstance(block, dict) and block.get("type") in THINKING


def thinking_count(msg: dict) -> int:
    blocks = msg.get("_anthropic_blocks")
    return sum(map(thinking, blocks)) if isinstance(blocks, list) else 0


def unthink(msgs: list[dict], start: int = 0, keep: int = 0) -> int:
    """Remove stored thinking from start onward, keeping its first `keep` blocks in the starting message."""
    n = 0
    for m in msgs[max(0, start):]:
        blocks = m.get("_anthropic_blocks")
        if isinstance(blocks, list):            # anything else is a damaged session file: left as it is
            remaining, seen = [], 0
            for block in blocks:
                if thinking(block):
                    seen += 1
                    if seen > keep:
                        continue
                remaining.append(block)
            n += len(blocks) - len(remaining)
            m["_anthropic_blocks"] = remaining
            if isinstance(m.get("_anthropic_prefixes"), list):
                m["_anthropic_prefixes"] = m["_anthropic_prefixes"][:keep]
        keep = 0
    return n


def messages(msgs: list[dict], preset, drop_thinking: bool = False) -> tuple[str, list[dict]]:
    """(system text, Messages-API messages). Consecutive same-role turns are merged; the first turn is a user turn."""
    system, out = [], []

    def push(role, blocks):
        if not blocks:
            return
        if out and out[-1]["role"] == role:
            out[-1]["content"].extend(blocks)
        else:
            out.append({"role": role, "content": list(blocks)})
    for m in msgs:
        role, content = m.get("role"), m.get("content")
        if role in ("system", "developer"):
            if content:
                system.append(str(content))
        elif role == "user":
            if content:
                push("user", [{"type": "text", "text": str(content)}])
        elif role == "tool":
            push("user", [{"type": "tool_result", "tool_use_id": str(m.get("tool_call_id")),
                           "content": str(content or "(no output)")}])
        elif role == "assistant":
            stored = m.get("_anthropic_blocks")
            if stored and m.get("_anthropic_model") == preset.name:
                blocks = [dict(b) for b in stored
                          if not (drop_thinking and thinking(b))]
            else:
                blocks = [{"type": "text", "text": str(content)}] if content else []
                for c in m.get("tool_calls") or []:
                    blocks.append({"type": "tool_use", "id": c["id"], "name": c["function"]["name"],
                                   "input": _args(c["function"].get("arguments"))})
            push("assistant", blocks or [{"type": "text", "text": "…"}])
    if not out or out[0]["role"] != "user":
        out.insert(0, {"role": "user", "content": [{"type": "text", "text": "(conversation continues)"}]})
    return "\n\n".join(system), out


def request(preset, msgs, tools, max_tokens, stream: bool, no_tools: bool = False) -> dict:
    system, wire = messages(msgs, preset)
    body = {"model": preset.model, "max_tokens": int(max_tokens or preset.max_output or MAX_OUTPUT), "messages": wire}
    if system:
        body["system"] = [{"type": "text", "text": system, **({"cache_control": {"type": "ephemeral"}} if preset.cache else {})}]
    if tools:
        body["tools"] = [{"name": t["function"]["name"], "description": t["function"].get("description", ""),
                          "input_schema": t["function"].get("parameters") or {"type": "object", "properties": {}}}
                         for t in tools]
        if preset.cache:
            body["tools"][-1]["cache_control"] = {"type": "ephemeral"}
        if no_tools:                    # `tools` is in the prefix of every thinking block: kept, switched off
            body["tool_choice"] = {"type": "none"}
    if stream:
        body["stream"] = True
    return body


def _canonical(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def _uncached(block: dict) -> dict:
    return {k: v for k, v in block.items() if k != "cache_control"}


class _Prefix:
    """Fingerprint the content Claude compares, followed in wire order. Signatures stay opaque."""

    def __init__(self, body):
        context = [[_uncached(b) for b in body.get(field, [])] for field in ("system", "tools")]
        self.content = sha256(_canonical(context))
        self.previous = None

    def advance(self, role, block):
        if thinking(block):
            stamp = [self.content.hexdigest(), self.previous]
            self.previous = sha256(_canonical(_uncached(block))).hexdigest()
            return stamp
        self.content.update(b"\n" + _canonical([role, _uncached(block)]))
        return None


def _stored_prefixes(msgs, preset):
    for i, msg in enumerate(msgs):
        if msg.get("role") == "assistant" and msg.get("_anthropic_model") == preset.name:
            stamps = msg.get("_anthropic_prefixes")
            for j in range(thinking_count(msg)):
                stamp = stamps[j] if isinstance(stamps, list) and j < len(stamps) else None
                yield i, j, stamp


def _scan_prefix(body, sources):
    prefix = _Prefix(body)
    unknown = None
    for msg in body["messages"]:
        for block in msg["content"]:
            actual = prefix.advance(msg["role"], block)
            if actual is None or sources is None:
                continue
            i, j, expected = next(sources)
            if not isinstance(expected, list) or len(expected) != 2:
                if unknown is None:
                    unknown = (i, j)
            elif expected[0] != actual[0] or (actual[1] is not None and expected[1] != actual[1]):
                # Keep an unbroken run. Legacy blocks without provenance may also follow the changed prefix.
                return prefix, unknown or (i, j)
            else:
                unknown = None             # a matching stamp confirms the content of the preceding prefix
    return prefix, None


def prepare(preset, msgs, tools, max_tokens, stream, no_tools):
    """Build the actual request and remove a stale thinking suffix before it leaves the host."""
    body = request(preset, msgs, tools, max_tokens, stream, no_tools)
    if preset.model not in BOUND_MODELS:
        return body, None
    prefix, cut = _scan_prefix(body, _stored_prefixes(msgs, preset))
    if cut is not None:
        unthink(msgs, *cut)
        body = request(preset, msgs, tools, max_tokens, stream, no_tools)
        prefix, _ = _scan_prefix(body, None)
    return body, prefix


def bind_result(result: dict, prefix: _Prefix | None) -> dict:
    if prefix is not None:
        stamps = [stamp for block in result["anthropic_blocks"] if (stamp := prefix.advance("assistant", block))]
        if stamps:
            result["anthropic_prefixes"] = stamps
    return result


def _usage(u: dict) -> tuple[int, int]:
    n = [u.get(k, 0) or 0 for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens", "output_tokens")]
    if not all(type(x) is int and x >= 0 for x in n):
        raise ValueError("usage")
    return n[0] + n[1] + n[2], n[3]


def _result(blocks: list[dict], stop, usage: tuple[int, int], preset) -> dict:
    """Content blocks → the normalized step; fail closed on anything we cannot replay or did not offer."""
    from .llm import LLMError
    text, calls, kept, ids = [], [], [], set()
    for b in blocks:
        t = b.get("type")
        if t not in KEEP:
            raise LLMError("bad_reply", 200, f"unsupported content block {str(t)[:30]}")
        if t == "text":
            if not isinstance(b.get("text"), str):
                raise LLMError("bad_reply", 200, "text block")
            text.append(b["text"])
        elif t == "tool_use":
            if not (isinstance(b.get("id"), str) and b["id"] and isinstance(b.get("name"), str) and b["name"]) \
                    or not isinstance(b.get("input"), dict) or b["id"] in ids:
                raise LLMError("bad_reply", 200, "tool_use block")
            ids.add(b["id"])
            calls.append({"id": b["id"], "name": b["name"], "arguments": json.dumps(b["input"], ensure_ascii=False)})
        elif t == "thinking" and not (isinstance(b.get("thinking"), str) and isinstance(b.get("signature", ""), str)):
            raise LLMError("bad_reply", 200, "thinking block")
        elif t == "redacted_thinking" and not isinstance(b.get("data"), str):
            raise LLMError("bad_reply", 200, "redacted thinking block")
        kept.append({k: b[k] for k in KEEP[t] if k in b})
    if calls and stop == "max_tokens":
        raise LLMError("bad_reply", 200, "a tool call was cut by the output limit")
    if stop == "refusal" and not text:
        text.append("(the model declined this request)")
    return {"text": "".join(text), "tool_calls": calls, "finish": stop, "reasoning": None, "model": preset.name,
            "usage": {"input": usage[0], "output": usage[1]}, "anthropic_blocks": kept}


def parse(data, preset) -> dict:
    """A non-streamed Messages reply."""
    from .llm import LLMError
    try:
        if not isinstance(data, dict) or data.get("type") != "message" or not isinstance(data.get("content"), list):
            raise ValueError("not a message")
        return _result(data["content"], data.get("stop_reason"), _usage(data.get("usage") or {}), preset)
    except (KeyError, TypeError, ValueError, AttributeError):
        raise LLMError("bad_reply", 200, "invalid Messages reply") from None


def parse_stream(events, preset, on_delta=None) -> dict:
    """message_start · content_block_start/delta/stop · message_delta · message_stop (ping ignored, error raised)."""
    from .llm import LLMError, _err_kind
    blocks: dict[int, dict] = {}
    closed: set[int] = set()
    inp, out, stop, done = 0, 0, None, False
    try:
        for _, data in events:
            d = json.loads(data)
            t = d.get("type") if isinstance(d, dict) else None
            if t == "message_start":
                inp, out = _usage((d.get("message") or {}).get("usage") or {})
            elif t == "content_block_start":
                i, cb = d["index"], dict(d["content_block"])
                if type(i) is not int or i in blocks:
                    raise ValueError("index")
                if cb.get("type") == "tool_use":
                    cb["_json"] = ""
                    cb["input"] = {}
                blocks[i] = cb
            elif t == "content_block_delta":
                cb, dl = blocks[d["index"]], d["delta"]
                k = dl.get("type")
                if k == "text_delta":
                    cb["text"] = cb.get("text", "") + dl["text"]
                elif k == "input_json_delta":
                    cb["_json"] += dl["partial_json"]
                elif k == "thinking_delta":
                    cb["thinking"] = cb.get("thinking", "") + dl["thinking"]
                elif k == "signature_delta":
                    cb["signature"] = cb.get("signature", "") + dl["signature"]
                elif k != "citations_delta":
                    raise ValueError("delta")
            elif t == "content_block_stop":
                i = d["index"]
                cb = blocks[i]
                if cb.get("type") == "tool_use":
                    v = json.loads(cb.pop("_json") or "{}")
                    if not isinstance(v, dict):
                        raise ValueError("tool input")
                    cb["input"] = v
                closed.add(i)
            elif t == "message_delta":
                stop = (d.get("delta") or {}).get("stop_reason") or stop
                u = d.get("usage") or {}
                if "output_tokens" in u:
                    out = _usage({"output_tokens": u["output_tokens"]})[1]
                if any(k in u for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")):
                    inp = _usage({k: u.get(k, 0) for k in ("input_tokens", "cache_read_input_tokens",
                                                           "cache_creation_input_tokens")})[0] or inp
            elif t == "message_stop":
                done = True
                break
            elif t == "error":
                raise LLMError(_err_kind(d.get("error")), 200, json.dumps(d.get("error"))[:300])
            elif t != "ping":
                raise ValueError("event")
            if on_delta:
                on_delta()
    except (KeyError, TypeError, ValueError, AttributeError, RecursionError):
        raise LLMError("bad_reply", 200, "invalid Messages stream") from None
    if not done:
        raise LLMError("bad_reply", 200, "stream ended before message_stop")
    if set(blocks) != closed:
        raise LLMError("bad_reply", 200, "a content block was not finished")
    return _result([blocks[i] for i in sorted(blocks)], stop, (inp, out), preset)
