"""vr-claude56-1222: Opus 5.6 / Sonnet 5.6 on the phone, on both sides of Claude Code 2.1.354 (the `opus` alias means 5.5
before it, 5.6 from there on). Lists and receipts below are what 2.1.337 and 2.1.354 answered on a scratch HOME; no network."""
import _hermetic  # noqa: F401,I001
import asyncio
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from agentj import claude_statusline, doctor, quota_resume, shared, shared_modelswitch as ms, usage
from agentj.agent import ClaudeAgent, claude_missing

O56, S56, O55, S55 = "claude-opus-5-6", "claude-sonnet-5-6", "claude-opus-5-5", "claude-sonnet-5-5"


def listing(opus, sonnet, default):
    return {"models": [
        {"value": "default", "resolvedModel": default, "displayName": "Default (recommended)", "description": ""},
        {"value": "opus", "resolvedModel": opus, "displayName": "Opus", "description": ""},
        {"value": "fable", "resolvedModel": "claude-fable-5-2", "displayName": "Fable", "description": ""},
        {"value": "sonnet", "resolvedModel": sonnet, "displayName": "Sonnet", "description": ""},
        {"value": "haiku", "resolvedModel": "claude-haiku-5-5", "displayName": "Haiku", "description": ""}]}


OLD = listing(O55, S55, O55)          # Claude Code 2.1.337
NEW = listing(O56, S56, O56)          # Claude Code 2.1.354
VENDOR = listing("glm-5", "glm-5-air", "glm-5")          # a provider profile that maps the aliases to its own models


class Independent(unittest.TestCase):
    """The default session mode: Claude Code's control protocol."""

    def agent(self, models, **cfg):
        t = tempfile.TemporaryDirectory(prefix="aj-c56-"); self.addCleanup(t.cleanup)
        host = Mock(); host.st.root = Path(t.name); host.lang = "zh"
        host.st.usage_mode = Mock(return_value="metered")
        a = ClaudeAgent(host, {"kind": "claude", "dir": t.name, "language": "zh", **cfg})
        host.set_model.side_effect = lambda m: a.cfg.__setitem__("model", m)
        self.sent = []

        async def control(sub, **kw):
            self.sent.append((sub, kw))
            return models if sub == "list_models" else {}
        a.control, a._ensure = control, AsyncMock(return_value=True)
        a.proc = SimpleNamespace(returncode=None)
        return a, host

    def pill(self, models):
        a, _ = self.agent(models)
        asyncio.run(a.refresh_models())
        return a, [(m["id"], m["name"]) for m in a.models_cache]

    def test_old_claude_code_lists_5_6_by_full_id_after_its_own_rows(self):
        a, got = self.pill(OLD)
        self.assertEqual(got, [("default", "Default (recommended)"), ("opus", "Opus 5.5"), ("fable", "Fable 5.2"),
                               ("sonnet", "Sonnet 5.5"), ("haiku", "Haiku 5.5"), (O56, "Opus 5.6"), (S56, "Sonnet 5.6")])
        self.assertTrue(all(m["efforts"] for m in a.models_cache))

    def test_new_claude_code_keeps_5_5_by_full_id(self):
        _, got = self.pill(NEW)
        self.assertEqual(got, [("default", "Default (recommended)"), ("opus", "Opus 5.6"), ("fable", "Fable 5.2"),
                               ("sonnet", "Sonnet 5.6"), ("haiku", "Haiku 5.5"), (O55, "Opus 5.5"), (S55, "Sonnet 5.5")])

    def test_typed_list_and_pill_offer_the_same_models(self):
        for models in (OLD, NEW):
            a, want = self.pill(models)
            r = asyncio.run(a.cmd_model(""))
            self.assertEqual([(m["id"], m["name"]) for m in r.models], want)
            self.assertFalse(any(m["cur"] for m in r.models), "nothing was chosen: no row claims to be the current one")

    def test_pill_and_command_switch_by_the_full_id_on_both(self):
        for models, ids in ((OLD, (O56, S56)), (NEW, (O55, S55))):
            for mid in ids:
                a, host = self.agent(models)
                asyncio.run(a.refresh_models())
                self.assertIsNone(asyncio.run(a.model_set({"model": mid, "effort": None})))
                self.assertIn(("set_model", {"model": mid}), self.sent)
                host.set_model.assert_called_with(mid)
        for models in (OLD, NEW):
            for mid in (O56, S56, O55, S55):
                a, host = self.agent(models)
                r = asyncio.run(a.cmd_model(mid))
                self.assertNotEqual(r.kind, "error", r.text)
                self.assertEqual(self.sent, [("set_model", {"model": mid})], "the id goes out as it is, no alias")
                self.assertEqual(a.cur_model(), mid)

    def test_model_chosen_by_full_id_stays_marked_after_the_update(self):
        for models in (OLD, NEW):
            a, _ = self.agent(models, model=O56)
            r = asyncio.run(a.cmd_model(""))
            self.assertIn("Opus 5.6", [m["name"] for m in r.models if m["cur"]])
            self.assertNotIn("Opus 5.5", [m["name"] for m in r.models if m["cur"]])

    def test_another_vendor_behind_the_aliases_gets_no_claude_rows(self):
        _, got = self.pill(VENDOR)
        self.assertEqual([i for i, _ in got], ["default", "opus", "fable", "sonnet", "haiku"])
        self.assertEqual(claude_missing([]), [])

    def test_a_dated_id_is_the_model_it_names(self):
        dated = listing(O55 + "-20260501", S55 + "-20260501", O55 + "-20260501")
        a, got = self.pill(dated)
        self.assertEqual([n for _, n in got], ["Default (recommended)", "Opus 5.5", "Fable 5.2", "Sonnet 5.5", "Haiku 5.5",
                                               "Opus 5.6", "Sonnet 5.6"], "every version once")
        a, _ = self.agent(dated, model=O55)
        r = asyncio.run(a.cmd_model(""))
        self.assertEqual([m["id"] for m in r.models if m["cur"]], ["default", "opus"], "chosen by its undated id: still marked")
        both = {"models": [*OLD["models"][:2], {"value": "opus[1m]", "resolvedModel": O56 + "[1m]", "displayName": "Opus (1M context)"}]}
        self.assertIn(O56, [i for i, _ in self.pill(both)[1]], "the 1M row is another choice than the plain one")

    def test_a_cloud_channels_ids_are_read_but_never_guessed(self):
        """Bedrock, Vertex and gateways spell ids their own way, and which versions they serve is not known here."""
        for form in ("us.anthropic.%s-v1:0", "global.anthropic.%s-20260501-v1:0", "anthropic.%s", "%s@20260501", "anthropic/%s"):
            for fable in ("claude-fable-5-2", form % "claude-fable-5-2"):        # one row left in the official spelling proves nothing
                with self.subTest(form=form, fable=fable):
                    models = listing(form % O55, form % S55, form % O55)
                    models["models"][2]["resolvedModel"] = fable
                    models["models"][4]["resolvedModel"] = "claude-haiku-5-5"
                    models["models"].append({"value": S56, "resolvedModel": S56, "displayName": "Sonnet 5.6"})      # the owner's own extra row
                    a, got = self.pill(models)
                    self.assertEqual(got, [("default", "Default (recommended)"), ("opus", "Opus 5.5"), ("fable", "Fable 5.2"),
                                           ("sonnet", "Sonnet 5.5"), ("haiku", "Haiku 5.5"), (S56, "Sonnet 5.6")])
                    r = asyncio.run(a.cmd_model(""))
                    self.assertEqual([(m["id"], m["name"]) for m in r.models], got)

    def test_nothing_is_switched_or_saved_by_listing(self):
        a, host = self.agent(OLD)
        asyncio.run(a.refresh_models()); asyncio.run(a.cmd_model(""))
        self.assertEqual({s for s, _ in self.sent}, {"list_models"})
        host.set_model.assert_not_called()
        self.assertIsNone(a.cur_model())


class Terminal:
    """The owner's Claude Code terminal, as far as `/model` goes. `/model <full id>` saves the default like the real one."""

    def __init__(self, settings, new, running="Opus 5.5", confirm=False, write_after=0.0, says=True):
        self.settings, self.new, self.model, self.effort = settings, new, running, "medium"
        self.confirm, self.write_after, self.says = confirm, write_after, says
        self.mode, self.cursor, self.typed, self.said, self.extra = "prompt", 0, [], "", None
        self.waiting, self.receipt, self.threads = None, None, []

    def rows(self):
        v = "5.6" if self.new else "5.5"
        r = [("Default (recommended)", f"Opus {v} · Best for everyday, complex tasks", f"Opus {v}"),
             ("Opus", f"Opus {v} · Best for everyday, complex tasks", f"Opus {v}"),
             ("Fable", "Fable 5.2 · Most capable", "Fable 5.2"), ("Sonnet", f"Sonnet {v} · Efficient", f"Sonnet {v}"),
             ("Haiku", "Haiku 5.5 · Fastest", "Haiku 5.5")]
        return r + ([(self.extra, "Custom model", self.extra)] if self.extra else [])

    def read(self, binary, pane):
        if self.mode == "picker":
            body = "\n".join(f" {'❯' if i == self.cursor else ' '} {i + 1}. {r[0]}    {r[1]}" for i, r in enumerate(self.rows()))
            return ("Select model\n" + body + f"\n ◐ {dict(xhigh='xHigh').get(self.effort, self.effort.capitalize())} effort ←/→ to adjust\n"
                    " Enter to set as default · s to use this session only · Esc to cancel\n")
        if self.mode == "confirm":
            return "  Switch model?\n  ❯ 1. Yes, switch to X\n    2. No, go back\n"
        return self.said + "────\n❯\xa0\n────\n"            # the real prompt line: a no-break space

    def land(self, full):
        name = {O56: "Opus 5.6", S56: "Sonnet 5.6", O55: "Opus 5.5", S55: "Sonnet 5.5"}[full]
        known = name in [r[2] for r in self.rows()] or name.endswith("5.5")
        self.model = name if known else full             # an older version shows a model it does not know by its id
        self.effort = self.effort if known else "high"   # … and starts it on High
        self.extra = self.model
        self.mode = "prompt"

        def save():
            d = json.loads(self.settings.read_text()) if self.settings.exists() else {}
            self.settings.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.settings.with_suffix(".tmp")
            tmp.write_text(json.dumps({**d, "model": full})); os.replace(tmp, self.settings)
            if self.says:
                self.said = f"❯ /model {full}\n  ⎿ Set model to {self.model} and saved as your default for new sessions\n"
        if self.write_after:
            t = threading.Timer(self.write_after, save); t.start(); self.threads.append(t)
        else:
            save()
        self.report()

    def report(self):
        if self.receipt:
            self.receipt(self.model, self.effort)

    def prompt(self, binary, pane, text):
        self.typed.append(text)
        if text == "/model":
            self.mode, self.cursor = "picker", 0
        elif self.confirm:
            self.mode, self.waiting = "confirm", text.split()[1]
        else:
            self.land(text.split()[1])
        return True

    def keys(self, binary, pane, *names):
        for k in names:
            if self.mode == "picker":
                if k in ("up", "down"):
                    self.cursor += 1 if k == "down" else -1
                elif k in ("left", "right"):              # stops at both ends (2.1.337, 2.1.354)
                    at = ms.EFFORTS.index(self.effort) + (1 if k == "right" else -1)
                    self.effort = ms.EFFORTS[max(0, min(at, len(ms.EFFORTS) - 1))]
                elif k == "esc":
                    self.mode = "prompt"
                elif k == "s":                            # this session only: no settings write
                    self.model, self.mode = self.rows()[self.cursor][2], "prompt"
                    self.report()
        return True


class Shared(unittest.TestCase):
    """Advanced option: the owner's own terminal, its native `/model` picker."""

    def setUp(self):
        t = tempfile.TemporaryDirectory(prefix="aj-c56s-"); self.addCleanup(t.cleanup)
        self.root = Path(t.name); self.state = self.root / "st"; self.state.mkdir()
        self.settings = self.root / "claude" / "settings.json"
        env = patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.root / "claude")}); env.start(); self.addCleanup(env.stop)
        self.st = SimpleNamespace(root=self.state, log=lambda *a, **k: None, write_private=lambda p, b: Path(p).write_bytes(b))

    def terminal(self, new=False, settings=None, **kw):
        if settings is not None:
            self.settings.parent.mkdir(exist_ok=True); self.settings.write_text(json.dumps(settings))
        t = Terminal(self.settings, new, **kw)
        self.addCleanup(lambda: [x.join() for x in t.threads])
        for name, value in (("herdr_bin", lambda: "herdr"), ("locate", lambda s, b: ("w1:p1", "idle")), ("screen", t.read),
                            ("prompt", t.prompt), ("keys", t.keys), ("STEP_S", 0.01)):
            p = patch.object(ms, name, value); p.start(); self.addCleanup(p.stop)
        return t

    def saved(self):
        return json.loads(self.settings.read_text())

    def switch(self, model, effort=None, guard=None, **kw):
        return ms.apply({"pid": 1, "sessionId": "s"}, model, effort, guard=guard or ms.DefaultGuard(self.st), **kw)

    def test_old_terminal_types_the_full_id_and_keeps_the_owners_default(self):
        for before in ({"model": "opus", "theme": "dark"}, {"theme": "dark"}, {"model": S55}):
            for mid, full in (("opus-5.6", O56), ("sonnet-5.6", S56)):
                t = self.terminal(settings=before)
                r = self.switch(mid)
                self.assertEqual((r["result"], r["picked"]), (ms.SENT, mid), r)
                self.assertEqual(t.typed, ["/model", "/model " + full])
                self.assertEqual(ms.key_of(ms.id_name(t.model)), mid, "the running session has the new model")
                self.assertEqual(self.saved(), before)
                self.assertFalse(ms.DefaultGuard(self.st).path.exists())

    def test_new_terminal_picks_5_6_itself_and_types_only_5_5(self):
        t = self.terminal(new=True, settings={"model": "opus"}, running="Opus 5.6")
        self.assertEqual(self.switch("sonnet-5.6")["result"], ms.SENT)
        self.assertEqual((t.typed, t.model), (["/model"], "Sonnet 5.6"))
        self.assertEqual(self.switch("opus-5.5")["result"], ms.SENT)
        self.assertEqual((t.typed[1:], t.model), (["/model", "/model " + O55], "Opus 5.5"))
        self.assertEqual(self.saved(), {"model": "opus"})

    def test_effort_is_set_for_this_session_after_the_model(self):
        for effort in ("low", "medium", "high", "max"):
            t = self.terminal(settings={"model": "opus"})
            r = self.switch("opus-5.6", effort)
            self.assertEqual(r["result"], ms.SENT, r)
            self.assertEqual((t.model, t.effort), (O56, effort))
            self.assertEqual(self.saved(), {"model": "opus"})
            self.assertNotIn("Opus 5.6", r["rows"], "only the terminal's own list is learned")

    def test_slow_save_is_waited_for_and_undone(self):
        self.terminal(settings={"model": "opus"}, write_after=1.0)
        self.assertEqual(self.switch("opus-5.6")["result"], ms.SENT)
        self.assertEqual(self.saved(), {"model": "opus"})

    def test_five_six_already_the_default_stays_the_default(self):
        self.terminal(settings={"model": O56})
        self.assertEqual(self.switch("opus-5.6")["result"], ms.SENT)
        self.assertEqual(self.saved(), {"model": O56})

    def test_no_settings_file_ends_without_a_default(self):
        self.terminal()
        self.assertEqual(self.switch("opus-5.6")["result"], ms.SENT)
        self.assertNotIn("model", self.saved())

    def test_settings_that_cannot_be_put_back_are_not_risked(self):
        t = self.terminal(settings={})
        self.settings.write_text("{ broken")
        r = self.switch("opus-5.6")
        self.assertEqual((r["result"], r["why"], t.typed), (ms.FAILED, "settings_unreadable", ["/model"]))
        self.assertEqual(self.settings.read_text(), "{ broken")

    def test_question_stays_the_owners_and_a_later_yes_is_undone_after_a_restart(self):
        t = self.terminal(settings={"model": "opus"}, confirm=True)
        r = self.switch("opus-5.6")
        self.assertEqual((r["result"], r["why"], t.mode), (ms.BLOCKED, "model_confirmation", "confirm"))
        again = ms.DefaultGuard(self.st)                  # serve restarted; the owner answers only now
        self.assertFalse(again.restore())
        t.land(t.waiting)
        self.assertEqual(self.saved(), {"model": O56})
        self.assertTrue(again.restore())
        self.assertEqual((self.saved(), t.model), ({"model": "opus"}, O56))
        self.assertTrue(again.clear)

    def test_the_owners_own_later_choice_is_never_undone(self):
        for age, want in ((ms.DefaultGuard.TTL + 60, O56), (60, "opus")):      # saved long after the switch / within its window
            self.terminal(settings={"model": "opus"}, confirm=True)
            self.switch("opus-5.6")
            guard = ms.DefaultGuard(self.st)
            note = json.loads(guard.path.read_text())
            self.settings.write_text(json.dumps({"model": O56}))
            os.utime(self.settings, (note["at"] + age,) * 2)
            with patch.object(ms.time, "time", return_value=note["at"] + 10 * ms.DefaultGuard.TTL):   # serve was off meanwhile
                self.assertTrue(guard.restore())
            self.assertEqual(self.saved(), {"model": want})
            self.assertFalse(guard.path.exists())

    def test_without_a_guard_nothing_but_the_picker_is_used(self):
        t = self.terminal(settings={"model": "opus"})
        r = ms.apply({"pid": 1}, "opus-5.6", None)
        self.assertEqual((r["result"], r["why"], t.typed), (ms.FAILED, "row_missing", ["/model"]))

    def agent(self, term, rows=None):
        host = Mock(); host.st.root = self.state; host.lang = "zh"; host.stopped.return_value = False
        host.st.write_private.side_effect = lambda p, b: Path(p).write_bytes(b)
        if rows:
            (self.state / "claude-picker-rows.json").write_text(json.dumps({"v": 2, "rows": rows}))
        a = shared.SharedClaudeAgent(host, {"kind": "claude", "dir": str(self.root), "session_mode": "shared", "language": "zh",
                                            "_workflow_ceo": True})
        a.cfg.pop("_workflow_ceo"); a.cfg["shared_identity"] = False; host.agent = a
        a.session = {"sessionId": "s", "pid": 1}; a.state.status = "idle"
        p = patch.object(claude_statusline, "active", return_value=True); p.start(); self.addCleanup(p.stop)
        d = self.state / "claude-statusline"; d.mkdir(exist_ok=True)

        def receipt(model, effort):
            tmp = d / "s.tmp"
            tmp.write_text(json.dumps({"session_id": "s", "model_name": model, "effort": effort})); os.replace(tmp, d / "s.json")
        term.receipt = receipt
        receipt(term.model, term.effort)
        return a, host

    OLD_ROWS = ["Default (Opus 5.5)", "Opus 5.5", "Fable 5.2", "Sonnet 5.5", "Haiku 5.5"]

    def test_pill_lists_and_switches_to_5_6_on_the_old_terminal(self):
        t = self.terminal(settings={"model": "opus"})
        a, host = self.agent(t, self.OLD_ROWS)
        asyncio.run(a.refresh_models())
        self.assertEqual([m["name"] for m in a.models_cache],
                         ["Opus 5.5", "Fable 5.2", "Sonnet 5.5", "Haiku 5.5", "Opus 5.6", "Sonnet 5.6"])
        self.assertIsNone(asyncio.run(a.model_set({"model": "opus-5.6", "effort": None})))
        self.assertEqual(host.meter_update.call_args.kwargs["model_name"], "Opus 5.6", "never the bare id")
        self.assertEqual(self.saved(), {"model": "opus"})
        host.set_model.assert_not_called()
        asyncio.run(a.refresh_models())
        self.assertEqual([m["name"] for m in a.models_cache].count("Opus 5.6"), 1)

    def test_typed_full_ids_switch_in_both_terminals(self):
        for new in (False, True):
            for full, name in ((O56, "Opus 5.6"), (S56, "Sonnet 5.6"), (O55, "Opus 5.5"), (S55, "Sonnet 5.5")):
                t = self.terminal(new=new, settings={"model": "haiku"}, running="Haiku 5.5")
                a, _ = self.agent(t)
                r = asyncio.run(a.command("model", full))
                self.assertEqual(r.kind, "ok", r.text)
                self.assertIn(name, r.text)
                self.assertEqual(ms.id_name(t.model) or t.model, name)
                self.assertEqual(self.saved(), {"model": "haiku"})

    def test_bare_opus_after_the_update_is_the_terminals_new_opus(self):
        for running in ("Haiku 5.5", "Opus 5.5"):
            t = self.terminal(new=True, settings={"model": "opus"}, running=running)
            a, _ = self.agent(t, self.OLD_ROWS)           # learned before Claude Code was updated
            r = asyncio.run(a.command("model", "opus"))
            self.assertEqual((r.kind, t.model, t.typed), ("ok", "Opus 5.6", ["/model"]), r.text)

    def test_no_evidence_or_another_vendor_offers_nothing_extra(self):
        t = self.terminal(running="glm-5")
        a, _ = self.agent(t, self.OLD_ROWS)
        asyncio.run(a.refresh_models())
        self.assertFalse({"opus-5.6", "sonnet-5.6"} & {m["id"] for m in a.models_cache})

    def test_a_cloud_channels_terminal_is_never_given_an_official_id(self):
        t = self.terminal(settings={"model": "haiku"})
        a, _ = self.agent(t, self.OLD_ROWS)
        f = self.state / "claude-statusline" / "s.json"
        for mid, offered in (("us.anthropic.claude-opus-5-5-v1:0", False), (O55 + "-20260501", True), (O55, True)):
            f.write_text(json.dumps({"session_id": "s", "model": mid, "model_name": "Opus 5.5", "effort": "medium"}))
            asyncio.run(a.refresh_models())
            self.assertEqual("opus-5.6" in {m["id"] for m in a.models_cache}, offered, mid)
            if not offered:
                r = asyncio.run(a.command("model", O56))
                self.assertEqual(r.kind, "error", r.text)
                self.assertNotIn("/model " + O56, t.typed)
        self.assertEqual(self.saved(), {"model": "haiku"})

    def test_real_prompt_line_is_read(self):
        self.assertEqual(ms.input_text("────\n❯\xa0\n────"), "")
        self.assertEqual(ms.input_text("────\n❯\xa0half a sentence\n────"), "half a sentence")

    def test_status_line_names(self):
        self.assertEqual(shared.versioned({"model": O56, "model_name": O56})["model_name"], "Opus 5.6")
        self.assertEqual(shared.versioned({"model": S56 + "[1m]", "model_name": S56 + "[1m]"})["model_name"], "Sonnet 5.6 (1M context)")
        self.assertEqual(shared.versioned({"model": "glm-5", "model_name": "glm-5"})["model_name"], "glm-5")


class Prices(unittest.TestCase):
    MTOK = {"input_tokens": 1_000_000, "output_tokens": 1_000_000}

    def test_5_6_rates(self):
        for mid, i, o in ((O56, 4.0, 20.0), (S56, 2.0, 10.0)):
            p = usage.price_of(mid)
            self.assertEqual((p["in"], p["out"]), (i, o))
            self.assertEqual(usage.estimate(usage.tokens_claude(self.MTOK), p), i + o)
            self.assertEqual(usage.price_of(f"us.anthropic.{mid}"), p)
            self.assertEqual(usage.price_of(mid + "[1m]"), p)

    def result(self, basis):
        return {"type": "result", "usage": self.MTOK, "total_cost_usd": 24.0,
                "modelUsage": {S56: {"outputTokens": 1_000_000, "costUSD": 24.0, "costBasis": basis}}}

    def test_old_claude_codes_guess_is_not_recorded_as_the_cost(self):
        use = usage.from_claude_result(self.result("unknown"))
        self.assertIsNone(use.get("usd"))
        self.assertEqual((use["i"], use["o"]), (1_000_000, 1_000_000))
        self.assertEqual(usage.from_claude_result(self.result("list"))["usd"], 24.0)          # 2.1.354: its own reading

    def test_only_the_turns_own_model_counts(self):
        ev = self.result("unknown")
        self.assertTrue(usage.unknown_cost(ev, S56)); self.assertFalse(usage.unknown_cost(ev, O55))
        self.assertFalse(usage.unknown_cost({}, S56)); self.assertFalse(usage.unknown_cost(ev, None))


class Quota(unittest.TestCase):
    def test_5_6_limits_are_known_by_family(self):
        # 2.1.337 and 2.1.354 name the family, never the version; the event of a refused turn does the same.
        for text, rate, want in (("You've hit your Opus limit · resets 3pm", None, "opus"),
                                 ("You've hit your Sonnet limit · resets 3pm", None, "sonnet"),
                                 ("You've hit your weekly limit · resets 3pm", {"status": "rejected", "rateLimitType": "seven_day_opus"}, "opus"),
                                 ("You've hit your weekly limit · resets 3pm", {"status": "rejected", "rateLimitType": "seven_day_sonnet"}, "sonnet")):
            v = quota_resume.judge("claude", text, rate)
            self.assertIsNotNone(v, text)
            self.assertEqual(v.get("model"), want, v)
        self.assertEqual((quota_resume.SWITCH_TO["opus"], quota_resume.SWITCH_TO["sonnet"]), ("sonnet", "opus"))


class Doctor(unittest.TestCase):
    def check(self, version, **cfg):
        t = tempfile.TemporaryDirectory(prefix="aj-c56d-"); self.addCleanup(t.cleanup)
        exe = Path(t.name) / "claude"; exe.write_text(f"#!/bin/sh\necho '{version} (Claude Code)'\n"); exe.chmod(0o755)
        st = Mock(); st.exists.return_value = True; st.agent_config.return_value = {"kind": "claude", "dir": t.name, **cfg}
        with patch.dict(os.environ, {"AGENTJ_CLAUDE_BIN": str(exe)}), patch("agentj.claude_auth.available", return_value=True):
            return doctor.check_agent_cli(st, {})

    def test_old_version_gets_a_hint_never_a_warning(self):
        for cfg in ({}, {"session_mode": "shared"}):
            old, new = self.check("2.1.337", **cfg), self.check("2.1.354", **cfg)
            self.assertIn("升级到 2.1.354 以上后，opus 别名就是 5.6", old["summary"])
            self.assertEqual((old["status"], new["status"]), ("ok", "ok"))
            self.assertNotIn("2.1.354 以上", new["summary"])
        self.assertNotIn("2.1.354 以上", self.check("3.0.0")["summary"])


if __name__ == "__main__":
    unittest.main()
