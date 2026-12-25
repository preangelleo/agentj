"""P63: the shared session mode on OpenCode v2 (`agent.session_mode = "shared"`: the owner's choice, not the default).

Without an owner server (`shared_opencode_port` unset) Agent J starts an ordinary `opencode serve` itself (shared.py,
`owned_server`). Protocol: agent_opencode2; shared semantics: shared.py:
- P67: configured isolation, main-Agent identity and phone language; native permission rules stay unchanged;
- titled "Agent J shared", kept across serve restarts, its id in `shared_session_id`;
- #579: the native execute.before plugin only enforces the dispatch budget, it grants nothing;
- slash commands work. The owner's own v2 server is attached by OwnerOpenCodeV2Agent below (P64): text, cards, mirroring.
"""
from __future__ import annotations

import asyncio
import contextlib
import os
import re
from urllib.parse import quote

from .text import pick, strip_reasoning
from .agent_opencode import CONNECT_WAIT, HTTPError, session_rules, split_model
from .agent_opencode2 import AGENT_TRIES, END, OpenCodeV2Agent, _data, rules_from_v2, rules_to_v2
from .privacy import redact
from .text import drop_replacement

TITLE = "Agent J shared"


def public_text(text: str) -> str:
    return redact(drop_replacement(text), owner=True)


def switch_shared(agent, version) -> bool:
    """shared.py / this module: the owned ordinary server follows the installed OpenCode (v1 ⇄ v2), staying shared."""
    from .harness import opencode_v2
    if opencode_v2(version) == agent.v2:
        return False
    from .shared import SharedOpenCodeAgent
    agent.__class__ = SharedOpenCodeV2Agent if opencode_v2(version) else SharedOpenCodeAgent
    agent.host.st.log("agent_protocol", agent=agent.kind, version="v2" if agent.v2 else "v1")
    return True


class SharedOpenCodeV2Agent(OpenCodeV2Agent):
    """Reached only by a class switch from shared.SharedOpenCodeAgent (owned_server, risk, attach_task already set)."""
    SUBAGENTS = False
    owned_server = True

    def _own_protocol(self) -> bool:
        return True

    def _switch(self, version) -> bool:
        return switch_shared(self, version)

    def launch_argv(self, argv):
        from .provider_runtime import shared_launch
        return shared_launch(self, argv)

    def _reminder_main(self) -> bool:
        return bool(self.owned_server)

    async def _identity(self) -> None:
        if self.owned_server:
            return await OpenCodeV2Agent._identity(self)
        # Owner-managed native identity stays; only the chosen conversation language is added.
        from .main_identity import LANGUAGE_LINE, language_of
        text = LANGUAGE_LINE[language_of(self.cfg)]
        if getattr(self, '_language_sent', None) == (self.sid, text):
            return
        st, _ = await self.client.request('PUT', f'/api/experimental/session/{quote(self.sid)}/instructions/entries/agentj.language', {'value': text})
        if st in (200, 204):
            self._language_sent = (self.sid, text)
        else:
            raise HTTPError('language instruction rejected')

    async def _prepare(self) -> None:
        st, info = await self.client.request("GET", "/api/info")
        if st != 200 or not isinstance(info, dict) or not isinstance(info.get("version"), str):
            raise HTTPError(f"info {st}")
        self.root = self.cfg["dir"]
        self.identity_sent = getattr(self, "identity_sent", {})
        self.agent_rules, self.rules = [], []
        # Optional high-risk warnings remain native rules; #579 dispatch-only native plugin is installed separately.
        if self.cfg.get("high_risk_warnings", False):
            ag = None
            for _ in range(AGENT_TRIES):
                st, ags = await self.client.request("GET", "/api/agent")
                ags = _data(ags)
                if st != 200 or not isinstance(ags, list):
                    raise HTTPError(f"agent {st}")
                ag = next((a for a in ags if isinstance(a, dict) and (a.get("id") or a.get("name")) == "build"), None)
                if ag is not None:
                    break
                await asyncio.sleep(0.25)
            if ag is None:
                raise HTTPError("no primary agent")
            self.agent_rules = rules_from_v2(ag.get("permissions"))
            self.rules = rules_to_v2(session_rules(self.agent_rules))
        self.connected_at_start = await self._connected()
        self.texts_seen, self.identity_sent, self.step_tokens = set(), {}, None
        await self._attach()

    async def _attach(self) -> None:
        """The ordinary session agent.json names (same project), else a new one; never a PATCH of its permissions."""
        sid = self.host.st.agent_session(self.kind)
        if sid:
            st, s = await self.client.request("GET", f"/api/session/{quote(sid)}")
            s = _data(s)
            where = ((s.get("location") or {}).get("directory") if isinstance(s, dict) else None)
            if st != 200 or not isinstance(s, dict) or s.get("id") != sid or (
                    isinstance(where, str) and os.path.realpath(where) != os.path.realpath(self.cfg["dir"])):
                sid = None
        if not sid:
            body = {"title": TITLE, "location": {"directory": self.cfg["dir"]}}
            m = split_model(self.cfg.get("model"))
            if m:
                body["model"] = {"id": m["modelID"], "providerID": m["providerID"]}
            if self.rules:
                body["permissions"] = self.rules
            st, s = await self.client.request("POST", "/api/session", body)
            if st != 200 or not isinstance(_data(s), dict) or not isinstance(_data(s).get("id"), str):
                raise HTTPError(f"session {st}")
            sid = _data(s)["id"]
        st, s = await self.client.request("GET", f"/api/session/{quote(sid)}")
        if st != 200 or not isinstance(_data(s), dict):
            raise HTTPError("session not found")
        self.session_model = _data(s).get("model") if isinstance(_data(s).get("model"), dict) else None
        self.sid = sid
        self.cfg["shared_session_id"] = sid
        self.host.st.set_agent_session(self.kind, sid)
        self.meter(model=self.cur_model(), model_name=self.model_name(self.cur_model()))  # native shared session, not stale config

    async def _initial(self) -> bool:
        initial = getattr(self, "attach_task", None)
        if initial is not None and not initial.done() and initial is not asyncio.current_task():
            return bool(await initial)
        return True

    async def turn(self, text: str) -> None:
        if not await self._initial():                 # the start-up spawn (shared.py start()) finishes first; it said why
            return
        return await super().turn(text)

    async def command(self, name, arg):
        await self._initial()
        return await super().command(name, arg)

    async def stop(self) -> None:
        await super().stop()
        if getattr(self, "risk_channel", None):
            await self.risk_channel.stop()


class OwnerOpenCodeV2Agent(SharedOpenCodeV2Agent):
    """P64: a shared session on an OpenCode v2 server the OWNER started (`shared_opencode_port` + `shared_session_id`).

    As on v1 (shared.SharedOpenCodeAgent) it is attached, never started, restarted, re-permissioned or killed; the password
    comes from Agent J's own environment (OPENCODE_SERVER_PASSWORD / _USERNAME), never config or the phone; text only;
    the desktop's replies resolve the phone's cards, and what is typed there is mirrored. Typed prompt (2.0.23):
    `session.inbox.enqueued {inboxID, item: {type: user, payload: {text}}}`; the reply: `session.text.ended`."""
    owned_server = False

    def _own_protocol(self) -> bool:
        return False                                 # the server's own /api/info decided v2, not `opencode --version` here

    def _switch(self, version) -> bool:
        return False

    async def _spawn(self) -> bool:
        from .shared import _ExternalServer, owner_fail
        if self.cfg.get("high_risk_warnings", False):
            return owner_fail(self, "owner_risk")
        why = await self._why()
        if why:
            return owner_fail(self, why)
        self.proc = _ExternalServer()
        self.phone_texts: list = []                  # texts posted from the phone, until their inbox event names them
        self.phone_inbox: set = set()
        self.desktop_turn = False
        try:
            self.root = self.cfg["dir"]
            self.agent_rules, self.rules = [], []
            self.connected_at_start = await self._connected()
            self.texts_seen, self.identity_sent, self.step_tokens = set(), {}, None
            await self._attach()
            from .main_opencode_hook import prepare
            # Installed for the next native load; never a global reload, and not waited for: the plugin reports once, when OpenCode
            # loads it, so a restarted Agent J never hears it again (ADR-579: main_thread says guard_pending until it does).
            await prepare(self)
            self.connected = asyncio.Event()
            self._bg(self._events(self.proc))
            await asyncio.wait_for(self.connected.wait(), CONNECT_WAIT)
        except (OSError, ValueError, HTTPError, asyncio.TimeoutError):
            return owner_fail(self, "owner_open")
        self.failed_start = False
        self.host.st.log("agent_attach", agent=self.kind, protocol="v2", owner=True)
        return True

    async def _why(self):
        """Why this server and session cannot be attached now; None = they can."""
        from .opencode_start import _answers
        return await _answers(self.client, str(self.cfg.get("shared_session_id") or ""), None, self.cfg["dir"])

    async def _attach(self) -> None:
        """Exactly the session the owner named (_why has checked it) — never a new one, never a PATCH."""
        sid = self.cfg["shared_session_id"]
        st, s = await self.client.request("GET", f"/api/session/{quote(sid)}")
        s = _data(s)
        if st != 200 or not isinstance(s, dict):
            raise HTTPError("session unavailable")
        self.session_model = s.get("model") if isinstance(s.get("model"), dict) else None
        self.sid = sid
        self.host.st.set_agent_session(self.kind, sid)
        self.meter(model=self.cur_model(), model_name=self.model_name(self.cur_model()))  # native shared session, not stale config

    async def _session_ok(self) -> bool:
        return self.sid is not None

    async def _model(self) -> None:
        return None                                  # the owner's session keeps the owner's model

    async def _creds_check(self) -> None:
        return None                                  # never restart a server Agent J did not start

    async def command(self, name, arg):
        await self._initial()
        from .shared import owner_refusal
        if name in ("compact", "context", "cost", "usage", "status", "help"):
            res = await super().command(name, arg)
            if name == 'compact' and res.kind == 'ok':
                self.meter(ctx=None)
                with contextlib.suppress(OSError, ValueError, HTTPError, asyncio.TimeoutError):
                    await self.context_meter(include_quota=False)
            return res
        return owner_refusal(self)

    async def apply_model(self, model, effort, default=False):
        return "unsupported"

    async def turn(self, text: str) -> None:
        if not await self._initial():
            return
        if self._transport_ready() and await self._why():
            await self._kill(self.proc)              # another port or password, or the session is gone: _spawn says which, nothing is sent
        if not await self._ensure_started():
            return
        self.phone_texts.append(text)
        self.desktop_end_if_open()
        return await super().turn(text)

    def desktop_end_if_open(self, *, native_complete=False) -> None:
        if self.desktop_turn:
            self.desktop_turn = False
            self.desktop_execution_started = False
            self.host.desktop_end(native_complete=native_complete)

    def on_event(self, ev: dict) -> None:
        t = ev.get("type")
        p = ev.get("data") if isinstance(ev.get("data"), dict) else {}
        mine = self.sid is not None and p.get("sessionID") == self.sid
        if t == "session.inbox.enqueued" and mine:
            item = p.get("item") if isinstance(p.get("item"), dict) else {}
            text = (item.get("payload") or {}).get("text") if isinstance(item.get("payload"), dict) else None
            iid = p.get("inboxID")
            if item.get("type") == "user" and isinstance(text, str) and iid not in self.phone_inbox:
                if text in self.phone_texts:
                    self.phone_texts.remove(text)
                    self.phone_inbox.add(iid)
                else:
                    from .transcript_input import human_input
                    from . import provenance
                    if not human_input(item, [], text):
                        self.out_src = provenance.normalize(None)
                        return
                    self.desktop_end_if_open()
                    self.desktop_turn = True
                    self.desktop_execution_started = False
                    self.out_src = provenance.terminal_input(item, [], text)
                    self.host.desktop_input(public_text(text), source=self.out_src)
            return
        if t in ("permission.replied", "form.replied", "form.cancelled"):
            # The desktop is a legitimate native approver: resolve the phone's card, never call it tampering.
            rid = p.get("requestID") or p.get("formID") or p.get("id")
            for pending in (self.pending, self.questions):
                f = pending.get(rid)
                if f and not f.done():
                    f.set_result(True)
            self.q_sent.pop(rid, None)
            return
        if t == "session.updated":
            return                                   # the owner may change their own session's rules
        super().on_event(ev)
        if mine and self.desktop_turn and not (self.turn_done and not self.turn_done.is_set()):
            if t == "session.execution.started":
                self.desktop_execution_started = True
            elif t in END:
                succeeded = t == "session.execution.succeeded"
                if not succeeded or getattr(self, "desktop_execution_started", False):
                    self.desktop_end_if_open(native_complete=succeeded)

    def _text(self, key: str, text) -> None:
        if key in self.texts_seen or not isinstance(text, str) or not text.strip():
            return
        self.texts_seen.add(key)
        if self.quiet:
            return  # native compaction summaries are not owner-facing replies
        text = public_text(strip_reasoning(text))
        if not text:
            return
        if self.desktop_turn and not (self.turn_done and not self.turn_done.is_set()):
            self.host.desktop_text(text)
        else:
            self.host.agent_text(text)

    async def _kill(self, p) -> None:
        from .shared import _ExternalServer
        if not isinstance(p, _ExternalServer):
            return await super()._kill(p)
        p.returncode = 0                             # connection disposal only, never the owner's process
        if self.proc is p:
            self.proc = None

    async def halt(self, clear_queue=True):
        busy = self.status == "working"
        if clear_queue:
            while not self.q.empty():
                item = self.q.get_nowait()
                if getattr(self.host, "queue_dropped", None):
                    self.host.queue_dropped(item)
        from .shared import opencode_cannot_stop, owner_opencode_turn
        owner = (clear_queue or self.halt_quiet) and owner_opencode_turn(self)   # a person asked, not a task making room
        await self.interrupt_request(self.proc)
        if self.turn_done:
            self.turn_done.set()
        if owner:
            self.cannot_halt(opencode_cannot_stop(self))
        return busy
