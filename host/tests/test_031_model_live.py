"""0.31.0 model routes against a local stand-in upstream: the request each route builds (address, authentication header,
client name, model id), where the key may appear, and how refusals are classified. No real provider is contacted."""
import _hermetic  # noqa: F401
import asyncio
import http.client
import http.server
import json
import os
import tempfile
import threading
import unittest
import urllib.request
from dataclasses import replace
from pathlib import Path
from unittest import mock

from agentj import agentsrelay_dispatch, agentsrelay_health, usage
from agentj.bots import network, provider as bp
from agentj.bots.store import BotError
from agentj.core import llm, presets

SENTINEL = "model-live-" + "synthetic-value-" * 3
USER = [{"role": "system", "content": "rules"}, {"role": "user", "content": "hi"}]
CLAUDE_CURRENT = {"claude-fable-5-2", "claude-mythos-5-2", "claude-opus-5-6", "claude-sonnet-5-6", "claude-opus-5-5",
                  "claude-sonnet-5-5", "claude-haiku-5-5"}
REPLY = {
    "openai-chat": {"choices": [{"message": {"role": "assistant", "content": "OK"}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 3, "completion_tokens": 1}},
    "openai-responses": {"status": "completed", "usage": {"input_tokens": 3, "output_tokens": 1},
                         "output": [{"type": "message", "role": "assistant",
                                     "content": [{"type": "output_text", "text": "OK"}]}]},
    "anthropic-messages": {"type": "message", "role": "assistant", "stop_reason": "end_turn",
                           "content": [{"type": "text", "text": "OK"}], "usage": {"input_tokens": 3, "output_tokens": 1}},
}
ROUTE = {"openai-chat": "/chat/completions", "openai-responses": "/responses", "anthropic-messages": "/messages"}


def every_preset():
    for name in presets.data()["order"]:
        for model in presets.providers()[name]["models"]:
            yield replace(presets.resolve(f"{name}/{model}", environ={}), fallback=())


class CoreRoutes(unittest.TestCase):
    def call(self, preset, status=200, body=None):
        seen = []

        def transport(url, headers, raw, timeout):
            seen.append((url, headers, json.loads(raw)))
            return status, json.dumps(REPLY[preset.protocol] if body is None else body).encode()

        try:
            out = llm.chat(preset, USER, environ={preset.key_env: SENTINEL}, transport=transport, max_tokens=8,
                           sleep=lambda _: None)
        except llm.LLMError as e:
            out = e
        return out, seen

    def test_every_preset_model_builds_its_own_request(self):
        count = 0
        for p in every_preset():
            with self.subTest(route=p.name):
                out, seen = self.call(p)
                self.assertEqual(out["text"], "OK")
                self.assertEqual(out["usage"], {"input": 3, "output": 1})
                (url, headers, body), = seen
                self.assertEqual(url, p.base_url + ROUTE[p.protocol])
                self.assertTrue(url.startswith("https://"))
                self.assertEqual(body["model"], p.model)
                self.assertEqual(headers["User-Agent"], "agentj-core/1")
                secret = {k: v for k, v in headers.items() if SENTINEL in v}
                if p.protocol == "anthropic-messages" and p.auth == "x-api-key":
                    self.assertEqual(secret, {"x-api-key": SENTINEL})
                    self.assertEqual(headers["anthropic-version"], "2023-06-01")
                else:
                    self.assertEqual(secret, {"Authorization": "Bearer " + SENTINEL})
                self.assertNotIn(SENTINEL, url + json.dumps(body))
                limit = {"openai-chat": "max_tokens", "openai-responses": "max_output_tokens",
                         "anthropic-messages": "max_tokens"}[p.protocol]
                self.assertEqual(body[limit], 8)
                if p.protocol == "openai-responses":
                    self.assertIs(body["store"], False)
                count += 1
        self.assertGreaterEqual(count, 25)

    def test_refusals_are_classified_the_same_on_every_protocol(self):
        table = ((401, "auth", 1), (403, "auth", 1), (400, "bad_request", 1), (404, "model", 1),
                 (429, "rate_limit", 4), (500, "server", 4), (529, "server", 4))
        for name in ("agentsrelay", "agentsrelay-responses", "openai", "anthropic", "ark-coding-plan"):
            p = replace(presets.resolve(name, environ={}), fallback=())
            for status, kind, attempts in table:
                with self.subTest(route=name, status=status):
                    out, seen = self.call(p, status, {"error": {"message": "refused"}})
                    self.assertIsInstance(out, llm.LLMError)
                    self.assertEqual((out.kind, out.status, len(seen)), (kind, status, attempts))
                    self.assertNotIn(SENTINEL, out.detail)

    def test_edge_ban_page_is_an_auth_refusal_and_keeps_no_key(self):
        # AgentsRelay's edge answers a client without a recognised name with 403 "error code: 1010" (plain text).
        p = replace(presets.resolve("agentsrelay", environ={}), fallback=())
        seen = []
        with self.assertRaises(llm.LLMError) as e:
            llm.chat(p, USER, environ={p.key_env: SENTINEL}, sleep=lambda _: None,
                     transport=lambda *a: seen.append(1) or (403, b"error code: 1010"))
        self.assertEqual((e.exception.kind, e.exception.status, len(seen)), ("auth", 403, 1))

    def test_no_key_means_no_request(self):
        seen = []
        for p in every_preset():
            with self.assertRaises(llm.LLMError) as e:
                llm.chat(p, USER, environ={}, transport=lambda *a: seen.append(a) or (200, b"{}"))
            self.assertEqual(e.exception.detail, "no key")
        self.assertEqual(seen, [])


class ModelTable(unittest.TestCase):
    def test_claude_rows_are_the_current_family_and_priced(self):
        rows = set(presets.providers()["anthropic"]["models"])
        self.assertEqual(rows, CLAUDE_CURRENT)
        for model in rows:
            self.assertIn(model, usage.PRICES)
        self.assertEqual(bp.VENDORS["anthropic"][4], "claude-haiku-5-5")

    def test_roles_and_fallbacks_name_listed_models(self):
        for name, p in presets.providers().items():
            for model in (*p["roles"].values(), *p["fallback"]):
                self.assertIn(model, p["models"], name)

    def test_price_rows_are_complete_and_cache_read_is_cheaper_than_input(self):
        for model, row in usage.PRICES.items():
            self.assertEqual(set(row), set(usage.PRICE_KEYS), model)
            self.assertTrue(0 < row["cr"] < row["in"] < row["out"], model)
            self.assertEqual(usage.norm_model(model), model)


class OnRequestModel(unittest.TestCase):
    """Mythos 5.2 needs an account that was given access (2026-12-04: the QA account's model list lacks it and a real
    smallest request answered 404 not_found). It is no longer offered; an owner who names it still gets it."""
    NAME = "anthropic/claude-mythos-5-2"
    RAW = '{"type":"error","error":{"type":"not_found_error","message":"model: claude-mythos-5-2"}}'

    def test_not_offered_but_still_resolved_priced_and_never_swapped_for_another_model(self):
        row = next(p for p in presets.listing({}) if p["name"] == "anthropic")
        self.assertEqual(set(row["models"]), CLAUDE_CURRENT - {"claude-mythos-5-2"})
        self.assertNotIn("claude-mythos-5-2", (*presets.providers()["anthropic"]["roles"].values(),
                                               *presets.providers()["anthropic"]["fallback"]))
        p = presets.resolve(self.NAME, environ={})
        self.assertEqual((p.model, p.max_output, p.fallback), ("claude-mythos-5-2", 128000, ()))
        self.assertIn("claude-mythos-5-2", usage.PRICES)
        self.assertEqual(presets.resolve("anthropic/claude-fable-5-2", environ={}).fallback, ("claude-sonnet-5-5",))
        seen = []
        with self.assertRaises(llm.LLMError) as e:
            llm.chat(p, USER, environ={p.key_env: SENTINEL}, sleep=lambda _: None,
                     transport=lambda url, h, body, t: seen.append(json.loads(body)["model"]) or (404, self.RAW.encode()))
        self.assertEqual((e.exception.kind, e.exception.status, seen), ("model", 404, ["claude-mythos-5-2"]))

    def turn(self, error, lang=None):
        from agentj import agent
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        work = Path(tmp.name) / "w"
        work.mkdir()

        class St:
            root = Path(tmp.name) / "state"
            sessions = {}

            def agent_session(self, k):
                return self.sessions.get(k)

            def set_agent_session(self, k, v):
                self.sessions[k] = v

            def log(self, *a, **k):
                pass

        class Host:
            st = St()
            preferences = {}

            def __init__(self):
                self.texts = []

            def agent_text(self, t):
                self.texts.append(t)

            def agent_notice(self, t):
                self.texts.append(t)

            def agent_status(self, s):
                pass

        h = Host()
        if lang:
            h.lang = lang

        def call(*a, **k):
            raise error

        with mock.patch("agentj.main_identity.working_root", lambda cfg: Path(cfg["dir"])), \
                mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": SENTINEL}), mock.patch.object(llm, "chat", call), \
                mock.patch("agentj.main_identity.prompt", lambda cfg, k=None: "identity"):
            a = agent.make(h, {"kind": "core", "dir": str(work), "model": self.NAME, "fence": False})
            asyncio.run(a.refresh_models())
            self.assertNotIn(self.NAME, [m["id"] for m in a.models_cache])
            self.assertIn("anthropic/claude-fable-5-2", [m["id"] for m in a.models_cache])
            asyncio.run(a.turn("hello"))
            asyncio.run(a.stop())
        return h.texts

    def test_no_access_is_said_in_plain_words_in_both_languages(self):
        refused = llm.LLMError("model", 404, self.RAW)
        self.assertEqual(self.turn(refused), [FailureIsTheTurnsReply.ZH])
        self.assertEqual(self.turn(refused, "en"), [FailureIsTheTurnsReply.EN])
        for text in self.turn(refused) + self.turn(refused, "en"):
            self.assertFalse(any(x in text for x in ("404", "not_found", "claude-mythos", "{")), text)

    def test_other_failures_keep_their_wording(self):
        for error in (llm.LLMError("server", 500, "x"), llm.LLMError("model", 503, "model unavailable"),
                      llm.LLMError("auth", 401, "x")):
            (text,) = self.turn(error)
            self.assertIn(f"模型服务出错（{error.kind} {error.status}）", text)


class FailureIsTheTurnsReply(unittest.IsolatedAsyncioTestCase):
    """The phone lists a bare system notice under background activity (phone-activity.activityKind: k=sys), so a model
    failure sent as a notice left the owner's own page empty: it looked stuck. On the real Host (its own `_accept`,
    `agent_turn_start`, `agent_turn_end`, history): a turn shown on the owner's page carries the sentence as its reply
    and ends; every other source keeps the notice, and the failure is never proof that the Agent answered."""
    ZH = "这个账号用不了该模型（可能没有权限，或模型已下线），请换一个模型。"
    EN = "This account cannot use this model (no access, or the model was retired). Please choose another model."
    REFUSED = llm.LLMError("model", 404, OnRequestModel.RAW)

    async def asyncSetUp(self):
        from agentj import diskq, history
        from agentj.peer_guard import SecretIndex
        from test_l1 import Phone, _state
        self.tmp = tempfile.TemporaryDirectory()

        async def finish():
            await diskq.aflush()
            self.tmp.cleanup()
        self.addAsyncCleanup(finish)
        self.work = Path(self.tmp.name) / "work"
        self.work.mkdir()
        self.st = _state(self.tmp.name)
        self.st.set_agent_config("core", str(self.work), record_root=False)
        history.set_enabled(self.st, True)
        self.phone = Phone(self.st)
        for target, value in (("agentj.main_identity.working_root", lambda cfg: Path(cfg["dir"])),
                              ("agentj.main_identity.prompt", lambda cfg, k=None: "identity")):
            patcher = mock.patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        for patcher in (mock.patch.object(SecretIndex, "build", return_value=SecretIndex()),
                        mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": SENTINEL})):
            patcher.start()
            self.addCleanup(patcher.stop)

    def host(self, lang="zh"):
        from agentj import agent
        from test_l1 import _host
        h = _host(self.st, [])
        h.lang = lang
        h.agent = agent.make(h, {**h.agent_cfg, "kind": "core", "dir": str(self.work), "model": OnRequestModel.NAME,
                                 "fence": False})
        h.telegram = h.mail = h.wechat = None       # the reply outlets have their own test below
        return h

    async def accepted(self, h, kind=None, source=None, words="hello"):
        """A message through the Host's own `_accept`: a paired phone, or a channel pseudo-session as the channel builds it."""
        from types import SimpleNamespace
        from agentj import provenance, serve
        from test_p313_receipts import sid
        if kind is None:
            s = serve.Session(cid=1, state="ready", device=self.phone.did, pub=self.phone.pub, p33=True,
                              sign_pub=self.st.sign_key(self.phone.did), provenance=provenance.phone())
            h.sessions[1] = s
        else:
            s = SimpleNamespace(device=kind + ":fixture", name=kind, cid=0, source_kind=kind, provenance=source)
        with mock.patch.object(h, "_setup_round_trip", mock.AsyncMock()), \
                mock.patch.object(h, "_model_set_flush", mock.AsyncMock()):
            send = await h._accept(s, words, sid())
        self.assertIs(h.agent.q.get_nowait(), send)
        return send

    def paged(self, h, src, device="fixture"):
        """A page written by a non-device source, as hooks / friends / the MCP connector do: hist_add, then a Send."""
        from agentj import compose
        page = h.hist_add(src, "", "open")
        return compose.Send(device, "s" * 22, page["id"], text=src["text"])

    async def failed_turn(self, h, send, error=None):
        def refuse(*a, **k):
            raise error or self.REFUSED
        h.agent.cur_send = send
        before = set(h.hist.turns)
        h.agent_turn_start(send.text, send)
        with mock.patch.object(llm, "chat", refuse):
            await h.agent.turn(send.text)
        failed = h.cur_failed
        h.agent_turn_end()
        h.agent.cur_send = None
        extra = [t for i, t in h.hist.turns.items() if i not in before and i != send.turn]
        return h.hist.get(send.turn), extra, failed

    async def test_phone_turn_gets_exactly_one_reply_and_really_ends(self):
        for lang, said in (("zh", self.ZH), ("en", self.EN)):
            with self.subTest(lang=lang):
                h = self.host(lang)
                page, extra, failed = await self.failed_turn(h, await self.accepted(h))
                self.assertEqual((page["src"]["k"], page["reply"]["text"], page["end"]), ("phone", said, "failed"))
                self.assertEqual([t["src"]["k"] for t in extra], [], "no separate system page")
                self.assertTrue(failed)
                self.assertIsNone(h.cur_turn)                                      # agent_turn_end ran to its end
                self.assertEqual(h._fallback_error, said)                          # the failover diagnosis still gets it

    async def test_desktop_turn_is_an_owner_page_too(self):
        h = self.host()
        page, extra, _ = await self.failed_turn(h, self.paged(h, {"k": "host", "name": "Agent J 主机", "text": "hello"}))
        self.assertEqual((page["reply"]["text"], page["end"], extra), (self.ZH, "failed", []))

    async def test_rate_limit_server_and_key_failures_take_the_same_path(self):
        for error in (llm.LLMError("rate_limit", 429, "x"), llm.LLMError("server", 503, "x"), llm.LLMError("auth", 401, "x")):
            with self.subTest(kind=error.kind):
                h = self.host()
                page, extra, _ = await self.failed_turn(h, await self.accepted(h), error)
                self.assertIn(f"模型服务出错（{error.kind} {error.status}）", page["reply"]["text"])
                self.assertEqual((page["src"]["k"], page["end"], extra), ("phone", "failed", []))

    async def test_only_owner_pages_are_on_the_list_every_other_source_keeps_the_notice(self):
        # Sources are built where the product builds them: `_accept` rewrites k for channel pseudo-sessions; hooks use
        # hooks.input_source; friends / same-owner devices and the MCP connector write the page shapes of
        # same_owner.py and external_mcp.py. A deny-list in place of the allow-list turns several of these red.
        from agentj import hooks, provenance
        channels = (("telegram", provenance.telegram_owner(7), "telegram"),
                    ("telegram", provenance.telegram_group(-9, 8, "proxy", 7), "telegram"),   # a group member
                    ("email", provenance.email_guest("guest@example.com"), "email"),
                    ("wechat", provenance.wechat_owner(), "wechat"),
                    ("external_mcp", provenance.external_mcp("fixture"), "external_mcp"))
        pages = (hooks.input_source({"name": "deploy"}, {"enc": "utf8", "body": "hello"}),
                 {"k": "agent", "via": "same-owner", "name": "friend", "text": "hello", "friend": "f" * 16, "mid": "m1"},
                 {"k": "task", "via": "same-owner", "name": "my laptop", "text": "hello", "friend": "f" * 16, "mid": "m2"},
                 {"k": "agent", "via": "mcp", "name": "API", "text": "hello"},
                 {"k": "task", "text": "hello"}, {"k": "auto", "text": "hello"}, {"k": "friend_report", "text": "hello"})
        seen = set()
        for kind, source, k in channels:
            with self.subTest(channel=kind, role=source["role"]):
                h = self.host()
                send = await self.accepted(h, kind, source)
                self.assertEqual(h.hist.get(send.turn)["src"]["k"], k)             # the Host rewrote it, not this test
                page, extra, failed = await self.failed_turn(h, send)
                self.assertEqual((page["reply"]["text"], [(t["src"]["k"], t["reply"]["text"]) for t in extra], failed),
                                 ("", [("sys", self.ZH)], True))
                seen.add(k)
        for src in pages:
            with self.subTest(page=src["k"], via=src.get("via")):
                h = self.host()
                page, extra, failed = await self.failed_turn(h, self.paged(h, dict(src)))
                self.assertEqual((page["reply"]["text"], [(t["src"]["k"], t["reply"]["text"]) for t in extra], failed),
                                 ("", [("sys", self.ZH)], True))
                seen.add(src["k"])
        self.assertEqual(seen, {"telegram", "email", "wechat", "external_mcp", "agent", "task", "auto", "friend_report"})

    async def test_no_page_keeps_the_notice(self):
        from agentj import compose
        h = self.host()
        page, extra, failed = await self.failed_turn(h, compose.Send("bot", "s" * 22, 0, text="hello"))   # turn 0: no page
        self.assertIsNone(page)
        self.assertEqual([(t["src"]["k"], t["reply"]["text"]) for t in extra], [("sys", self.ZH)])

    async def test_the_failure_sentence_is_not_proof_that_the_agent_answered(self):
        from agentj import rescue_repair
        h = self.host()
        h.agent_said_at = 5.0
        await self.failed_turn(h, await self.accepted(h))
        self.assertEqual(h.agent_said_at, 5.0)
        # the rescue probe queued behind an owner turn that fails: it must not read that page's sentence as an answer
        h2 = self.host()
        send = await self.accepted(h2)
        ticks, pending = iter(range(100)), [send]

        async def nap(_):
            if pending:
                await self.failed_turn(h2, pending.pop())
        with mock.patch.object(h2.agent, "submit", lambda p: None):
            result = await rescue_repair.probe(h2, timeout=3, sleep=nap, clock=lambda: float(next(ticks)))
        self.assertEqual((result["ok"], result["why"]), (False, "no_reply"))
        self.assertEqual(h2.hist.get(send.turn)["reply"]["text"], self.ZH)
        # control: a real reply is still an answer
        h3 = self.host()
        ticks = iter(range(100))

        async def answer(_):
            h3.agent_text("on it")
        with mock.patch.object(h3.agent, "submit", lambda p: None):
            self.assertTrue((await rescue_repair.probe(h3, timeout=3, sleep=answer, clock=lambda: float(next(ticks))))["ok"])

    def test_channel_outlets_take_only_their_own_pages(self):
        # The sentence is a reply on a phone / host page; telegram, mail and WeChat each send only a page of their own k.
        from agentj import mail, telegram, wechat
        outlets = ((telegram, "completed", "telegram", lambda f, t: f.completed(t)),
                   (mail, "_start_reply_job", "email", lambda f, t: f._start_reply_job(t, self.ZH)),
                   (wechat, "completed", "wechat", lambda f, t: f.completed(t)))
        for module, name, own, call in outlets:
            cls = next(c for c in vars(module).values() if isinstance(c, type) and name in vars(c))
            for k in ("phone", "host"):
                with self.subTest(outlet=module.__name__, page=k):
                    fake = mock.MagicMock()
                    fake.closed = False
                    fake.enabled.return_value = True
                    getattr(cls, name)(fake, *([{"id": 3, "src": {"k": k, "text": "hello"}, "end": "failed",
                                                 "reply": {"text": self.ZH}}] + ([self.ZH] if name == "_start_reply_job" else [])))
                    self.assertLessEqual({c[0] for c in fake.mock_calls}, {"enabled"}, "nothing was sent or prepared")
            fake = mock.MagicMock()
            fake.closed = False
            fake.enabled.return_value = True
            try:                                    # control: the outlet does go on for a page of its own kind
                getattr(cls, name)(fake, *([{"id": 3, "src": {"k": own, "text": "hello"}, "end": "done",
                                             "reply": {"text": "ok"}}] + (["ok"] if name == "_start_reply_job" else [])))
            except Exception:  # noqa: BLE001 — the stand-in is not a working channel; getting past the gate is the point
                pass
            self.assertGreater(len({c[0] for c in fake.mock_calls} - {"enabled"}), 0, module.__name__)


class BotRoutes(unittest.TestCase):
    SHAPE = {"chat": ("/chat/completions", "Authorization", {"choices": [{"message": {"content": "OK"}}],
                                                             "usage": {"prompt_tokens": 3, "completion_tokens": 1}}),
             "responses": ("/responses", "Authorization", REPLY["openai-responses"]),
             "anthropic": ("/messages", "x-api-key", REPLY["anthropic-messages"])}

    def test_every_vendor_preset_builds_its_own_request(self):
        for vendor, row in bp.VENDORS.items():
            with self.subTest(vendor=vendor):
                model, api = bp.vendor_route(vendor, None)
                p = bp._valid(row[2], model, api, SENTINEL, vendor)
                path, header, reply = self.SHAPE[api]
                seen = []

                def transport(url, method, body, headers, **kw):
                    seen.append((url, method, body, headers, kw))
                    return reply

                out = bp.invoke(p, USER, max_output=8, transport=transport)
                (url, method, body, headers, kw), = seen
                self.assertEqual((url, method), (row[2] + path, "POST"))
                self.assertEqual((out.text, out.usage, body["model"]), ("OK", 4, row[4]))
                self.assertEqual({k for k, v in headers.items() if SENTINEL in v}, {header})
                self.assertEqual(headers[header], SENTINEL if api == "anthropic" else "Bearer " + SENTINEL)
                self.assertNotIn(SENTINEL, url + json.dumps(body))
                self.assertEqual(body["max_output_tokens" if api == "responses" else "max_tokens"], 8)
                self.assertNotIn(SENTINEL, repr(p) + json.dumps(p.public()))
                self.assertFalse(bp.coding_plan(row[2]), "a support bot never runs on a plan address")

    def test_relay_preset_default_is_a_model_the_relay_lists_and_a_saved_gone_one_moves(self):
        # 2026-12-04, real model list of the relay: gpt-5.4 / gpt-5.4-mini / gpt-6.1-sol; no gpt-5-mini, no gpt-6.1-terra.
        self.assertEqual(bp.VENDORS["agentsrelay"][4], bp.RELAY_BOT_MODEL)
        self.assertIn(bp.RELAY_BOT_MODEL, presets.providers()["agentsrelay"]["models"])
        self.assertEqual(bp.vendor_route("agentsrelay", None), (bp.RELAY_BOT_MODEL, "chat"))
        self.assertEqual(bp.vendor_route("agentsrelay", "gpt-5-mini"), (bp.RELAY_BOT_MODEL, "chat"))
        self.assertEqual(bp.vendor_route("agentsrelay", "gpt-6.1-sol"), ("gpt-6.1-sol", "chat"))
        self.assertEqual(bp.vendor_route("openrouter", "gpt-5-mini"), ("gpt-5-mini", "chat"))
        self.assertEqual(bp.vendor_route("openai", "gpt-5-mini"), ("gpt-6.1-terra", "responses"))

    def test_real_transport_names_the_client_and_hides_the_upstream_answer(self):
        sent = []

        class Response:
            status = 200

            def read(self, n):
                return b'{"ok": true}'

        class Connection:
            def __init__(self, hostname, ip, port, timeout):
                sent.append([hostname, ip])

            def request(self, method, path, body=None, headers=None):
                sent[-1] += [method, path, dict(headers)]

            def getresponse(self):
                return Response()

            def close(self):
                pass

        addr = [(2, 1, 6, "", ("93.184.216.34", 443))]
        with mock.patch.object(network, "PinnedHTTPS", Connection), \
                mock.patch.object(network.socket, "getaddrinfo", return_value=addr):
            self.assertEqual(network.request_json("https://agentsrelay.net/v1/chat/completions", "POST", {"a": 1},
                                                  {"Authorization": "Bearer " + SENTINEL}), {"ok": True})
            host, ip, method, path, headers = sent[0]
            self.assertEqual((host, ip, method, path), ("agentsrelay.net", "93.184.216.34", "POST", "/v1/chat/completions"))
            self.assertEqual(headers["User-Agent"], "agentj-bots/1")
            self.assertEqual(headers["Content-Type"], "application/json")
            for status in (401, 403, 404, 429, 500):
                Response.status = status
                with self.assertRaises(BotError) as e:
                    network.request_json("https://agentsrelay.net/v1/chat/completions", "POST", {"a": 1},
                                         {"Authorization": "Bearer " + SENTINEL})
                self.assertEqual(str(e.exception.args[0]), f"upstream_http_{status}")
                self.assertNotIn(SENTINEL, repr(e.exception))

    def test_private_or_plain_addresses_never_get_the_key(self):
        with mock.patch.object(network, "PinnedHTTPS", side_effect=AssertionError("connected")):
            with mock.patch.object(network.socket, "getaddrinfo", return_value=[(2, 1, 6, "", ("192.0.2.8", 443))]):
                with self.assertRaisesRegex(BotError, "unsafe_address"):
                    network.request_json("https://agentsrelay.net/v1/models", headers={"Authorization": SENTINEL})
            with self.assertRaisesRegex(BotError, "unsafe_url"):
                network.request_json("http://agentsrelay.net/v1/models", headers={"Authorization": SENTINEL})


class RelayHealth(unittest.TestCase):
    """The connectivity check posts to AgentsRelay through urllib; without a client name of its own urllib announces
    itself as `Python-urllib/<version>`, which the provider's edge refuses with 403 (error code 1010) whatever the key."""

    def wire(self, status=200, body=None):
        seen = []
        reply = REPLY["openai-responses"] if body is None else body

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(handler):
                seen.append((handler.path, dict(handler.headers),
                             json.loads(handler.rfile.read(int(handler.headers["Content-Length"])))))
                banned = handler.headers.get("User-Agent", "").startswith("Python-urllib")
                handler.send_response(403 if banned else status)
                handler.end_headers()
                handler.wfile.write(b"error code: 1010" if banned else json.dumps(reply).encode())

            def log_message(self, *a):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        class Local(http.client.HTTPConnection):
            def __init__(conn, host, timeout=8, **kw):
                self.assertEqual(host, "agentsrelay.net")
                super().__init__("127.0.0.1", server.server_port, timeout=timeout)

        profile = agentsrelay_dispatch._RelayProfile("agentj_relay_" + "a" * 32, "https://agentsrelay.net/v1", "gpt-5.4-mini")
        with mock.patch("agentj.agent_codex.primary_environment", return_value={"AGENTSRELAY_OPENAI_KEY": SENTINEL}), \
                mock.patch.object(urllib.request.HTTPSHandler, "https_open", lambda h, r: h.do_open(Local, r)):
            result = agentsrelay_health.check(agentsrelay_health.prepare(profile), lambda: True)
        return result, seen

    def test_check_names_its_client_so_the_edge_lets_it_through(self):
        result, seen = self.wire()
        (path, headers, body), = seen
        self.assertFalse(headers["User-Agent"].startswith("Python-urllib"), headers["User-Agent"])
        self.assertEqual(result, {"ok": True, "health": "verified_now"})
        self.assertEqual((path, body["model"], body["max_output_tokens"]), ("/v1/responses", "gpt-5.4-mini", 8))
        self.assertEqual({k for k, v in headers.items() if SENTINEL in v}, {"Authorization"})

    def test_refusal_stays_closed_metadata(self):
        for status in (401, 403, 429, 500):
            result, seen = self.wire(status, {"error": {"message": "private-" + SENTINEL}})
            self.assertEqual((result, len(seen)), ({"ok": False, "health": "provider_refused"}, 1))


if __name__ == "__main__":
    unittest.main()
