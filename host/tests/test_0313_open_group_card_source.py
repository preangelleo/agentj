"""0313-open ruling 5 (Jarvis 12-07) — a sudo / secret card a Telegram group turn triggered names the group in its text.

ADR-uv-list (230e3d150f) stays: no group_source pre-refusal for elevation. The group still never obtains approval by
itself — the owner decides personally on the card, and an owner grant is neither offered nor reused (that needs the
owner's own message). Before this fix the card's own text did not say where the request came from: in a shared session
its origin block reads 「找不到是谁发起的」, so the owner could not see that a group member, not the owner, triggered it.
Now the existing `why` (sudo) / `purpose` (secret) text starts with one host-written line naming the group (label,
profile, group ID) and the member's numeric ID. No new UI element, kind, field, signature or envelope change; the shown
digest is computed over the text the phone shows, as before.

Real path: Telegram.incoming → Host._accept → SharedClaudeAgent.turn (cur_send = the group Send) → Elevator.request.
"""
import _hermetic  # noqa: F401,I001
import asyncio
import contextlib
import json
import pathlib
import sys
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import test_p117_tg_cutover as p117  # noqa: E402
from agentj import elevate, elevate_grant, provenance, shared  # noqa: E402

WHY = "群里要装一个工具包"


class GroupCardSource(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = p117.SharedInbox.asyncSetUp
    asyncTearDown = p117.SharedInbox.asyncTearDown
    wait = p117.SharedInbox.wait

    async def _hold(self):
        def held():                       # the envelope is written; the native session has not answered yet
            c, _ = self.sock.accept()
            with c, c.makefile("r") as f:
                self.frames.append([json.loads(f.readline()) for _ in range(2)])
        threading.Thread(target=held, daemon=True).start()

    async def _card(self, req):
        before = set(self.h.elevate.cards)
        with patch.object(self.h, "_approvers", return_value=["phone"]):
            task = asyncio.create_task(self.h.elevate.request(req))
            await self.wait(lambda: set(self.h.elevate.cards) - before or task.done())
            self.assertFalse(task.done(), task.result() if task.done() else None)
            [rid] = set(self.h.elevate.cards) - before
            c = self.h.elevate.cards[rid]
            msg = self.h.elevate.card_msg(c, None)
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        return c, msg

    async def test_group_turn_sudo_card_names_the_group(self):
        for row in self.h.preferences["telegram"]["groups"]:
            if row["id"] == str(p117.PROXY):
                row["label"] = "测试报障群"
                row["names"] = {str(p117.MEMBER): "小王"}
        await self._hold()
        with patch.object(shared, "CLAUDE_INPUT_WAIT", 3):
            self.assertTrue(await self.t.incoming(p117.update(9, "@test_bot 帮我装个东西", p117.MEMBER, p117.PROXY), self.cfg))
            await self.wait(lambda: self.a.cur_send is not None)
            self.assertEqual(provenance.normalize(self.a.cur_send.source)["role"], "group")
            self.assertIsNone(elevate_grant._owner_binding(self.h), "a grant needs the owner's own message")
            c, msg = await self._card(elevate.norm_sudo({"argv": ["true"], "why": WHY}))
            line = f"〔由 Telegram 报障群「测试报障群」 成员 小王 (ID {p117.MEMBER}) 的消息触发，不是你本人发起〕"
            self.assertEqual(c["why"], line + "\n" + WHY)
            self.assertEqual(msg["why"], c["why"])                       # the phone shows it in the card's own text
            self.assertTrue(msg["envelope"]["action"].startswith(line))
            self.assertIn(line, msg["envelope"]["details"])
            self.assertEqual(c["digest"], elevate.shown_digest("sudo", elevate.shown_fields(c)))
            self.assertIsNone(c.get("grant"))
            await self.wait(lambda: self.a.status == "idle" and not self.a.phone_turn)

    async def test_group_line_in_english_and_on_a_secret_card(self):
        self.h.lang = "en"
        self.a.cur_send = SimpleNamespace(source=provenance.telegram_group(p117.FAMILY, p117.MEMBER, "family", p117.OWNER))
        c, _ = await self._card(elevate.norm_sudo({"argv": ["true"], "why": "install a tool the group asked for"}))
        self.assertEqual(c["why"].split("\n")[0], f"〔Triggered by member (ID {p117.MEMBER}) of a Telegram group (family), not by you〕")
        self.a.cur_send = None

    async def test_long_names_and_texts_stay_within_the_web_card_limit(self):
        """security r2 F1 + F4: elevate.js drops a card whose why / purpose exceeds str(…, 300). A 64-char group name, a
        32-char member name full of bidi / zero-width / 「」〔〕 marks and a 300-char text, zh + en, sudo + secret (plain and
        the _chat / batch display path): every shown field ≤ 300 UTF-16 units and the group-name prefix is still there."""
        from agentj import wire
        bidi = "\u202e\u2066\u200b\ufeff「」〔〕"
        name = ("报障" + bidi + "群" * 70)[:64 + len(bidi)]
        member = ("小王" + bidi + "W" * 40)[:32 + len(bidi)]
        for row in self.h.preferences["telegram"]["groups"]:
            row["label"], row["names"] = name, {str(p117.MEMBER): member}
        long_zh, long_en = "装" * 300, "x" * 300
        for lang in ("zh", "en"):
            self.h.lang = lang
            self.a.cur_send = SimpleNamespace(source=provenance.telegram_group(p117.PROXY, p117.MEMBER, "proxy", p117.OWNER))
            line = elevate.group_trigger_line(self.h)
            for ch in "\u202e\u2066\u200b\ufeff「」〔〕":
                self.assertNotIn(ch, line.strip("〔〕").replace("「", "", 1)[::-1].replace("」", "", 1)[::-1])
            self.assertIn("报障" + "群" * 21 + "…", line)                   # name cut to 24 incl. the ellipsis
            self.assertIn("小王" + "W" * 13 + "…", line)                     # member cut to 16
            for text in (long_zh, long_en):
                with self.subTest(lang=lang, text=text[:1]):
                    c, msg = await self._card(elevate.norm_sudo({"argv": ["true"], "why": text}))
                    self.assertLessEqual(wire.units(msg["why"]), 300)
                    self.assertTrue(msg["why"].startswith(line + "\n"))
                    self.assertEqual(c["digest"], elevate.shown_digest("sudo", elevate.shown_fields(c)))
                    target = pathlib.Path(self.tmp.name) / "work" / "synthetic.env"
                    spec = elevate.norm_secret({"name": "TEST_ONLY_KEY", "purpose": text, "dest": str(target)}, self.st.root)
                    c, msg = await self._card(spec)
                    self.assertLessEqual(wire.units(msg["purpose"]), 300)
                    self.assertTrue(msg["purpose"].startswith(line + "\n"))
                    out = elevate.with_group_line(line, text)              # the _chat / batch display path
                    self.assertLessEqual(wire.units(out), 300)
                    self.assertTrue(out.startswith(line + "\n"))
                    chat = elevate.with_group_line(line, elevate._chat_display(text, 300))
                    self.assertLessEqual(wire.units(chat), 300)
        self.a.cur_send = None

    async def test_owner_and_non_group_turns_keep_their_text(self):
        for src in (provenance.phone(), provenance.telegram_owner(p117.OWNER), provenance.email_guest("guest@example.com")):
            with self.subTest(kind=src["kind"], role=src["role"]):
                self.a.cur_send = SimpleNamespace(source=src)
                c, _ = await self._card(elevate.norm_sudo({"argv": ["true"], "why": WHY}))
                self.assertEqual(c["why"], WHY)
        self.a.cur_send = None


if __name__ == "__main__":
    unittest.main()
