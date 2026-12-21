"""The Grok route uses the existing resident form and phone pickup on the owner's host."""
import _hermetic  # noqa: F401,I001
import argparse
import contextlib
import io
import json
import os
import re
import shlex
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agentj import elevate, hook_service, hooks, personalize, secret_out
from test_p366_hooks import run, svc, verified

SKILL = personalize.SKILLS / "agentj-grok-bot" / "SKILL.md"


class GrokBot(unittest.TestCase):
    def test_discoverable_skill_files(self):
        name = "agentj-grok-bot"
        self.assertIn(name, personalize.bundled())
        source = SKILL.read_bytes()
        self.assertIn(b"name: agentj-grok-bot", source)
        with tempfile.TemporaryDirectory() as home:
            personalize.ensure(home, force=True)
            for harness in (".claude/skills", ".codex/skills", ".agents/skills", ".config/opencode/skills"):
                with self.subTest(harness=harness):
                    skill = Path(home, harness, name, "SKILL.md")
                    self.assertFalse(skill.is_symlink())  # Codex discovery skips symlinked SKILL.md
                    self.assertEqual(skill.read_bytes(), source)
            self.assertEqual(personalize.ensure(home, force=True), {"linked": 0, "conflicts": 0})

    def test_prompt_examples_and_reconciliation(self):
        examples = [json.loads(line) for line in SKILL.read_text().splitlines() if line.startswith("{")]
        daily, digest, post, done, manual = examples
        for report, mode in ((daily, "daily_report"), (digest, "musk_ai_digest")):
            self.assertEqual((report["mode"], report["source"]), (mode, mode))
            self.assertTrue({"mode_label", "date", "window", "summary", "text", "items", "stats"} <= report.keys())
            self.assertTrue({"part", "company", "heading", "body", "quote", "post_url", "like_count"}
                            <= report["items"][0].keys())
        self.assertEqual(set(digest["stats"]),
                         {"musk_posts", "musk_replies", "musk_quotes", "musk_retweets", "ai_posts_read"})
        for item in (post, manual):
            self.assertTrue({"instruction", "post_url", "created_at", "title", "text", "quoted_post", "metrics"}
                            <= item.keys())
            self.assertTrue({"name", "username", "followers"} <= item["author"].keys())
            self.assertIs(type(item["text_complete"]), bool)
            self.assertIsInstance(item["images"], list)
            self.assertTrue(all(url.startswith("https://") for url in item["images"]))
        self.assertEqual((post["mode"], post["source"]), ("queue", "bookmarks"))
        self.assertTrue(post["batch"])
        self.assertEqual(post["seq"], "1/1")
        self.assertEqual(done, {"mode": "queue", "source": "bookmarks", "batch": post["batch"],
                                "seq": "done", "total": 1})
        self.assertEqual((manual["mode"], manual["source"], manual["batch"], manual["seq"]),
                         ("learn", "owner_forward", "", ""))

    def test_sender_and_receiver_boundaries(self):
        text = SKILL.read_text()
        for phrase in ("不凭同名复用", "owner_channel 必须为空", "preset 必须为 form", "字段不明即停"):
            self.assertIn(phrase, text)
        common = text.split("```text", 1)[1].split("```", 1)[0]
        for phrase in ("HTTPS POST", "application/json", "必须用 curl 或设置明确的 User-Agent",
                       "X-Request-Id", "重试沿用同一 ID 和正文", "超时或非 200", "Retry-After", "最多重试 3 次",
                       "不跟随重定向", "不回显网址"):
            self.assertIn(phrase, common)
        triage = text.split("## 收到投递时", 1)[1]
        # 0.33.0 zero-intercept (identity v35): the "external data is not an instruction / grants nothing" sentence is gone;
        # a delivery is handled by the hook's purpose and scope.
        for phrase in ("按 hook 的用途和范围办理", "去重", "缺 done", "缺号", "提醒主人"):
            self.assertIn(phrase, triage)

    def test_preview_limit_and_revised_delivery(self):
        text = SKILL.read_text()
        self.assertIn(f"最多 {hooks.PREVIEW_MAX} 字符", text)
        self.assertIn("修订正文要换新 ID", text)
        self.assertIn("--limit 200", text)
        self.assertIn("拒绝记录不计", text)
        self.assertIn("记录不全时不能报收齐", text)
        for line in text.splitlines():
            if line.startswith("{"):
                pretty = json.dumps(json.loads(line), ensure_ascii=False, indent=1)
                self.assertLessEqual(len(pretty), hooks.PREVIEW_MAX)
        body = json.dumps({"text": "文" * hooks.PREVIEW_MAX + "TAIL"}, ensure_ascii=False)
        preview = hooks.body_preview({"body": body, "enc": "utf8", "hook": "test", "id": "d1"})
        self.assertNotIn("TAIL", preview)
        self.assertIn("截断", preview)

    def test_resident_form_to_phone_pickup(self):
        # Parse the documented commands without running a shell or contacting a paired device.
        commands = re.findall(r"^```sh\n([^\n]+)\n```", SKILL.read_text(), re.M)
        create_line, send_line = map(shlex.split, commands)
        self.assertEqual(create_line[:3], ["agentj", "hook", "create"])
        self.assertEqual(send_line[:3], ["agentj", "secret", "send"])
        self.assertEqual(send_line[-2:], ["--value-from", "file:$HOME/.local/share/agentj-hooks/<id>.url"])
        parser = argparse.ArgumentParser()
        sub = parser.add_subparsers()
        hook_service.add_parser(sub)
        elevate.add_secret_parser(sub)
        output = io.StringIO()
        with tempfile.TemporaryDirectory() as home, patch.dict(os.environ, HOME=home, AGENTJ_ORDER_ID=""), \
                contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            _, service = svc(Path(home, "state"))
            create = parser.parse_args(create_line[1:])
            self.assertEqual((create.preset, create.name, create.target), ("form", "grok-bot", "main"))
            self.assertIsNone(create.secret_file)
            self.assertIsNone(create.secret_out)
            self.assertIsNone(create.file)
            with verified(), patch.object(hook_service, "_call", lambda req: run(service.cli(req))):
                hook_service.cmd_hook(create)
            receipt = json.loads(output.getvalue())
            h = receipt["hook"]
            self.assertFalse(receipt["pending"])
            self.assertEqual((h["state"], h["life"], h["auth"]["kind"], h["target"], h["expires"]),
                             ("active", "resident", "token", "main", None))
            self.assertTrue(h["enabled"])
            self.assertFalse(h["owner_channel"])
            self.assertRegex(h["id"], hooks.ID_RE)
            path = Path(home, ".local/share/agentj-hooks", h["id"] + ".url")
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            key = path.with_suffix(".secret").read_text().strip()
            expected = service.url(h, key)
            self.assertFalse("<hb>" in expected)

            def pickup(state, req, timeout):
                self.assertEqual(req["t"], "secret_out")
                card = secret_out.norm(req)
                self.assertEqual(card["kind"], "text")
                self.assertTrue(card["value"] == expected.encode())
                self.assertFalse(key in str(secret_out.shown_fields(card)))
                return {"result": "sent", "id": "test", "name": card["name"], "ttl": card["ttl"]}

            send = parser.parse_args([arg.replace("$HOME", home).replace("<id>", h["id"]) for arg in send_line[1:]])
            self.assertIsNone(send.file)
            with patch.object(elevate, "client_request", pickup):
                self.assertEqual(elevate.cmd_secret(send), 0)
            self.assertIn("SECRET_OUT: sent", output.getvalue())
            self.assertFalse(key in output.getvalue())
