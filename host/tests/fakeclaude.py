"""Stand-in for `claude -p --input-format stream-json --output-format stream-json` in tests (no tokens, deterministic).

Like Claude Code it starts the MCP server named in --mcp-config (our real permtool, with the inherited environment) and
asks it via `tools/call` before running a "tool". Behaviour per user message:
  RUN: <shell command>   → permission request for Bash {command}; allow → run it in the cwd; reply with the outcome
  RUNSEQ: a ;; b ;; @sleep N ;; c  → the same for several commands, one after the other, in ONE turn (batch approval)
Like Claude Code, every call first goes through the PreToolUse hooks from --settings (the danger list): "ask" → the
permission tool even when an allow rule matches; "deny" / exit 2 → denied; "allow" → runs. Then the allow rules of
FAKE_CLAUDE_USER_SETTINGS (a settings.json path: permissions.allow, e.g. "Bash(rm:*)") — a match runs without asking.
  ASK: <json questions>  → AskUserQuestion through the permission tool (PROTOCOL §10.7); replies "ANSWERS: <answers>
                           (input kept)" on allow, "DENIED: <message>" on deny
  SLOW                   → reply after 1.5 s
  HANG                   → 0.26.10 #484: the turn never ends (stdin is not read again, so an interrupt is never seen;
                           only ending the process ends it)
  LONG                   → one 9 000-character reply (the host must split it, never truncate)
  CRASH                  → exit 3 mid-turn (the host restarts with --resume)
  [agentj 定时任务 … (a scheduled task's prompt) → runs its lines RUN: <cmd> / SLEEP: <s> / SAY: <text> in order
  {"type":"control_request"} → a control_response (read only between turns): get_context_usage / get_status / list_models
                           / set_model / interrupt answer like Claude Code 2.1.285; any other subtype → error
  /compact               → status compacting, compact_boundary (21262 → 1344), the kept synthetic message re-sent (the
                           replay serve must not push), result local_command "compact"
  /cost                  → a synthetic "Total cost: $0.0123 …" + result local_command "cost"
  /fake-skill            → "SKILL fake-skill ran" (a skill named in init.skills)
  FAKE_CLAUDE_SCRIPT     (optional env: a JSON file {"<message>": {"sleep": s, "reply": "<text>"}}) → that reply after that
                           sleep, for a message listed there (screenshots that need a real-looking answer); 0385 keys:
                           "__log_inputs__": true logs {"input": <text>} per user message, "__ctl_delay__": s delays the
                           get_context_usage answer
  AUTOCOMPACT            → Claude Code's own compaction inside the turn (compact_boundary trigger auto), "ECHO: AUTOCOMPACT"
  SAYSEQ: a ;; b         → one assistant text message per piece (P351)
  anything else          → "ECHO: <text>"
Every turn ends with a rate_limit_event before its result (what /usage shows).
FAKE_CLAUDE_LOG (optional): append one JSON line per start with argv, so tests can assert the flags.
"""
import json
import os
import subprocess
import sys
import time
import uuid


def arg(name):
    a = sys.argv
    return a[a.index(name) + 1] if name in a else None


def out(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


log = os.environ.get("FAKE_CLAUDE_LOG")
if log:
    with open(log, "a") as f:
        f.write(json.dumps({"argv": sys.argv[1:], "cwd": os.getcwd()}) + "\n")

mcp = json.loads(arg("--mcp-config"))["mcpServers"]["agentj"]
perm = subprocess.Popen([mcp["command"], *mcp["args"]], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
rid = 0


def rpc(method, params):
    global rid
    rid += 1
    perm.stdin.write(json.dumps({"jsonrpc": "2.0", "id": rid, "method": method, "params": params}) + "\n")
    perm.stdin.flush()
    while True:
        m = json.loads(perm.stdout.readline())
        if m.get("id") == rid:
            return m["result"]


rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "fake", "version": "0"}})
settings = json.loads(arg("--settings") or "{}")
HOOKS = [h["command"] for m in (settings.get("hooks") or {}).get("PreToolUse", []) for h in m.get("hooks", [])
         if h.get("type") == "command"]
ALLOW, DENY = [], []
if os.environ.get("FAKE_CLAUDE_USER_SETTINGS"):
    with open(os.environ["FAKE_CLAUDE_USER_SETTINGS"]) as f:
        _perms = (json.load(f).get("permissions") or {})
        ALLOW = _perms.get("allow") or []
        DENY = _perms.get("deny") or []


def _bash_rule_matches(rules, cmd):
    for r in rules:
        m = __import__("re").fullmatch(r"Bash\((.*)\)", r)
        if not m:
            continue
        pat = m.group(1)
        if pat.endswith(":*") and (cmd == pat[:-2] or cmd.startswith(pat[:-2] + " ")):
            return True
        if pat == cmd:
            return True
    return False


def denied_by_rule(cmd):
    rules = list(DENY)
    for name in ("settings.json", "settings.local.json"):
        p = os.path.join(os.getcwd(), ".claude", name)
        if os.path.isfile(p):
            try:
                with open(p) as f:
                    rules.extend((json.load(f).get("permissions") or {}).get("deny") or [])
            except Exception:
                pass
    return _bash_rule_matches(rules, cmd)


def allowed_by_rule(cmd):
    return _bash_rule_matches(ALLOW, cmd)


def hook_decision(tool, inp):
    for c in HOOKS:
        p = subprocess.run(c, shell=True, input=json.dumps({"hook_event_name": "PreToolUse", "tool_name": tool,
                                                           "tool_input": inp, "permission_mode": "default", "cwd": os.getcwd()}),
                           capture_output=True, text=True)
        if p.returncode == 2:
            return "deny", p.stderr.strip()
        if p.returncode == 0 and p.stdout.strip():
            d = json.loads(p.stdout).get("hookSpecificOutput", {}).get("permissionDecision")
            if d in ("ask", "deny", "allow"):
                return d, ""
    return None, ""


def run_one(cmd):
    """One Bash tool call as Claude Code would make it; returns the line the fake agent says."""
    tu = "toolu_" + uuid.uuid4().hex[:12]
    out({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": tu, "name": "Bash", "input": {"command": cmd}}]}})
    if denied_by_rule(cmd):
        return f"被 harness 拒绝（permissions.deny）：{cmd}"
    d, err = hook_decision("Bash", {"command": cmd})
    if d == "deny":
        return f"被 hook 拒绝：{err or cmd}"
    if d == "allow" or (d is None and allowed_by_rule(cmd)):
        r = subprocess.run(cmd, shell=True, capture_output=True, text=True)
        return f"已执行（未询问，退出码 {r.returncode}）：{cmd}"
    res = rpc("tools/call", {"name": "approve", "arguments": {"tool_name": "Bash", "input": {"command": cmd}, "tool_use_id": tu}})
    ans = json.loads(res["content"][0]["text"])
    if ans["behavior"] == "allow":
        r = subprocess.run(ans["updatedInput"]["command"], shell=True, capture_output=True, text=True)
        if os.environ.get("FAKE_CLAUDE_TOOL_RESULTS") == "1":
            out({"type":"user", "message":{"content":[{"type":"tool_result", "tool_use_id":tu,
                "is_error":r.returncode != 0, "content":r.stdout+r.stderr}]}})
        return f"已执行（退出码 {r.returncode}）：{cmd}"
    return f"被拒绝：{ans['message']}"
# P57 (F24): the host's compaction preparation and host notes, as a cooperative Agent would treat them.
#   "[agentj:compact-prepare]" + a `<…/.agentj/handover/<key>.md>` path → writes that file (unless FAKE_NO_HANDOVER=1;
#   FAKE_PREP_SLEEP=s first → a preparation that times out) and replies "交接写好了"; lines starting 「（Agent J：」 /
#   "(Agent J: " (the handover note / the context reminder) are logged as {"host_note": …} and taken off, so the rest of
#   the message behaves as before; FAKE_CTX_USED = the context the next turn reports (compaction drops it).
def p57_prepare(text):
    import re as _re
    m = _re.search(r"`([^`]*(?:\.agentj/handover|agentj/handoff)/[^`]+\.md)`", text)   # P289: + switch.md (shared: ~/…)
    if os.environ.get("FAKE_PREP_SLEEP"):
        # Native Claude consumes control requests during a turn. A blocking fixture sleep
        # made preparation timeout/restart race against an unresponsive fake process.
        import select
        until = time.monotonic() + float(os.environ["FAKE_PREP_SLEEP"])
        while (remaining := until - time.monotonic()) > 0:
            readable, _, _ = select.select([sys.stdin], [], [], remaining)
            if not readable:
                break
            request = json.loads(sys.stdin.readline())
            if request.get("type") != "control_request":
                raise RuntimeError("unexpected user input during fixture preparation")
            control(request)
            if request.get("request", {}).get("subtype") == "interrupt":
                return None                      # interrupted work cannot write a handover
    if m and os.environ.get("FAKE_NO_HANDOVER") != "1":
        with open(os.path.expanduser(m.group(1)), "w") as f:
            f.write("# Handover\n- goal: the user's words\n- done / in progress / next\n- decisions\n- paths\n- open questions\n")
        return "交接写好了"
    return "没写交接"


def p57_notes(text, logf):
    keep = []
    for ln in text.split("\n"):
        if ln.startswith(("（Agent J：", "(Agent J: ")):
            logf(ln)
        else:
            keep.append(ln)
    return "\n".join(keep).strip("\n")


sid = arg("--resume") or str(uuid.uuid4())
MODEL = [arg("--model") or "claude-fake-1"]


def init():
    out({"type": "system", "subtype": "init", "session_id": sid, "tools": ["Bash"], "permissionMode": "default",
         "model": MODEL[0], "claude_code_version": "2.1.285-fake", "skills": ["fake-skill"],
         "slash_commands": ["fake-skill", "clear", "compact", "context", "model", "config", "usage"]})


init()


def say(text):
    out({"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": text}]}, "session_id": sid})


def control(ev):
    req = ev.get("request") or {}
    st = req.get("subtype")
    if log:
        with open(log, "a") as f:
            f.write(json.dumps({"control": st}) + "\n")
    r = {"subtype": "success", "request_id": ev.get("request_id")}
    if st == "get_context_usage":
        if SCRIPT.get("__ctl_delay__"):          # 0385: the context reading takes a while (a busy Claude Code)
            time.sleep(float(SCRIPT["__ctl_delay__"]))
        r["response"] = {"categories": [{"name": "System prompt", "tokens": 6396, "kind": "used"},
                                        {"name": "Messages", "tokens": 2648, "kind": "used"},
                                        {"name": "Free space", "tokens": 179239, "kind": "free"}],
                         "totalTokens": CTX[0], "maxTokens": 200000, "percentage": round(CTX[0] / 2000)}
    elif st == "get_status":
        r["response"] = {"sections": [{"title": "Session", "rows": [
            {"label": "Version", "value": "2.1.285-fake"}, {"label": "Session ID", "value": sid},
            {"label": "Peer address", "value": "uds:/run/user/0/cc.sock"}, {"label": "cwd", "value": os.getcwd()},
            {"label": "Auth token", "value": "CLAUDE_CODE_OAUTH_TOKEN"}]},
            {"title": "Environment", "rows": [{"label": "Model", "value": MODEL[0]}]}]}
    elif st == "list_models":
        r["response"] = {"models": [{"value": "default", "resolvedModel": "claude-fake-1", "displayName": "Default"},
                                    {"value": "haiku", "resolvedModel": "claude-fake-haiku", "displayName": "Haiku"}]}
    elif st == "set_model":
        MODEL[0] = req.get("model")
    elif st == "interrupt":
        r["response"] = {"still_queued": []}
    else:
        r = {"subtype": "error", "request_id": ev.get("request_id"), "error": f"unsupported {st}"}
    out({"type": "control_response", "response": r})


def synthetic(text):
    out({"type": "assistant", "message": {"model": "<synthetic>", "role": "assistant", "content": [{"type": "text", "text": text}]},
         "session_id": sid})


last_synth = ["Set model to `Fake` for this session only"]
CTX = [int(os.environ.get("FAKE_CTX_USED") or 20761)]


def note_log(ln):
    if log:
        with open(log, "a") as f:
            f.write(json.dumps({"host_note": ln}, ensure_ascii=False) + "\n")
SCRIPT = json.load(open(os.environ["FAKE_CLAUDE_SCRIPT"])) if os.environ.get("FAKE_CLAUDE_SCRIPT") else {}
for line in sys.stdin:
    ev = json.loads(line)
    if ev.get("type") == "control_request":          # e.g. interrupt (only read between turns: serve ends the process anyway)
        control(ev)
        continue
    text = ev["message"]["content"]
    if log and SCRIPT.get("__log_inputs__") is True:   # 0385: every user message as received, in arrival order
        with open(log, "a") as f:
            f.write(json.dumps({"input": text}, ensure_ascii=False) + "\n")
    init()
    if isinstance(text, str) and ("（Agent J：" in text or "(Agent J: " in text) and not text.startswith("[agentj:"):
        text = p57_notes(text, note_log)
    if isinstance(text, str) and os.environ.get("FAKE_CTX_USED") and text != "/compact":
        CTX[0] = int(os.environ["FAKE_CTX_USED"])
    if text == "/compact":
        if os.environ.get("FAKE_CTX_USED"):
            CTX[0] = 1344
        out({"type": "system", "subtype": "status", "status": "compacting", "session_id": sid})
        time.sleep(0.2)
        out({"type": "system", "subtype": "status", "status": None, "compact_result": "success", "session_id": sid})
        out({"type": "system", "subtype": "compact_boundary", "session_id": sid, "compact_metadata": {
            "trigger": "manual", "pre_tokens": 21262, "post_tokens": 1344, "duration_ms": 1100}})
        synthetic(last_synth[0])                      # Claude Code re-sends the kept synthetic message: not a new reply
        out({"type": "rate_limit_event", "rate_limit_info": {"status": "allowed", "unifiedWindows": {
            "five_hour": {"utilization": 0.45, "resetsAt": int(time.time()) + 18000 if os.environ.get("FAKE_FRESH_WINDOWS") else 1790946000}, "seven_day": {"utilization": 0.47, "resetsAt": int(time.time()) + 604800 if os.environ.get("FAKE_FRESH_WINDOWS") else 1791140400}}}})
        out({"type": "result", "subtype": "success", "is_error": False, "result": "", "local_command": "compact", "session_id": sid})
        continue
    if text == "/cost":
        synthetic("Total cost:            $0.0123\nUsage by model:\n    claude-fake-1:  10 input, 62 output ($0.0123)")
        out({"type": "result", "subtype": "success", "is_error": False, "local_command": "cost", "session_id": sid,
             "result": "Total cost:            $0.0123\nUsage by model:\n    claude-fake-1:  10 input, 62 output ($0.0123)"})
        continue
    if isinstance(text, str) and text.split("\n")[0].strip() == "HANG":     # #484: a turn that never ends
        while True:
            time.sleep(0.2)
    if text.startswith("[agentj 定时任务"):       # a scheduled task run: its RUN.md is a tiny script for this stand-in
        for ln in text.splitlines():
            if ln.startswith("RUN: "):
                say(run_one(ln[5:]))
            elif ln.startswith("SLEEP: "):
                time.sleep(float(ln[7:]))
            elif ln.startswith("SAY: "):
                say(ln[5:])
    elif text.startswith("ASK: "):          # AskUserQuestion through the permission tool, as Claude Code 2.1.285 does (§10.7)
        inp = {"questions": json.loads(text[5:])}
        res = rpc("tools/call", {"name": "approve", "arguments": {"tool_name": "AskUserQuestion", "input": inp,
                                                                  "tool_use_id": "toolu_ask"}})
        ans = json.loads(res["content"][0]["text"])
        if ans["behavior"] == "allow":
            up = ans["updatedInput"]
            kept = {k: v for k, v in up.items() if k != "answers"} == inp
            say("ANSWERS: " + json.dumps(up.get("answers"), ensure_ascii=False, sort_keys=True) + (" (input kept)" if kept else " (INPUT CHANGED)"))
        else:
            say("DENIED: " + ans["message"])
    elif text.startswith("RUN: "):
        say(run_one(text[5:]))
    elif text == "AUTOCOMPACT":                     # 0385: Claude Code compacts by itself inside this turn
        out({"type": "system", "subtype": "status", "status": "compacting", "session_id": sid})
        out({"type": "system", "subtype": "status", "status": None, "compact_result": "success", "session_id": sid})
        out({"type": "system", "subtype": "compact_boundary", "session_id": sid, "compact_metadata": {
            "trigger": "auto", "pre_tokens": 190000, "post_tokens": 9000, "duration_ms": 900}})
        say("ECHO: AUTOCOMPACT")
    elif text.startswith("RUNSEQ: "):
        for step in text[8:].split(" ;; "):
            if step.startswith("@sleep "):
                time.sleep(float(step[7:]))
                continue
            say(run_one(step))
    elif text.startswith(("[agentj:compact-prepare]", "[agentj:switch-handoff]")):
        prepared = p57_prepare(text)
        if prepared is not None:
            say(prepared)
    elif text.startswith("SAYSEQ: "):
        parts = text[8:].split(" ;; ")
        for ln in parts:
            say(ln)
    elif text == "SLOW":
        time.sleep(1.5)
        say("慢回复")
    elif text == "LONG":
        say("长" * 9000)
    elif text == "CRASH":
        sys.exit(3)
    elif text == "/fake-skill":
        say("SKILL fake-skill ran")
    elif text in SCRIPT:
        time.sleep(float(SCRIPT[text].get("sleep") or 0))
        say(SCRIPT[text].get("reply") or "")
    else:
        say(f"ECHO: {text}")
    out({"type": "rate_limit_event", "rate_limit_info": {"status": "allowed", "unifiedWindows": {
        "five_hour": {"utilization": 0.45, "resetsAt": int(time.time()) + 18000 if os.environ.get("FAKE_FRESH_WINDOWS") else 1790946000}, "seven_day": {"utilization": 0.47, "resetsAt": int(time.time()) + 604800 if os.environ.get("FAKE_FRESH_WINDOWS") else 1791140400}}}})
    out({"type": "result", "subtype": "success", "is_error": False, "result": "", "session_id": sid})
