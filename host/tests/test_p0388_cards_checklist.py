"""0.30.88 checklist card face (ticket st_o_kcUT8op97g5fU2RcN56g items 1–3, chairman 12-02 「卡片三项都做」).

② `itemToggle`: the paired owner ticks a row done on the card itself (`jcard_item`); the host rewrites only that row's `done`
through `jcards_card_data.set_data` (template check, lock, compare-and-swap, atomic rename).
① `selectionActions`: the owner picks rows (「选择」) and taps a button under them; the host renders its message with
`{{items.ids}}` from ids it shows now (`jcard_select`), the phone puts it on the confirm card.
③ plan B: up to 8 card / 4 item buttons; the phone shows 4 / 2 and the rest under 「更多」. Throw-away state dirs only."""
import _hermetic  # noqa: F401  (first: a throw-away AGENTJ_STATE_DIR for this process)
import asyncio
import copy
import hashlib
import json
import os
import pathlib
import tempfile
import unittest
import unittest.mock
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from agentj import jcards, jcards_card_data, jcards_pkg

AJ = pathlib.Path(__file__).resolve().parents[2]
FAKE_KEY = "AKIA" + "Q3EGRKX7" + "PLM2VN4B"   # an access-key shape privacy.redact must hide
SAMPLE = {"title": "kept", "items": [{"id": "a1", "text": "买牛奶", "done": False},
                                     {"id": "a2", "text": "Pay the bill", "done": True, "note": "kept too"}]}


def checklist_card(**over):
    doc = copy.deepcopy(json.loads((jcards.official_dir("todo") / "card.json").read_text(encoding="utf-8")))
    doc.update({"id": "errands", "name": {"zh": "杂事", "en": "Errands"}, "aliases": []})
    doc.update(over)
    return doc


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


class Base(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(prefix="p0388c-")
        self.addCleanup(t.cleanup)
        self.tmp = pathlib.Path(t.name)
        self.root = self.tmp / "state"
        self.root.mkdir()

    def install(self, doc, sample=SAMPLE):
        folder = self.tmp / ("card-" + doc["id"])
        (folder / "sample").mkdir(parents=True, exist_ok=True)
        (folder / "card.json").write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        body = sample if isinstance(sample, str) else json.dumps(sample, ensure_ascii=False, indent=2) + "\n"
        (folder / "sample" / doc["data"]["file"]).write_text(body, encoding="utf-8")
        r = jcards.apply(self.root, folder)
        self.assertTrue(r["ok"], r)
        return jcards.data_dir(self.root, doc["id"]) / doc["data"]["file"]

    def codes(self, doc):
        return {e["code"] for e in jcards.check(doc)}


class ItemToggleManifest(Base):
    def test_optional_boolean_for_checklist_files_only(self):
        self.assertEqual(jcards.check(checklist_card()), [])
        self.assertEqual(jcards.check(checklist_card(itemToggle=True)), [])
        self.assertEqual(jcards.check(checklist_card(itemToggle=False)), [])
        self.assertIn("item_toggle", self.codes(checklist_card(itemToggle="yes")))
        self.assertIn("item_toggle", self.codes(checklist_card(itemToggle=1)))
        notes = checklist_card(template="notes", data={"file": "n.md"}, itemToggle=True)
        notes.pop("itemActions", None)
        self.assertIn("item_toggle", self.codes(notes))
        served = checklist_card(itemToggle=True, data={"get": "/items"}, server={"port": 18080})
        self.assertIn("item_toggle", self.codes(served))

    def test_schema_and_plaza_digest(self):
        schema = json.loads(jcards.SCHEMA_PATH.read_text(encoding="utf-8"))
        self.assertEqual(schema["properties"]["itemToggle"]["type"], "boolean")
        self.assertEqual(schema["properties"]["schemaVersion"], {"const": 1})     # a minor, backward-compatible addition
        plain, on = checklist_card(), checklist_card(itemToggle=True)
        self.assertNotIn("itemToggle", jcards_pkg.summary_of(plain))             # old cards keep their approved digest
        self.assertTrue(jcards_pkg.summary_of(on)["itemToggle"])
        self.assertNotEqual(jcards_pkg.digest(plain), jcards_pkg.digest(on))     # the owner reviews the new power
        for lang, word in (("zh", "勾完成"), ("en", "tick items done")):          # … and reads it (security review L3)
            self.assertIn(word, jcards_pkg.summary_text(on, lang, None))
            self.assertNotIn(word, jcards_pkg.summary_text(plain, lang, None))


class ItemTogglePhone(Base):
    def test_off_by_default_the_card_reads_as_before(self):
        self.install(checklist_card())
        got = jcards.phone_get(self.root, "errands", "zh")
        self.assertNotIn("itemToggle", got)
        self.assertNotIn("revision", got)
        r = jcards_card_data.toggle(self.root, "errands", "a1", True, "0" * 64)
        self.assertEqual((r["ok"], r["why"]), (False, "off"))

    def test_tick_rewrites_only_that_row_atomically(self):
        data = self.install(checklist_card(itemToggle=True, itemActions=[
            {"id": "ask", "label": {"zh": "问问", "en": "Ask"}, "prompt": "/agentj-cards {{item.id}} is {{item.done}}"}]))
        before = data.read_bytes()
        got = jcards.phone_get(self.root, "errands", "en")
        self.assertEqual(got["items"][0]["acts"][0]["prompt"], "/agentj-cards a1 is open")
        self.assertEqual((got["itemToggle"], got["revision"]), (True, sha(before)))
        ino = data.stat().st_ino
        r = jcards_card_data.toggle(self.root, "errands", "a1", True, got["revision"], "en")
        after = data.read_bytes()
        self.assertTrue(r["ok"], r)
        self.assertEqual(set(r), {"ok", "id", "item", "done", "revision", "acts"})      # no path, no file name
        self.assertEqual((r["item"], r["done"], r["revision"]), ("a1", True, sha(after)))
        self.assertNotEqual(data.stat().st_ino, ino)                                    # replaced by rename
        self.assertEqual(oct(data.stat().st_mode & 0o777), "0o600")
        doc = json.loads(after)
        self.assertEqual(doc["title"], "kept")
        self.assertEqual(doc["items"][0], {"id": "a1", "text": "买牛奶", "done": True})
        self.assertEqual(doc["items"][1], SAMPLE["items"][1])
        self.assertTrue(after.endswith(b"\n") and b'\n  "items"' in after)            # the file keeps its layout
        self.assertEqual(r["acts"][0]["prompt"], "/agentj-cards a1 is done")              # {{item.done}} re-rendered
        self.assertEqual(r["acts"], next(i for i in jcards.phone_get(self.root, "errands", "en")["items"] if i["id"] == "a1")["acts"])
        self.assertEqual(sorted(n for n in os.listdir(data.parent) if n.endswith(".tmp")), [])
        back = jcards_card_data.toggle(self.root, "errands", "a1", False, r["revision"])
        self.assertTrue(back["ok"])
        self.assertIs(json.loads(data.read_bytes())["items"][0]["done"], False)

    def test_refusals_leave_the_file_alone(self):
        data = self.install(checklist_card(itemToggle=True))
        before = data.read_bytes()
        rev = sha(before)
        for args, why in ((("a1", True, "f" * 64), "conflict"),
                          (("nope", True, rev), "bad_item"),
                          (("a1", "yes", rev), "bad_item"),
                          (("../x", True, rev), "bad_item"),
                          (("a1", True, "short"), "bad_revision"),
                          (("a1", True, None), "bad_revision")):
            r = jcards_card_data.toggle(self.root, "errands", *args)
            self.assertEqual((r["ok"], r["why"]), (False, why), args)
        self.assertEqual(jcards_card_data.toggle(self.root, "todo", "t1", True, rev)["why"], "official")
        self.assertEqual(jcards_card_data.toggle(self.root, "nope", "a1", True, rev)["why"], "not_found")
        jcards.set_on(self.root, "errands", False)
        self.assertEqual(jcards_card_data.toggle(self.root, "errands", "a1", True, rev)["why"], "off")
        self.assertEqual(data.read_bytes(), before)

    def test_a_linked_data_file_is_refused(self):
        data = self.install(checklist_card(itemToggle=True))
        outside = self.tmp / "outside.json"
        outside.write_bytes(data.read_bytes())
        data.unlink()
        data.symlink_to(outside)
        r = jcards_card_data.toggle(self.root, "errands", "a1", True, sha(outside.read_bytes()))
        self.assertEqual((r["ok"], r["why"]), (False, "refused"))
        self.assertEqual(json.loads(outside.read_bytes()), SAMPLE)

    def test_rows_without_ids_and_redacted_ids_map_to_the_row_shown(self):
        rows = ["plain string", {"text": "no id"}, {"id": FAKE_KEY[:20], "text": "id looks like a key"}, {"id": "i9", "text": "real id"}]
        data = self.install(checklist_card(itemToggle=True), rows)
        got = jcards.phone_get(self.root, "errands", "zh")
        ids = [i["id"] for i in got["items"]]
        self.assertEqual(len(ids), 4)
        self.assertEqual(ids[:2], ["i1", "i2"])
        self.assertNotIn(FAKE_KEY[:20], json.dumps(got))
        self.assertEqual(jcards.item_index(json.loads(data.read_bytes())), {ids[0]: [0], ids[1]: [1], ids[2]: [2], "i9": [3]})
        r = jcards_card_data.toggle(self.root, "errands", ids[0], True, got["revision"])
        self.assertTrue(r["ok"], r)
        r = jcards_card_data.toggle(self.root, "errands", ids[2], True, r["revision"])
        self.assertTrue(r["ok"], r)
        doc = json.loads(data.read_bytes())
        self.assertEqual(doc[0], {"text": "plain string", "done": True})
        self.assertEqual(doc[2], {"id": FAKE_KEY[:20], "text": "id looks like a key", "done": True})
        self.assertEqual(doc[3], {"id": "i9", "text": "real id"})

    def test_a_file_set_would_refuse_is_never_rewritten(self):
        """A row the card skips (blank text) is refused by set_data's template check: the tick answers, nothing is written."""
        data = self.install(checklist_card(itemToggle=True), [{"id": "a", "text": "shown"}, {"text": " "}])
        before = data.read_bytes()
        r = jcards_card_data.toggle(self.root, "errands", "a", True, sha(before))
        self.assertEqual((r["ok"], r["why"]), (False, "bad_item"))
        self.assertEqual(data.read_bytes(), before)

    def test_an_ambiguous_id_is_refused(self):
        rows = [{"id": "i2", "text": "written i2"}, {"text": "shown as i2 too"}]
        data = self.install(checklist_card(itemToggle=True), rows)
        before = data.read_bytes()
        r = jcards_card_data.toggle(self.root, "errands", "i2", True, sha(before))
        self.assertEqual((r["ok"], r["why"]), (False, "bad_item"))
        self.assertEqual(data.read_bytes(), before)


class ItemToggleServe(Base):
    def host(self):
        from agentj.serve import Host
        h = Host.__new__(Host)
        h.st = SimpleNamespace(root=self.root, log=Mock())
        h.lang = "zh"
        h.agent_cfg = None
        h.send_app = AsyncMock(return_value=True)
        return h

    def test_paired_phone_ticks_and_serve_logs_metadata_only(self):
        data = self.install(checklist_card(itemToggle=True))
        h, s = self.host(), SimpleNamespace(device="d1", p33=True)
        self.assertIn("jcard_item", jcards.PHONE_TYPES)
        asyncio.run(h.on_jcard(s, "jcard_item", {"r": "r1", "id": "errands", "item": "a1", "done": True,
                                                 "revision": sha(data.read_bytes()), "lang": "en"}))
        m = h.send_app.call_args.args[1]
        self.assertEqual((m["t"], m["r"], m["ok"], m["item"], m["done"]), ("jcard_item", "r1", True, "a1", True))
        h.st.log.assert_called_with("jcard_item", device="d1", status="errands:ok")
        asyncio.run(h.on_jcard(s, "jcard_item", {"r": "r2", "id": "errands", "item": "a1", "done": False, "revision": "0" * 64}))
        self.assertEqual((h.send_app.call_args.args[1]["ok"], h.send_app.call_args.args[1]["why"]), (False, "conflict"))
        h.st.log.assert_called_with("jcard_item", device="d1", status="errands:conflict")
        with unittest.mock.patch.object(jcards_card_data, "toggle", side_effect=OSError("x")):
            asyncio.run(h.on_jcard(s, "jcard_item", {"r": "r3", "id": "errands"}))
        self.assertEqual(h.send_app.call_args.args[1], {"t": "jcard_item", "ok": False, "id": None, "on": None, "r": "r3"})

    def test_spec_protocol_and_skill_name_it(self):
        spec = (AJ / "docs/specs/AGENTJ-CARDS-SPEC.md").read_text(encoding="utf-8")
        proto = (AJ / "protocol/PROTOCOL.md").read_text(encoding="utf-8")
        skill = (AJ / "host/agentj/skills/agentj-cards/SKILL.md").read_text(encoding="utf-8")
        for text in (spec, proto):
            self.assertIn("jcard_item", text)
            self.assertIn("itemToggle", text)
        self.assertIn("`itemToggle`", skill)


class ItemToggleReview(Base):
    """Security review 0388 item 2 (GO; L1, L2, I3)."""

    def test_buttons_come_from_the_bytes_written_not_a_later_file(self):
        data = self.install(checklist_card(itemToggle=True, itemActions=[
            {"id": "ask", "label": {"zh": "问问", "en": "Ask"}, "prompt": "/agentj-cards {{item.text}} {{item.done}}"}]))
        real = jcards.phone_get

        def swapped(*a, **k):           # the Agent rewrites the file right after the tick: never echoed into the reply
            data.write_text(json.dumps({"items": [{"id": "a1", "text": "LATER TEXT", "done": False}]}), encoding="utf-8")
            return real(*a, **k)
        with unittest.mock.patch.object(jcards, "phone_get", swapped):
            r = jcards_card_data.toggle(self.root, "errands", "a1", True, sha(data.read_bytes()), "en")
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["acts"][0]["prompt"], "/agentj-cards 「买牛奶」 done")

    def test_no_checkbox_when_no_tick_could_be_written(self):
        for rows in ([{"id": "i2", "text": "written i2"}, {"text": "shown as i2 too"}],     # one id on two rows
                     [{"id": "a", "text": "shown"}, {"text": " "}],                       # a row set_data refuses
                     [{"id": f"r{i}", "text": "x"} for i in range(201)]):                 # over 200 rows
            self.install(checklist_card(itemToggle=True), rows)
            got = jcards.phone_get(self.root, "errands", "zh")
            self.assertNotIn("itemToggle", got, rows[:2])
            self.assertNotIn("revision", got)

    def test_plaza_hard_link_and_the_agent_socket(self):
        data = self.install(checklist_card(itemToggle=True))
        rev = sha(data.read_bytes())
        with unittest.mock.patch.object(jcards_pkg, "sources", lambda root: {"errands": [{"card_sha": "x"}]}):
            self.assertEqual(jcards_card_data.toggle(self.root, "errands", "a1", True, rev)["why"], "review")
        twin = self.tmp / "twin.json"
        os.link(data, twin)
        self.assertEqual(jcards_card_data.toggle(self.root, "errands", "a1", True, rev)["why"], "refused")
        twin.unlink()
        r = jcards_card_data.serve_request(self.root, {"op": "toggle", "id": "errands", "item": "a1", "done": True, "revision": rev})
        self.assertEqual(r["why"], "bad_op")        # elevate.sock (the Agent's way in) never reaches toggle
        self.assertIs(json.loads(data.read_bytes())["items"][0]["done"], False)
PICK = [{"id": "clear", "label": {"zh": "删掉选中", "en": "Delete picked"}, "prompt": "/agentj-cards 删掉 {{card.name}} 的 {{items.ids}}"},
        {"id": "note", "label": {"zh": "记一笔", "en": "Note"}, "prompt": {"zh": "给 {{items.ids}} 记一笔：", "en": "Note on {{items.ids}}: "}, "draft": True}]


class SelectionManifest(Base):
    def test_checklist_only_prompt_only_at_most_three(self):
        self.assertEqual(jcards.check(checklist_card(selectionActions=PICK)), [])
        self.assertIn("actions", self.codes(checklist_card(selectionActions=PICK * 2)))            # 4 > 3
        self.assertIn("call", self.codes(checklist_card(selectionActions=[{"id": "x", "label": {"zh": "x", "en": "x"}, "call": "go"}])))
        self.assertIn("var", self.codes(checklist_card(selectionActions=[{**PICK[0], "prompt": "{{item.id}}"}])))
        self.assertIn("var", self.codes(checklist_card(itemActions=[{**PICK[0], "prompt": "{{items.ids}}"}])))
        notes = checklist_card(template="notes", data={"file": "n.md"}, selectionActions=PICK)
        notes.pop("itemActions", None)
        self.assertIn("actions", self.codes(notes))
        schema = json.loads(jcards.SCHEMA_PATH.read_text(encoding="utf-8"))
        self.assertEqual(schema["properties"]["selectionActions"]["maxItems"], jcards.SELECTION_MAX)
        self.assertNotIn("selectionButtons", jcards_pkg.summary_of(checklist_card()))
        self.assertEqual(len(jcards_pkg.summary_of(checklist_card(selectionActions=PICK))["selectionButtons"]), 2)
        text = jcards_pkg.summary_text(checklist_card(selectionActions=PICK), "zh", None)
        self.assertIn("「删掉选中」", text)
        self.assertIn("{{items.ids}}」（选中几条后）", text)


class SelectionPhone(Base):
    def test_labels_only_then_the_host_renders_the_picked_ids(self):
        self.install(checklist_card(selectionActions=PICK))
        got = jcards.phone_get(self.root, "errands", "zh")
        self.assertEqual(got["selection"], [{"id": "clear", "label": "删掉选中"}, {"id": "note", "label": "记一笔", "draft": True}])
        self.assertEqual(got["selectionMax"], 50)
        self.assertNotIn("{{", json.dumps(got["selection"]))
        r = jcards.phone_select(self.root, "errands", "clear", ["a2", "a1"], "zh")
        self.assertEqual(r, {"ok": True, "id": "errands", "act": "clear", "label": "删掉选中", "prompt": "/agentj-cards 删掉 杂事 的 a2,a1"})
        r = jcards.phone_select(self.root, "errands", "note", ["a1"], "en")
        self.assertEqual((r["prompt"], r["draft"]), ("[From card: Errands] Note on a1: ", True))
        plain = checklist_card()
        plain["id"] = "plain"
        self.install(plain)
        self.assertNotIn("selection", jcards.phone_get(self.root, "plain", "zh"))

    def test_refusals(self):
        data = self.install(checklist_card(selectionActions=PICK))
        for args, why in ((("errands", "nope", ["a1"]), "bad_act"),
                          (("errands", "clear", []), "bad_item"),
                          (("errands", "clear", ["a1", "a1"]), "bad_item"),
                          (("errands", "clear", ["a1,a2"]), "bad_item"),
                          (("errands", "clear", "a1"), "bad_item"),
                          (("errands", "clear", ["a1", 7]), "bad_item"),
                          (("errands", "clear", ["a9"]), "changed"),
                          (("nope", "clear", ["a1"]), "not_found"),
                          (("todo", "clear", ["t1"]), "bad_act")):
            r = jcards.phone_select(self.root, *args)
            self.assertEqual((r["ok"], r["why"]), (False, why), args)
        many = [{"id": f"r{i}", "text": f"row {i}"} for i in range(60)]
        data.write_text(json.dumps(many), encoding="utf-8")
        self.assertTrue(jcards.phone_select(self.root, "errands", "clear", [f"r{i}" for i in range(50)])["ok"])
        self.assertEqual(jcards.phone_select(self.root, "errands", "clear", [f"r{i}" for i in range(51)])["why"], "bad_item")
        jcards.set_on(self.root, "errands", False)
        self.assertEqual(jcards.phone_select(self.root, "errands", "clear", ["r1"])["why"], "off")

    def test_a_redacted_id_is_picked_by_the_id_shown(self):
        rows = [{"id": FAKE_KEY[:20], "text": "id looks like a key"}, {"id": "ok", "text": "plain"}]
        self.install(checklist_card(selectionActions=PICK), rows)
        shown = [i["id"] for i in jcards.phone_get(self.root, "errands", "zh")["items"]]
        self.assertEqual(shown, ["i1", "ok"])
        r = jcards.phone_select(self.root, "errands", "clear", shown)
        self.assertTrue(r["prompt"].endswith("i1,ok"))
        self.assertNotIn(FAKE_KEY[:20], json.dumps(r))
        self.assertEqual(jcards.phone_select(self.root, "errands", "clear", [FAKE_KEY[:20]])["why"], "changed")

    def test_serve_answers_and_logs_metadata_only(self):
        self.install(checklist_card(selectionActions=PICK))
        h, s = ItemToggleServe.host(self), SimpleNamespace(device="d1", p33=True)
        self.assertIn("jcard_select", jcards.PHONE_TYPES)
        asyncio.run(h.on_jcard(s, "jcard_select", {"r": "r1", "id": "errands", "act": "clear", "items": ["a1"], "lang": "zh"}))
        m = h.send_app.call_args.args[1]
        self.assertEqual((m["t"], m["r"], m["ok"], m["prompt"]), ("jcard_select", "r1", True, "/agentj-cards 删掉 杂事 的 a1"))
        h.st.log.assert_called_with("jcard_select", device="d1", status="errands:ok")
        asyncio.run(h.on_jcard(s, "jcard_select", {"r": "r2", "id": "errands", "act": "clear", "items": ["zz"]}))
        h.st.log.assert_called_with("jcard_select", device="d1", status="errands:changed")
        with unittest.mock.patch.object(jcards, "phone_select", side_effect=OSError("x")):
            asyncio.run(h.on_jcard(s, "jcard_select", {"r": "r3", "id": "errands"}))
        self.assertEqual(h.send_app.call_args.args[1], {"t": "jcard_select", "ok": False, "id": None, "on": None, "r": "r3"})
        for doc in ((AJ / "docs/specs/AGENTJ-CARDS-SPEC.md"), (AJ / "protocol/PROTOCOL.md"), (AJ / "host/agentj/skills/agentj-cards/SKILL.md")):
            text = doc.read_text(encoding="utf-8")
            self.assertIn("selectionActions", text)
            self.assertIn("{{items.ids}}", text)



class SelectionReview(Base):
    """Security review r2 (item 1, GO-with-fixes): L1 no cut ids, L2 one row per id, I1 data file only."""

    def test_a_message_that_would_cut_the_ids_is_refused(self):
        long = [{**PICK[0], "prompt": "/agentj-cards " + "x" * 1900 + " {{items.ids}}"}]
        rows = [{"id": f"r{i:02d}", "text": f"row {i}"} for i in range(50)]
        self.install(checklist_card(selectionActions=long), rows)
        r = jcards.phone_select(self.root, "errands", "clear", [f"r{i:02d}" for i in range(50)])
        self.assertEqual((r["ok"], r["why"]), (False, "too_long"))
        self.assertTrue(jcards.phone_select(self.root, "errands", "clear", [f"r{i:02d}" for i in range(10)])["ok"])

    def test_an_id_shown_on_two_rows_is_never_offered_or_accepted(self):
        data = self.install(checklist_card(selectionActions=PICK), [{"id": "i2", "text": "written i2"}, {"text": "shown as i2 too"}])
        got = jcards.phone_get(self.root, "errands", "zh")
        self.assertEqual([i["id"] for i in got["items"]], ["i2", "i2"])
        self.assertNotIn("selection", got)
        self.assertEqual(jcards.phone_select(self.root, "errands", "clear", ["i2"])["why"], "changed")
        data.write_text(json.dumps([{"id": "i2", "text": "x"}, {"id": "b", "text": "y"}]), encoding="utf-8")
        self.assertTrue(jcards.phone_select(self.root, "errands", "clear", ["i2"])["ok"])

    def test_selection_needs_a_data_file(self):
        served = checklist_card(selectionActions=PICK, data={"get": "/items"}, server={"port": 18080})
        self.assertIn("actions", self.codes(served))
def btn(i, prompt="/agentj-cards b{n}"):
    return {"id": f"b{i}", "label": {"zh": f"按钮{i}", "en": f"Button {i}"}, "prompt": prompt.replace("{n}", str(i))}


class MoreButtons(Base):
    def test_limits_8_and_4_shown_4_and_2(self):
        self.assertEqual((jcards.ACTIONS_MAX, jcards.ITEM_ACTIONS_MAX, jcards.ACTIONS_SHOWN, jcards.ITEM_ACTIONS_SHOWN), (8, 4, 4, 2))
        self.assertEqual(jcards.check(checklist_card(actions=[btn(i) for i in range(8)],
                                                     itemActions=[btn(i, "/agentj-cards {{item.id}}") for i in range(4)])), [])
        self.assertIn("actions", self.codes(checklist_card(actions=[btn(i) for i in range(9)])))
        self.assertIn("actions", self.codes(checklist_card(itemActions=[btn(i) for i in range(5)])))
        schema = json.loads(jcards.SCHEMA_PATH.read_text(encoding="utf-8"))["properties"]
        self.assertEqual((schema["actions"]["maxItems"], schema["itemActions"]["maxItems"]), (8, 4))

    def test_every_button_reaches_the_phone_and_the_review(self):
        doc = checklist_card(actions=[btn(i) for i in range(6)], itemActions=[btn(i, "/agentj-cards {{item.id}} {n}") for i in range(3)])
        self.install(doc)
        got = jcards.phone_get(self.root, "errands", "zh")
        self.assertEqual([a["id"] for a in got["actions"]], [f"b{i}" for i in range(6)])
        self.assertEqual([a["prompt"] for a in got["items"][0]["acts"]], [f"/agentj-cards a1 {i}" for i in range(3)])
        text = jcards_pkg.summary_text(doc, "zh", None)
        for i in range(6):
            self.assertIn(f"「按钮{i}」", text)                     # the owner reviews all of them, shown or not


if __name__ == "__main__":
    unittest.main()
