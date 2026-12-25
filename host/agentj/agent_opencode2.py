'Developer reference: documentation/notes/OLARES-20261101-HOST-REFERENCE.md.'
from __future__ import annotations

import asyncio
import contextlib
import os
import time
from urllib.parse import quote

from . import slash
from .agent import UNCERTAIN
from .agent_opencode import (HTTPError, OpenCodeAgent, PROVIDER_LOGIN_ATTACHED, PROVIDER_NOTES, RESTART_AFTER,
                             TURN_IDLE, WATCH, ends_with_ours, provider_error_reason, session_rules, split_model)
from .slash import Result
from .text import clean_line, strip_reasoning

IDENTITY_KEY = "agentj.identity"
# v2 keeps several keys per provider (「DeepSeek 2」): a second key that is saved but not active is never used (measured:
# `auth import` keeps the first one active; 401 until `auth switch`). A running v2 serve uses the newly active key at once.
V2_SWITCH = (" 同一服务商存了好几把 key 时（例如「DeepSeek 2」），在Agent J 主机运行 `opencode auth switch {provider}` 选中正确的那一把。"
             " / Several keys for one provider: pick the right one with `opencode auth switch {provider}`.")
AGENT_TRIES = 40
SCRIPT_WAIT = 2.0       # s: how long a Code Mode command waits for its script to show up on the event stream
END = ("session.execution.succeeded", "session.execution.failed", "session.execution.interrupted")


def _data(r):
    return r.get("data") if isinstance(r, dict) else None


V1_TO_V2 = {"bash": "shell", "task": "subagent", "write": "edit", "patch": "edit"}
V2_TO_V1 = {"shell": "bash", "subagent": "task"}


def rules_from_v2(rules) -> list[dict]:
    """v2 {action, resource, effect} → the v1 shape session_rules / evaluate know ({permission, pattern, action}); the shell
    tool is `bash` there, a subagent `task`."""
    out = []
    for r in rules if isinstance(rules, list) else []:
        if isinstance(r, dict) and all(isinstance(r.get(k), str) for k in ("action", "resource", "effect")):
            out.append({"permission": V2_TO_V1.get(r["action"], r["action"]), "pattern": r["resource"],
                        "action": r["effect"]})
    return out


def rules_to_v2(rules) -> list[dict]:
    out = []
    for r in rules or []:
        perm = r["permission"]
        out.append({"action": V1_TO_V2.get(perm, perm), "resource": r["pattern"], "effect": r["action"]})
    return out


def v2_error(err) -> tuple[str, dict]:
    """A v2 structured error → (name, data) in the shape provider_error_reason reads (statusCode / message / responseBody)."""
    err = err if isinstance(err, dict) else {}
    resp = err.get("response") if isinstance(err.get("response"), dict) else {}
    data = {"statusCode": err.get("status"), "message": err.get("message") or "", "responseBody": resp.get("body") or ""}
    data.update({k: err[k] for k in ("providerID", "modelID", "resetAt", "reset_at") if k in err})
    name = str(err.get("type") or "")
    if name == "provider.no-route":            # "Model unavailable: <provider>/<model>" — the provider has no key / no model
        data["message"] = "model not found: " + str(data["message"])
    return name, data


def to_v1_request(p: dict) -> dict:
    """permission.asked (v2) → the v1 request shape to_tool knows."""
    action = str(p.get("action") or "?")
    res = [x for x in (p.get("resources") or []) if isinstance(x, str)]
    md = p.get("metadata") if isinstance(p.get("metadata"), dict) else {}
    sid = {"sessionID": p["sessionID"]} if isinstance(p.get("sessionID"), str) else {}
    if action == "shell":
        source = p.get("source")
        native = {"_native_tool": source} if isinstance(source, dict) and source.get("type") == "tool" else {}
        return {"id": p.get("id"), "permission": "bash", "patterns": res, **sid, **native,
                "metadata": {**md, "command": md.get("command") if isinstance(md.get("command"), str) else "\n".join(res)}}
    return {"id": p.get("id"), "permission": V2_TO_V1.get(action, action), "patterns": res, "metadata": md, **sid}


def _agents_v1(ags) -> list:
    """GET /api/agent → the v1 shape opencode_subagents reads ({name = the v2 id, mode, permission})."""
    return [{"name": a.get("id") or a.get("name"), "mode": a.get("mode"), "permission": rules_from_v2(a.get("permissions"))}
            for a in ags or [] if isinstance(a, dict)]


def form_questions(form: dict, *, allow_text=False) -> tuple[list | None, list]:
    """Keep choice values local. An empty value map marks a text-only question."""
    from .codex_forms import SECRET, text_option
    raw, keys, seen = [], [], set()
    for f in form.get("fields") or []:
        if not isinstance(f, dict):
            return None, []
        if f.get("hidden"):
            continue
        key = f.get("key")
        if not isinstance(key, str) or not key.strip() or key in seen:
            return None, []
        seen.add(key)
        opts = f.get("options", [])
        multi = f.get("type") == "multiselect"
        if (not isinstance(opts, list) or not all(isinstance(o, dict) and "value" in o for o in opts)
                or (not multi and f.get("type") != "string") or (not opts and (multi or not allow_text))):
            return None, []
        title = "\n".join(t for t in (f.get("title"), f.get("description")) if isinstance(t, str) and t) or key
        if not opts and (SECRET.search(" ".join((key, title, str(form.get("title")), str(form.get("description")))))
                         or f.get("format") == "password" or f.get("writeOnly") or f.get("secret") or f.get("sensitive")):
            return None, []
        if not raw and isinstance(form.get("description"), str) and form["description"]:
            title = form["description"] + "\n" + title
        raw.append({"question": title, "header": form.get("title") or "", "multiSelect": multi and f.get("maxItems") != 1,
                    "options": [{"label": o.get("label") or o["value"], "description": o.get("description") or ""}
                                for o in opts] or [text_option()]})
        keys.append((key, multi, {o.get("label") or o["value"]: o["value"] for o in opts}))
    return (raw or None), keys


def _form_text(form):
    """Visible prompt only. Never serialize hidden fields, defaults or opaque option values."""
    lines = [form.get("title"), form.get("description")]
    for f in form.get("fields") or []:
        if isinstance(f, dict) and not f.get("hidden"):
            lines.extend([f.get("title") or f.get("key"), f.get("description")])
            for o in f["options"] if isinstance(f.get("options"), list) else []:
                if isinstance(o, str):
                    lines.append(o)
                elif isinstance(o, dict):
                    lines.extend([o.get("label") or o.get("value"), o.get("description")])
    return "\n".join(line for line in lines if isinstance(line, str) and line)


def opencode2_output(t) -> bool:
    return isinstance(t, str) and (t.startswith(("session.text.", "session.tool.")) or t in ("permission.asked", "form.created"))


class OpenCodeV2Agent(OpenCodeAgent):
    EVENT_PATH = "/api/event"
    v2 = True

    # ------------------------------------------------ start
    async def _prepare(self) -> None:
        st, info = await self.client.request("GET", "/api/info")
        if st != 200 or not isinstance(info, dict) or not isinstance(info.get("version"), str):
            raise HTTPError(f"info {st}")
        self.root = self.cfg["dir"]
        ag = None
        for _ in range(AGENT_TRIES):                     # measured: the agent list is empty for a moment after start
            st, ags = await self.client.request("GET", "/api/agent")
            ags = _data(ags)
            if st != 200 or not isinstance(ags, list):
                raise HTTPError(f"agent {st}")
            ag = next((a for a in ags if isinstance(a, dict) and (a.get("id") or a.get("name")) == "build"), None) \
                or next((a for a in ags if isinstance(a, dict) and a.get("mode") == "primary"), None)
            if ag is not None:
                break
            await asyncio.sleep(0.25)
        # no list yet: OpenCode's own rules still apply inside OpenCode; only our optional extra rules need the human's denies
        self.agent_rules = rules_from_v2(ag.get("permissions")) if ag else []
        if ag is not None:
            self.agent_rules = self._sub_plan(_agents_v1(ags), ag.get("id") or ag.get("name"), self.agent_rules)
        if ag is None and (self.research or self.cfg.get("high_risk_warnings", False)):
            raise HTTPError("no primary agent")
        hi = self.research or self.cfg.get("high_risk_warnings", False)
        self.rules = rules_to_v2(session_rules(self.agent_rules, self.research, self.sub_ok)) if hi else []
        self.connected_at_start = await self._connected()
        self.texts_seen: set = set()
        self.identity_sent: dict = {}
        self.step_tokens: dict | None = None
        await self._attach()

    async def _connected(self) -> list | None:
        """Integrations (≈ providers) with at least one connection — env variable, stored key or OAuth — plus the providers
        the owner declared in OpenCode's config (`agentj provider add`: their key is an {env:…} reference that v2 does not list
        as a connection, measured); names only."""
        with contextlib.suppress(OSError, HTTPError, asyncio.TimeoutError):
            st, r = await self.client.request("GET", "/api/integration")
            if st == 200 and isinstance(_data(r), list):
                out = [x["id"] for x in _data(r) if isinstance(x, dict) and isinstance(x.get("id"), str) and x.get("connections")]
                with contextlib.suppress(OSError, HTTPError, asyncio.TimeoutError):
                    st, c = await self.client.request("GET", "/api/config")
                    c = _data(c) if isinstance(_data(c), (dict, list)) else c
                    from .provider_setup import remember
                    remember(self, c if st == 200 else None)
                    if st == 200 and isinstance(c, dict) and isinstance(c.get("provider"), dict):
                        out += [k for k in c["provider"] if isinstance(k, str) and k not in out]
                    elif st == 200 and isinstance(c, list):
                        # 2.1: config is a list of documents; custom providers have no integration connection.
                        # Project names only, never retain settings (which may contain inline keys).
                        for doc in c:
                            info = doc.get("info") if isinstance(doc, dict) else None
                            providers = info.get("providers") if isinstance(info, dict) else None
                            if isinstance(providers, dict):
                                out += [k for k in providers if isinstance(k, str) and k not in out]
                return out
        return None

    async def _attach(self) -> None:
        sid = self.host.st.agent_session(self.kind) if self.persist else None
        if sid:
            st, s = await self.client.request("GET", f"/api/session/{quote(sid)}")
            where = ((_data(s) or {}).get("location") or {}).get("directory") if st == 200 and isinstance(_data(s), dict) else None
            # not the terminal's conversation it was attached to, nor one of another folder
            if st == 200 and isinstance(_data(s), dict) and sid != self.cfg.get("shared_pin_owner") and (
                    not isinstance(where, str) or os.path.realpath(where) == os.path.realpath(self.cfg["dir"])):
                if self.rules and not ends_with_ours(rules_from_v2(_data(s).get("permissions")), rules_from_v2(self.rules)):
                    st, _ = await self.client.request("PATCH", f"/api/session/{quote(sid)}", {"permissions": self.rules})
                    if st != 200:
                        raise HTTPError(f"patch {st}")
            else:
                sid = None
                self.host.st.set_agent_session(self.kind, None)
        if not sid:
            body = {"title": "Agent J" if self.persist else "Agent J 定时任务", "location": {"directory": self.cfg["dir"]}}
            m = split_model(self.cfg.get("model"))
            if m:
                body["model"] = {"id": m["modelID"], "providerID": m["providerID"]}
            if self.rules:
                body["permissions"] = self.rules
            st, s = await self.client.request("POST", "/api/session", body)
            if st != 200 or not isinstance(_data(s), dict) or not isinstance(_data(s).get("id"), str):
                raise HTTPError(f"session {st}")
            sid = _data(s)["id"]
            if self.persist:
                self.record_session(sid)
        st, s = await self.client.request("GET", f"/api/session/{quote(sid)}")
        if st != 200 or not isinstance(_data(s), dict):
            raise HTTPError("session not found")
        if self.rules and not ends_with_ours(rules_from_v2(_data(s).get("permissions")), rules_from_v2(self.rules)):
            raise HTTPError("rules not in place")      # never prompt a session whose last rules are not ours
        self.session_model = _data(s).get("model") if isinstance(_data(s).get("model"), dict) else None
        self.sid = sid
        self.meter(model=self.cur_model(), model_name=self.model_name(self.cur_model()))

    # ------------------------------------------------ the event stream
    def _owner_tool_event(self, event, p):
        # v2 separates shell identity, arguments and its local completion into three events.
        broker = self._owner_shell_broker()
        turn = getattr(self, "turn_done", None)
        created = event.get("created")
        message, call = p.get("assistantMessageID"), p.get("id")
        if (broker is None or self.sid is None or p.get("sessionID") != self.sid or turn is None or turn.is_set()
                or type(created) not in (int, float) or created < self.turn_t0
                or not all(isinstance(x, str) and 0 < len(x) <= 512 for x in (message, call))):
            return
        events = self.__dict__.setdefault("_owner_tool_events", {})
        key = (self.sid, message, call)
        kind = event["type"]
        if kind == "session.tool.input.started" and p.get("name") == "execute":
            scripts = self.__dict__.setdefault("_owner_scripts", {})
            if len(scripts) >= 64:
                scripts.pop(next(iter(scripts)))
            scripts[(message, call)] = turn
        if kind == "session.tool.input.started" and p.get("name") == "shell":
            if len(events) >= 64:
                events.pop(next(iter(events)))
            events.setdefault(key, (turn, None))
        row = events.get(key)
        if row is None or row[0] is not turn:
            return
        if kind == "session.tool.called" and row[1] is None and p.get("executed") is False:
            events[key] = (turn, self._owner_shell_call(*key, p.get("input"), observe=True))
        elif kind in ("session.tool.success", "session.tool.failed"):
            events.pop(key)
            if row[1] is not None:
                cid, _, _, native, shell = row[1]
                md = p.get("metadata")
                exit_code = md.get("exit") if isinstance(md, dict) else None
                output = p.get("content")
                local_success = (kind == "session.tool.success" and p.get("executed") is False
                                 and type(exit_code) is int and exit_code == 0)
                text = [c.get("text") for c in output if isinstance(c, dict) and c.get("type") == "text"] if isinstance(output, list) else []
                broker.complete(cid, local_success, text, native=native, native_shell=shell)

    async def script_shell_event(self, event):
        """Code Mode: an `agentj …` command inside an `execute` script. The event stream names only the script, so the call
        comes from our plugin's execute.before / execute.after hook. Same binding as a direct shell call (this session, this
        turn, exact command, exit code), and only from the server Agent J started, for a script the stream showed."""
        ref, sid, turn = event["code_call"], event.get("session_id"), getattr(self, "turn_done", None)
        message, call = ref.get("message"), ref.get("id")
        broker = self._owner_shell_broker()
        if (broker is None or event.get("_agentj_path_authenticated") is not True or self.sid is None or sid != self.sid
                or turn is None or not all(isinstance(x, str) and 0 < len(x) <= 512 for x in (message, call))):
            return
        events = self.__dict__.setdefault("_owner_tool_events", {})
        key = (sid, message, call)
        if event.get("hook_event_name") == "PostToolUse":
            row = events.pop(key, None)
            if row is not None and row[0] is turn and row[1] is not None:
                cid, _, _, native, shell = row[1]
                code, text = ref.get("exit"), ref.get("text")
                broker.complete(cid, type(code) is int and code == 0, text if isinstance(text, list) else [],
                                native=native, native_shell=shell)
            return
        until = time.monotonic() + SCRIPT_WAIT       # the hook and the event stream are two connections: either may be first
        while not any(m == message and t is turn for (m, _), t in self.__dict__.get("_owner_scripts", {}).items()):
            if turn.is_set() or time.monotonic() >= until:
                return
            await asyncio.sleep(0.02)
        binding = self._owner_shell_call(*key, event.get("tool_input"), observe=True)
        if binding is not None:
            if len(events) >= 64:
                events.pop(next(iter(events)))
            events[key] = (turn, binding)

    def _script_binding(self, sid, message, script, patterns):
        """A permission raised inside a script names the script's id: the one open command with this exact text, or none."""
        if self.__dict__.get("_owner_scripts", {}).get((message, script)) is not self.turn_done:
            return None
        rows = [row for (s, m, _), row in self.__dict__.get("_owner_tool_events", {}).items()
                if (s, m) == (sid, message) and row[0] is self.turn_done and row[1] is not None and patterns == [row[1][4][0]]]
        return rows[0] if len(rows) == 1 else None

    def _owner_permission_shell(self, req, sid):
        source = req.get("_native_tool")
        if sid != self.sid or req.get("permission") != "bash" or not isinstance(source, dict):
            return None
        message, call = source.get("messageID"), source.get("id")
        if not isinstance(message, str) or not isinstance(call, str):
            return None
        row = (getattr(self, "_owner_tool_events", {}).get((sid, message, call))
               or self._script_binding(sid, message, call, req.get("patterns")))
        if row is None or row[0] is not self.turn_done or self.turn_done.is_set() or row[1] is None:
            return None
        cid, policy, raw, native, shell = row[1]
        if req.get("patterns") != [shell[0]] or (req.get("metadata") or {}).get("command") != shell[0]:
            return None
        return cid, policy, raw, native, shell

    def on_event(self, ev: dict) -> None:
        t = ev.get("type")
        p = ev.get("data") if isinstance(ev.get("data"), dict) else {}
        mine = p.get("sessionID") == self.sid and self.sid is not None
        kid = p.get("sessionID") in self.children
        if (mine or kid) and isinstance(t, str) and t.startswith("session.tool."):
            from . import trust_taint      # S2/S3: the served session's (and its sub-agents') own tool step
            trust_taint.observe_tool(self, p.get("tool"), p.get("input"))
            if mine:
                self._owner_tool_event(ev, p)
        if mine:
            self.touch()
        if mine and getattr(self, "collect", None) is None and not getattr(self, "quiet", False) and opencode2_output(t):
            self.first_output()
        if mine and isinstance(t, str) and t.startswith("session."):
            self.turn_progress = time.monotonic()
        if t == "session.created":
            self._child_seen(p.get("sessionID"), p.get("parentID"), p.get("agent"), p.get("title"), True, p.get("permissions"))
        elif kid and t in ("session.step.failed", "session.execution.failed"):
            from .provider_setup import error_model, limit_note
            name, data = v2_error(p.get("error"))
            if provider_error_reason(name, data) in ("balance", "quota_window", "rate_limit"):
                self.host.agent_notice(limit_note(error_model(data), self.cfg.get("model") or "?", data, self.cfg.get("language", "en")))
            if t in END:
                self._child_done(p["sessionID"])
        elif kid and t in END:
            self._child_done(p["sessionID"])
        elif kid and t == "session.execution.started":
            self.children[p["sessionID"]].pop("done", None)
        if t == "permission.asked" and (mine or kid):
            self._on_perm(to_v1_request(p), original=p)
        elif t == "permission.asked" and isinstance(p.get("sessionID"), str) and self.sid:
            self._bg(self._adopt(p["sessionID"], lambda: self._on_perm(to_v1_request(p), original=p)))
        elif t == "permission.replied":
            rid = p.get("requestID")
            f = self.pending.get(rid)
            if f and not f.done():
                f.set_result(True)
            if p.get("reply") in ("once", "always") and rid not in self.ours:
                self._tamper("foreign_reply")
        elif t == "session.text.ended" and mine:
            self._text(f"{p.get('assistantMessageID')}:{p.get('ordinal')}", p.get("text"))
        elif t == "session.step.ended" and mine:
            if isinstance(p.get("tokens"), dict):
                self.step_tokens = p["tokens"]
                from . import usage as use_mod
                self.steps_seen = getattr(self, "steps_seen", 0) + 1
                key = ("step:" + str(p["assistantMessageID"]) + ":" + str(p["ordinal"])
                       if p.get("assistantMessageID") is not None and p.get("ordinal") is not None
                       else f"step:{self.steps_seen}")
                self.use_put(key, use_mod.tokens_opencode(p["tokens"]), p.get("cost"), self.cfg.get("model"))
                self.use_phase("gen")
                from .heartbeat_check import sample
                tok = self.step_tokens
                cache = tok.get('cache') or {}
                inp, out = tok.get('input'), tok.get('output')
                if type(inp) is int:
                    inp += sum(cache.get(k, 0) for k in ('read', 'write') if type(cache.get(k, 0)) is int)
                if type(out) is int and type(tok.get('reasoning', 0)) is int:
                    out += tok.get('reasoning', 0)
                sample(self, 'msg:' + str(p.get('assistantMessageID')) + ':' + str(p.get('ordinal')), inp, out)
        elif t == "session.compaction.failed" and mine:
            self._compaction_failed = True
        elif t == "session.execution.started" and mine:
            self.saw_busy = True
        elif t in ("session.step.failed", "session.execution.failed") and mine and isinstance(p.get("error"), dict):
            self._failed(p["error"])
        elif t == "session.updated" and mine:
            info = p.get("info") if isinstance(p.get("info"), dict) else p
            if "permissions" in info and self.rules and not ends_with_ours(rules_from_v2(info.get("permissions")),
                                                                            rules_from_v2(self.rules)):
                self._tamper("session_rules")
        elif t == "form.created" and self.client:
            form = p.get("form") if isinstance(p.get("form"), dict) else p
            fsid = form.get("sessionID")
            if isinstance(form.get("id"), str) and form["id"] not in self.questions:
                if fsid in (self.sid, None) or fsid in self.children:
                    self._bg(self._form(form))
                elif isinstance(fsid, str) and self.sid:
                    self._bg(self._adopt(fsid, lambda: self._bg(self._form(form))))
        elif t in ("form.replied", "form.cancelled"):
            rid = p.get("formID") or p.get("id")
            f = self.questions.get(rid)
            if f and not f.done():
                f.set_result(True)
            if t == "form.replied":
                mine_sent = self.q_sent.pop(rid, None)
                if mine_sent is None:
                    self._tamper("foreign_question_reply")
            else:
                self.q_sent.pop(rid, None)
        if t in END and mine:
            if self.saw_busy or t != "session.execution.succeeded":
                self._turn_end()

    def _text(self, key: str, text) -> None:
        if key in self.texts_seen or not isinstance(text, str) or not text.strip():
            return
        self.texts_seen.add(key)
        text = strip_reasoning(text)
        if self.quiet or not text:
            return
        if self.collect is not None:
            self.collect.append(text)
        else:
            self.host.agent_text(text)

    def _failed(self, err: dict) -> None:
        name, data = v2_error(err)
        if name in ("aborted", "permission.rejected"):
            return
        code = data.get("statusCode")
        code = code if type(code) is int and 100 <= code <= 599 else None
        from .provider_setup import error_model
        failed_model = error_model(data)
        if not self.cfg.get("model") and split_model(failed_model):
            m = split_model(failed_model)
            self.session_model = {"providerID": m["providerID"], "id": m["modelID"]}
            self.meter(model=self.cur_model(), model_name=self.model_name(self.cur_model()))
        sel = split_model(failed_model or self.cur_model())
        pid = sel["providerID"] if sel else None
        reason = provider_error_reason(name, data, self.connected_at_start, pid)
        if failed_model and failed_model != self.cfg.get("model") and reason in ("balance", "quota_window", "rate_limit"):
            self.host.agent_notice(self.provider_note(reason, pid, PROVIDER_NOTES[reason], data, failed_model))
            return
        if self.provider_fail_noted:
            return
        if code == 401 and pid in ('ark-agent-plan', 'ark-coding-plan') and not self.cfg.get('_workflow_ceo'):
            from . import ark_plan_fix
            self._bg(ark_plan_fix.notify(self.host, failed_model or self.cfg.get('model')))
        self.host.st.log("agent_provider_fail", agent=self.kind, reason=reason, http_status=code)
        self.last_provider_fail = {"reason": reason, "http_status": code, "at": int(time.time())}
        if reason in RESTART_AFTER and self.owns_harness():
            self.restart_after_turn = True
        notes = PROVIDER_NOTES if self.owns_harness() else {**PROVIDER_NOTES, "login": PROVIDER_LOGIN_ATTACHED}
        notes = {**notes, "no_key": notes["no_key"].replace("{provider}", clean_line(pid or "该服务商", 40)),
                 "login": notes["login"] + V2_SWITCH.replace("{provider}", clean_line(pid or "<服务商>", 40))}
        self.provider_fail_noted = True
        if self._recover_model(reason, pid):
            return
        if code == 401 and pid in ('ark-agent-plan', 'ark-coding-plan') and not self.cfg.get('_workflow_ceo'):
            self.fail_notice(ark_plan_fix.checking_note(failed_model or self.cfg.get('model'), self.cfg.get('language','en'), data))
        else:
            self.fail_notice(self.provider_note(reason, pid, notes[reason], data, failed_model))
        if reason in ("model_missing", "login", "no_key"):
            self._offer_models()

    async def _form(self, form: dict) -> None:
        """Return one signed answer for the entire form, never a partial selection."""
        from . import harness_dialog
        from .approvals import norm_questions
        sid = self.sid if form.get("sessionID") is None else form["sessionID"]
        if not sid or (sid != self.sid and sid not in self.children):
            return
        fid = form["id"]
        gone = asyncio.get_running_loop().create_future()
        self.questions[fid] = gone
        client = self.client
        answer = None
        autonomous = owner = False
        try:
            with self._src_ctx(sid):
                allowed = not self.research and not (self._req_src(sid) is not None and self._refused())
                owner = allowed and harness_dialog.owner(self)
                raw, keys = form_questions(form, allow_text=owner) if allowed else (None, [])
                card = norm_questions(self._label(raw, sid)) if raw else None
                if owner and card is None:
                    harness_dialog.fallback(self, _form_text(form) or "OpenCode")
                if card is not None:
                    from .continuation import agent_question
                    outcome, picks = await agent_question(self, card, gone)
                    autonomous = outcome == "autonomous"
                    if owner and outcome == "no_device":
                        harness_dialog.fallback(self, _form_text(form))
                    if outcome == "answer" and picks:
                        answer = {}
                        for (key, multi, values), q, pk in zip(keys, card, picks):
                            if not values and not isinstance(pk, str):
                                self.local_only("未填写文字，表单未提交。 / Missing text. Form not submitted.")
                                answer = None
                                break
                            if isinstance(pk, str) and not harness_dialog.safe_card(pk):
                                self.local_only("敏感内容未提交。 / Sensitive answer not submitted.")
                                answer = None
                                break
                            vals = [pk] if isinstance(pk, str) else [values[q["o"][n - 1]["l"]] for n in pk]
                            answer[key] = vals if multi else vals[0]
        except Exception:  # noqa: BLE001 — no partial reply or error details
            answer = None
            if owner and not gone.done():
                self.local_only("OpenCode 表单未提交。 / OpenCode form not submitted.")
        finally:
            self.questions.pop(fid, None)
        if gone.done() or not client or self.client is not client or (sid != self.sid and sid not in self.children):
            return
        if autonomous:
            # The native form cannot carry free-text policy in an enum field. Add a
            # synthetic host instruction before cancelling it, without an owner answer.
            from .ask import note
            with contextlib.suppress(OSError, HTTPError, asyncio.TimeoutError):
                await client.request("POST", f"/api/session/{quote(sid)}/synthetic",
                                     {"text": "[Host policy; no owner answer] " + note("autonomous", getattr(self.host, "lang", "zh")),
                                      "resume": False})
        with contextlib.suppress(OSError, HTTPError, asyncio.TimeoutError):
            if answer:
                self.q_sent[fid] = answer
                await client.request("POST", f"/api/session/{quote(sid)}/form/{quote(fid)}/reply", {"answer": answer})
            else:
                await client.request("DELETE", f"/api/session/{quote(sid)}/form/{quote(fid)}")

    async def _reply_permission(self, rid: str, reply: str, msg: str, sid=None) -> None:
        body = {"decision": reply} if reply in ("once", "always") else {"decision": "reject", "message": msg}
        sid = sid or self.sid
        if sid != self.sid and sid not in self.children:
            return                   # the admitted child is gone, never retarget to the parent
        await self.client.request("POST", f"/api/session/{quote(sid)}/permission/{quote(rid)}/reply", body)

    async def _sub_agents(self) -> list:
        st, ags = await self.client.request("GET", "/api/agent")
        return _agents_v1(_data(ags)) if st == 200 and isinstance(_data(ags), list) else []

    async def _session_info(self, sid: str) -> dict:
        st, s = await self.client.request("GET", f"/api/session/{quote(sid)}")
        return _data(s) if st == 200 and isinstance(_data(s), dict) else {}

    async def _child_stop(self, cid: str) -> None:
        await self.client.request("POST", f"/api/session/{quote(cid)}/interrupt", None, timeout=3)

    async def _children(self) -> list:
        st, r = await self.client.request("GET", f"/api/session?parentID={quote(self.sid)}&limit=50")
        return [k for k in _data(r) if isinstance(k, dict)] if st == 200 and isinstance(_data(r), list) else []

    async def _resync(self) -> None:
        owner = self._sync_owner()
        c = self.client
        if not c or not self.sid:
            return
        with contextlib.suppress(OSError, HTTPError, asyncio.TimeoutError):
            for sid in (self.sid, *list(self.children)[-8:]):
                sessions = getattr(self, 'perm_sid', {})
                pending = [(rid, f) for rid, f in self.pending.items() if sessions.get(rid, self.sid) == sid]
                st, reqs = await c.request("GET", f"/api/session/{quote(sid)}/permission")
                if not self._sync_current(owner):
                    return
                reqs = _data(reqs)
                if st != 200 or not isinstance(reqs, list):
                    continue
                valid = [r for r in reqs if isinstance(r, dict) and isinstance(r.get('id'), str)
                         and r.get('sessionID', sid) == sid]
                if len(valid) != len(reqs):
                    continue       # an incoherent snapshot cannot establish that a request is gone
                live = {r['id'] for r in valid}
                for rid, f in pending:
                    if rid not in live and not f.done():
                        f.set_result(True)
                for r in valid:
                    self._on_perm(to_v1_request({**r, 'sessionID': sid}), original=r)
            await self._catch_up()
            if not self._sync_current(owner):
                return
            if self.turn_done and not self.turn_done.is_set():
                idle = await self._idle_since_turn()
                if not self._sync_current(owner):
                    return
                if idle:
                    self._turn_end()

    async def _messages(self) -> list:
        if not self.sid:
            return []
        st, r = await self.client.request("GET", f"/api/session/{quote(self.sid)}/message")
        return _data(r) if st == 200 and isinstance(_data(r), list) else []

    async def _catch_up(self) -> None:
        if not (self.client and self.sid and self.turn_done):
            return
        owner = self._sync_owner()
        messages = await self._messages()
        if not self._sync_current(owner):
            return
        for m in reversed(messages):                         # the list is newest first
            if not isinstance(m, dict) or m.get("type") != "assistant":
                continue
            if ((m.get("time") or {}).get("created") or 0) < self.turn_t0 - 5000:
                continue
            n = 0
            for c in m.get("content") or []:
                if isinstance(c, dict) and c.get("type") == "text":
                    self._text(f"{m.get('id')}:{n}", c.get("text"))
                    n += 1

    async def _idle_since_turn(self) -> bool:
        st, s = await self.client.request("GET", f"/api/session/{quote(self.sid)}")
        s = _data(s)
        idle = ((s or {}).get("time") or {}).get("idle") if isinstance(s, dict) else None
        return isinstance(idle, (int, float)) and idle >= self.turn_t0

    # ------------------------------------------------ turns
    async def _identity(self) -> None:
        if not (self.persist and not self.cfg.get("_workflow_ceo")):
            return
        from . import main_identity
        text = main_identity.prompt(self.cfg)
        if self.identity_sent.get(self.sid) == text:
            return
        with contextlib.suppress(OSError, HTTPError, asyncio.TimeoutError):
            st, _ = await self.client.request(
                "PUT", f"/api/experimental/session/{quote(self.sid)}/instructions/entries/{IDENTITY_KEY}", {"value": text})
            if st in (200, 204):
                self.identity_sent[self.sid] = text
            else:
                self.host.st.log("agent_identity_fail", agent=self.kind, status=st)

    def _reminder_main(self) -> bool:
        return True                                   # shared v2 on an owner's own server: language only (shared_opencode2)

    async def _reminder(self) -> None:
        """P159: the hidden per-turn line (main_identity.turn_reminder) as a v2 synthetic input admitted without starting a
        run (`resume: false`, measured 2.0.27: stored as type "synthetic", the model reads it, the prompt that follows
        starts the turn). A v2 without the route only logs; the turn still goes."""
        if self.cfg.get("_workflow_ceo") or not self.persist:
            return
        from . import main_identity
        text = main_identity.turn_reminder(self.cfg, self._reminder_main())
        with contextlib.suppress(OSError, HTTPError, asyncio.TimeoutError):
            st, _ = await self.client.request("POST", f"/api/session/{quote(self.sid)}/synthetic",
                                              {"text": text, "resume": False})
            if st != 200:
                self.host.st.log("agent_reminder_fail", agent=self.kind, status=st)

    async def _model(self) -> None:
        m = split_model(self.cfg.get("model"))
        cur = self.session_model or {}
        if not m or (cur.get("providerID"), cur.get("id")) == (m["providerID"], m["modelID"]):
            return
        st, _ = await self.client.request("POST", f"/api/session/{quote(self.sid)}/model",
                                          {"model": {"id": m["modelID"], "providerID": m["providerID"]}})
        if st in (200, 204):
            self.session_model = {"id": m["modelID"], "providerID": m["providerID"]}

    async def turn(self, text: str) -> None:
        self._note_turn()
        if await self._protocol():
            return await self.turn(text)
        await self._creds_check()
        for attempt in range(2):
            if not await self._ensure_started():
                return
            if not self.v2:
                return await self.turn(text)
            if not await self._session_ok():
                return
            await self._free_before_prompt()
            self.turn_done, self.turn_proc = asyncio.Event(), self.proc
            self.turn_t0 = time.time() * 1000
            self.turn_progress = time.monotonic()
            self.provider_fail_noted = self.restart_after_turn = False
            self.retry_noted = self.saw_busy = False
            client, sid = self.client, self.sid
            box = {}
            try:
                await self._identity()
                await self._model()
                await self._reminder()
            except (OSError, HTTPError, AttributeError, asyncio.TimeoutError):
                pass

            from .native_commands import opencode_request
            native = opencode_request(text, sid, self.cfg.get("model"), True)
            path, body = native or (f"/api/session/{quote(sid)}/prompt", {"text": text})

            async def post():
                box["st"], _ = await client.request("POST", path, body)
                if box["st"] == 200:
                    return True
                return False if isinstance(box["st"], int) and 400 <= box["st"] < 500 else UNCERTAIN
            try:
                await self.deliver(post)
                st = box["st"]
            except (OSError, HTTPError, AttributeError, asyncio.TimeoutError):
                if self.proc:
                    await self._kill(self.proc)
                self._delivery_uncertain()
                return  # the native request may already have executed; never replay it
            if st == 404 and not attempt and not native:                 # the conversation is gone: a fresh one
                if self.persist:
                    self.host.st.set_agent_session(self.kind, None)
                await self._kill(self.proc)
                continue
            if st != 200:
                self.fail_notice(f"OpenCode 没有接这条消息（HTTP {st}）。")
                return
            if self.persist and not self.cfg.get("_workflow_ceo"):
                from . import main_identity
                main_identity.audit(self.cfg, self.kind, self.host.st, self.sid)
            await self._wait_turn()
            if not self.provider_fail_noted:
                self.last_provider_fail = None
            if self.restart_after_turn and self.proc:
                self.restart_after_turn = False
                self.host.st.log("agent_restart", agent=self.kind, reason="provider_failure")
                await self._kill(self.proc)
                self.proc = self.client = None
                return
            with contextlib.suppress(OSError, HTTPError, asyncio.TimeoutError):
                await self._catch_up()
            if self.persist and self.collect is None:
                context_task = self.refresh_usage()
                if self.cfg.get('session_mode') != 'shared':
                    await context_task  # preserve the ordinary-session compaction reminder boundary
            return

    async def _wait_turn(self) -> None:
        """Until session.execution.* ; every WATCH s also ask the session itself (time.idle after this turn began)."""
        while not self.turn_done.is_set():
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self.turn_done.wait(), WATCH)
            if self.turn_done.is_set():
                return
            if self.pending or self.questions:
                self.turn_progress = time.monotonic()
                continue
            if time.monotonic() - self.turn_progress >= TURN_IDLE:
                self.fail_notice("OpenCode 长时间没有回复。这条消息不会自动重发；可在手机「模型和 API Key」检查或切换服务商后重试。" if self.cfg.get('language', 'en').startswith('zh') else "OpenCode has not responded for a long time. This message will not be resent automatically. Check or switch providers in Models & API keys on the phone, then retry.")
                await self.interrupt_request(self.proc)
                self._turn_end()
                return
            if not self.client:
                continue
            with contextlib.suppress(OSError, HTTPError, asyncio.TimeoutError):
                if await self._idle_since_turn():
                    await self._catch_up()
                    self._turn_end()

    async def interrupt_request(self, p) -> None:
        td = self.turn_done
        if td is None or td.is_set() or not self.client or not self.sid:
            return
        with contextlib.suppress(OSError, HTTPError, asyncio.TimeoutError):
            await self.client.request("POST", f"/api/session/{quote(self.sid)}/interrupt", None, timeout=3)
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(td.wait(), 2)

    # ------------------------------------------------ models, meters, slash commands
    async def _providers(self) -> dict:
        """v1's shape ({providers: [{id, models: {id: {name, limit}}}], default, connected}) built from /api/model — only the
        connected providers plus explicit zero-price anonymous OpenCode routes."""
        try:
            st, r = await self.client.request("GET", "/api/model")
        except (OSError, HTTPError, AttributeError, asyncio.TimeoutError):
            return {}
        if st != 200 or not isinstance(_data(r), list):
            return {}
        connected = await self._connected()
        from .opencode_catalogue import free_models
        prov: dict = {}
        anonymous = []
        for m in _data(r):
            if not isinstance(m, dict) or not isinstance(m.get("providerID"), str) or not isinstance(m.get("id"), str):
                continue
            # 2.1's anonymous OpenCode free routes have no integration connection.
            anonymous_free = bool(free_models([m])) if m["providerID"] == "opencode" else False
            if m.get("enabled") is False or (connected is not None and m["providerID"] not in connected and not anonymous_free):
                continue
            if anonymous_free:
                anonymous.append(f"{m['providerID']}/{m['id']}")
            prov.setdefault(m["providerID"], {})[m["id"]] = {"name": m.get("name") or m["id"], "limit": m.get("limit")}
        return {"providers": [{"id": k, "name": k, "models": v} for k, v in prov.items()], "default": {},
                "connected": connected, "anonymous_models": anonymous}

    async def _last_assistant(self) -> dict:
        """v1's info shape (role, tokens, providerID, modelID) of the newest assistant message."""
        try:
            msgs = await self._messages()
        except (OSError, HTTPError, AttributeError, asyncio.TimeoutError):
            return {}
        compacted = False
        for m in msgs:                                   # newest first
            if isinstance(m, dict) and m.get("type") == "compaction":
                compacted = True
            if isinstance(m, dict) and m.get("type") == "assistant" and isinstance(m.get("tokens"), dict):
                mod = m.get("model") if isinstance(m.get("model"), dict) else {}
                info = {"role": "assistant", "tokens": m["tokens"], "providerID": mod.get("providerID"), "modelID": mod.get("id")}
                if compacted:
                    info.pop("tokens")
                return info
        return {}

    @staticmethod
    def _ctx(info: dict):
        t = info.get("tokens") if isinstance(info.get("tokens"), dict) else {}
        c = t.get("cache") if isinstance(t.get("cache"), dict) else {}
        parts = [t.get("input"), t.get("output"), c.get("read"), c.get("write")]
        return sum(x for x in parts if isinstance(x, int)) if any(isinstance(x, int) for x in parts) else None

    async def cmd_compact(self, arg: str) -> Result:
        if not self.host.st.agent_session(self.kind):
            return Result("还没有对话，不用压缩。", "info")
        if not await self._ready():
            return Result("OpenCode 没起来，没有压缩。", "error")
        before = self._ctx(await self._last_assistant())
        self._compaction_failed = False
        self.quiet = True
        self.set_status("compacting")
        t0 = time.monotonic()
        self.turn_done, self.turn_proc = asyncio.Event(), self.proc
        self.turn_t0, self.turn_progress, self.saw_busy = time.time() * 1000, time.monotonic(), False
        try:
            st, _ = await self.client.request("POST", f"/api/session/{quote(self.sid)}/compact", {}, timeout=60)
            if st == 200:
                await asyncio.wait_for(self._wait_turn(), 600)
        except (OSError, HTTPError, asyncio.TimeoutError) as e:
            return Result(f"没有压缩：{type(e).__name__}", "error")
        finally:
            await asyncio.sleep(0.2)
            self.quiet = False
            self.set_status("working")
        if st != 200:
            return Result(f"没有压缩（HTTP {st}）。", "error")
        if self._compaction_failed:
            return Result("OpenCode 未完成压缩。" if self.cfg.get("language", "en").startswith("zh") else
                          "OpenCode did not complete compaction.", "error")
        took = slash.secs((time.monotonic() - t0) * 1000)
        after = self._ctx(await self._last_assistant())
        if isinstance(before, int) and isinstance(after, int) and after != before:
            return Result(f"已压缩：{slash.tokens(before)} → {slash.tokens(after)} tokens{took}")
        return Result(f"已压缩{took}。" + ("新的上下文用量要等下一条回复后才能读到。" if after is None else ""))

    async def cmd_cost(self, arg: str) -> Result:
        if not self.host.st.agent_session(self.kind):
            return Result("本会话花费：$0（还没有对话）", "info")
        if not await self._ready():
            return Result("OpenCode 没起来：" + slash.NONE, "error")
        try:
            st, s = await self.client.request("GET", f"/api/session/{quote(self.sid)}")
        except (OSError, HTTPError, asyncio.TimeoutError):
            st, s = 0, None
        s = _data(s)
        if st != 200 or not isinstance(s, dict):
            return Result("本会话花费：" + slash.NONE, "error")
        t = s.get("tokens") if isinstance(s.get("tokens"), dict) else {}
        c = t.get("cache") if isinstance(t.get("cache"), dict) else {}
        return Result(f"本会话花费（OpenCode 报告）：{slash.money(s.get('cost'))}\ntoken：输入 {slash.tokens(t.get('input'))}"
                      f"（缓存读 {slash.tokens(c.get('read'))}）· 输出 {slash.tokens(t.get('output'))}"
                      f"（含推理 {slash.tokens(t.get('reasoning'))}）" + await self._children_line(s.get("cost")))

    async def cmd_status(self, arg: str) -> Result:
        from .opencode_subagents import state_text
        ver = ""
        if await self._ensure_started():
            with contextlib.suppress(OSError, HTTPError, AttributeError, asyncio.TimeoutError):
                st, h = await self.client.request("GET", "/api/info")
                if st == 200 and isinstance(h, dict) and isinstance(h.get("version"), str):
                    ver = clean_line(h["version"], 40)
        lines = [f"Agent：OpenCode {ver}".rstrip(), f"对话：{self.host.st.agent_session(self.kind) or '（新对话）'}",
                 f"模型：{self.cfg.get('model') or '默认'}", f"目录：{self.cfg['dir']}",
                 "审批：OpenCode 自己的权限规则；它要问的都问手机",
                 state_text(self.subagent_state()),
                 "隔离（fence）：" + ("开" if self.cfg.get("fence", True) else "关（--unfenced）")]
        return Result("\n".join(lines))


PROBE_POLL = 0.5
LINE_MAX = 200


def probe_line(err, secrets_in=()) -> str | None:
    """OpenCode's own error as one line the owner may see: type, status, message — credentials redacted, ≤ 200 chars."""
    if not isinstance(err, dict):
        return None
    import re
    from .privacy import redact
    from .text import clean_line
    msg = str(err.get("message") or "")
    for s in secrets_in:
        if isinstance(s, str) and len(s) >= 8:
            msg = msg.replace(s, "…")
    msg = re.sub(r"[A-Za-z0-9_\-]{32,}", "…", redact(msg))
    status = err.get("status") if isinstance(err.get("status"), int) else None
    line = clean_line(" ".join(x for x in (str(err.get("type") or ""), str(status or ""), msg) if x), LINE_MAX)
    return line or None


def probe(exe: str, model: str | None, env: dict, timeout: float, *, waits=(), sleep=time.sleep,
          clock=time.monotonic, prompt=None, diagnostic=False, launch=None) -> str:
    """One greeting through a 2.x `opencode serve` in an empty scratch folder → the reply text; raises
    opencode_free.ProbeError(code, line) — `line` is OpenCode's own error (probe_line) or None. A free-tier refusal / 429 is
    retried after each of `waits` while `timeout + sum(waits)` allows."""
    import base64
    import json
    import secrets
    import threading
    import urllib.error
    import urllib.request
    from . import scratch
    from .agent_opencode import _rule, opencode_env
    from .opencode_free import PROMPT, START_WAIT, ProbeError, _env, _port, _stop, check_reply_model, classify, serve
    from . import olares_probe
    if olares_probe.required():
        raise ProbeError('fence_unavailable')
    deadline = clock() + timeout + sum(waits)
    password = secrets.token_urlsafe(32)
    port = _port()
    root = scratch.make("agentj-oc2-probe-")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    auth = "Basic " + base64.b64encode(f"opencode:{password}".encode()).decode()
    events: list = []
    keys = [v for k, v in env.items() if k.endswith(("_KEY", "_TOKEN")) and isinstance(v, str)]
    proc = None

    def req(method, path, body=None):
        return urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method,
                                      data=None if body is None else json.dumps(body).encode(),
                                      headers={"Authorization": auth, "Content-Type": "application/json"})

    def call(method, path, body=None, grace=0.0):
        left = deadline + grace - clock()
        if left <= 0:
            raise ProbeError("native_timeout", None)
        try:
            with opener.open(req(method, path, body), timeout=min(left, timeout)) as r:
                raw = r.read(4 * 1024 * 1024)
                return r.status, _data(json.loads(raw)) if raw.strip() else None
        except urllib.error.HTTPError as e:
            return e.code, None
        except (TimeoutError, OSError) as e:
            raise ProbeError("native_timeout" if "timed out" in str(e) or isinstance(e, TimeoutError) else "native_failed",
                             None) from None
        except ValueError:
            raise ProbeError("native_failed", None) from None

    def listen():                     # the event stream: only where a provider error is said for a failure with no step
        try:
            with opener.open(req("GET", "/api/event"), timeout=max(1.0, deadline - clock())) as r:
                for raw in r:
                    if raw.startswith(b"data:"):
                        try:
                            events.append(json.loads(raw[5:]))
                        except ValueError:
                            pass
        except Exception:  # noqa: BLE001 — ended with the server, or timed out: polling decides alone
            pass

    def ended(sid, t0, seen):
        st, s = call("GET", f"/api/session/{quote(sid)}")
        idle = ((s or {}).get("time") or {}).get("idle") if isinstance(s, dict) else None
        if isinstance(idle, (int, float)) and idle >= t0 and s.get("outcome"):
            return s["outcome"]
        for e in events[seen:]:
            d = e.get("data") if isinstance(e, dict) and isinstance(e.get("data"), dict) else {}
            if d.get("sessionID") == sid and e.get("type") in END:
                return e["type"].rsplit(".", 1)[1]
        return None

    try:
        launch_env = opencode_env(_env(env), password)
        if launch:
            from .opencode_probe_route import environment
            launch_env = environment(launch_env, launch[1]["dir"], model, root, agent_plan=launch[1].get("_agent_plan") is True)
        proc = serve(exe, launch_env, root, port, min(deadline, clock() + START_WAIT), clock, **({"launch": launch} if launch else {}))
        threading.Thread(target=listen, daemon=True).start()
        up = clock() + 3
        while not events and clock() < up:             # `server.connected` first, so no failure event is missed
            sleep(0.05)
        rules = rules_to_v2(session_rules([], research=True) + [_rule("webfetch", "*", "deny")])
        if launch:
            rules = rules_to_v2([_rule("*", "*", "deny")])
        if diagnostic:
            rules = rules_to_v2([_rule("*", "*", "deny"), _rule("read", root + "/*", "allow")])
        body = {"title": "Agent J probe", "location": {"directory": root}, "permissions": rules}
        m = split_model(model) if model else None
        if m:
            body["model"] = {"id": m["modelID"], "providerID": m["providerID"]}
        st, ses = call("POST", "/api/session", body)
        if st != 200 or not isinstance(ses, dict) or not isinstance(ses.get("id"), str):
            raise ProbeError("native_failed", None)
        sid = ses["id"]
        try:
            for wait in (*waits, None):
                t0 = int(time.time() * 1000) - 1000
                seen = len(events)
                st, _ = call("POST", f"/api/session/{quote(sid)}/prompt", {"text": prompt if prompt is not None else PROMPT})
                if st != 200:
                    raise ProbeError("native_failed", None)
                outcome = None
                while outcome is None:
                    if clock() >= deadline:
                        raise ProbeError("native_timeout", None)
                    sleep(PROBE_POLL)
                    outcome = ended(sid, t0, seen)
                st, msgs = call("GET", f"/api/session/{quote(sid)}/message")
                last = next((x for x in (msgs if isinstance(msgs, list) else []) if isinstance(x, dict)
                             and x.get("type") == "assistant" and ((x.get("time") or {}).get("created") or 0) >= t0), {})
                text = "\n".join(c.get("text") or "" for c in last.get("content") or []
                                 if isinstance(c, dict) and c.get("type") == "text").strip()
                err = last.get("error") if isinstance(last.get("error"), dict) else next(
                    (e["data"]["error"] for e in events[seen:] if isinstance(e, dict) and isinstance(e.get("data"), dict)
                     and e["data"].get("sessionID") == sid and isinstance(e["data"].get("error"), dict)), None)
                if outcome == "succeeded" and not err:
                    if not text:
                        raise ProbeError("empty_probe_reply", None)
                    if launch:
                        check_reply_model(model, last.get("model"))
                    return text
                name, data = v2_error(err)
                code = ("provider_unavailable" if name == "provider.no-route" else
                        classify({"name": name, "data": data}))
                if code != "free_tier" or wait is None or clock() + wait >= deadline:
                    raise ProbeError(code, probe_line(err, keys))
                sleep(wait)
            raise ProbeError("free_tier", None)
        finally:
            try:
                call("DELETE", f"/api/session/{quote(sid)}", grace=5.0)     # no probe session left in the owner's list
            except ProbeError:
                pass
    finally:
        _stop(proc)
        scratch.remove(root)
