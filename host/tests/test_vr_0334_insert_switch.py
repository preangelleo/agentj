"""vr-0334-release-1224: `agent.insert_while_busy`, the owner's switch for putting a message into the running Claude Code task.

Off by default. On and off take effect at the next message, without a restart, a reload or a fingerprint; what was handed over
before it was switched off is finished as it is, never dropped and never sent twice.
"""
import _hermetic  # noqa: F401
import asyncio
import json
import unittest
from pathlib import Path

import json5

import test_claude_steer as steer
import test_vr_config_nocard_1223 as nocard
from agentj import claude_steer, preference_data, preferences, uv_list

A, B, C = "先看日志", "顺便查一下磁盘", "最后写个总结"


class Setting(nocard.Real):
    def test_off_by_default_and_found_by_its_chinese_name(self):
        spec = json.loads((Path(preferences.__file__).parent / "config/schema.json").read_text())["keys"][claude_steer.KEY]
        self.assertIs(spec["default"], False)
        packaged = json5.loads((Path(preferences.__file__).parent / "config/defaults.json5").read_text())
        self.assertIs(packaged["agent"]["insert_while_busy"], False)
        self.assertIs(claude_steer.ENABLED, False)
        self.assertIs(self.live(claude_steer.KEY), False)
        self.assertEqual(spec["apply"], "hot")
        self.assertIn("插话", spec["aliases"])
        self.assertNotIn(claude_steer.KEY, " ".join(map(str, uv_list.__dict__.values())))

    async def test_an_agent_switches_it_at_once_without_a_card_and_it_stays(self):
        self.pair()
        for value in (True, False, True):
            r = await self.agent_set(claude_steer.KEY, value)
            self.assertTrue(r["ok"], r)
            self.assertIs(r["applied"], True, r)
            self.assertEqual((r["needs"], self.host.asks), ([], {}))
            self.assertIs(self.live(claude_steer.KEY), value)
            code, out = await self.cli("config", "get", claude_steer.KEY)
            self.assertEqual((code, str(value).lower() in out.lower()), (0, True), out)
        self.assertIs(preferences.get(preferences.effective(self.st), claude_steer.KEY), True, "a new process reads it from the file")

    def test_a_file_written_before_this_version_means_off(self):
        preferences.path().write_text('{"appearance": {"language": "en"}}\n')
        self.assertIs(preferences.get(preferences.effective(self.st), claude_steer.KEY), False)


class Live(steer.Lab):
    ON = False

    def switch(self, value):
        preference_data.put(self.h.preferences, claude_steer.KEY, value)

    async def test_off_waits_for_the_turn_to_end(self):
        await self.turn()
        s = self.say(A)
        await self.beat()
        self.assertEqual((s.state, len(self.native.sent), claude_steer.rows(self.a)), ("pending", 1, []))

    async def test_switched_on_in_the_middle_of_a_task(self):
        first = await self.turn()
        self.switch(True)
        s = self.say(A)
        await self.handed(s)
        await self.native.read_now()
        self.assertEqual(self.card(s).get("steered"), first.turn)
        self.assertEqual(self.native.sent.count(A), 1)

    async def test_switched_off_what_is_in_finishes_and_the_next_one_waits(self):
        first = await self.turn()
        self.switch(True)
        one = self.say(A)
        await self.handed(one)
        self.switch(False)
        two = self.say(B)
        await self.beat()
        self.assertEqual((two.state, self.native.sent.count(B)), ("pending", 0))
        await self.native.read_now()
        self.assertEqual((self.card(one).get("steered"), self.page(one)["end"]), (first.turn, "done"))
        await self.native.stop()
        await self.until(lambda: self.native.sent.count(B) == 1, "the waiting one gets its own turn")
        await self.native.open()
        await self.until(lambda: self.a.native_request.received, "read")
        await self.native.stop()
        await self.idle()
        self.assertEqual([self.native.sent.count(x) for x in (A, B)], [1, 1])

    async def test_switched_off_while_one_is_being_written_keeps_the_order(self):
        await self.turn()
        self.switch(True)
        gate, real = asyncio.Event(), claude_steer.steer

        async def slow(a, send):
            await gate.wait()
            return await real(a, send)
        with steer.mock.patch.object(claude_steer, "steer", slow):
            one = self.say(A)
            await self.beat()
            self.switch(False)
            two, three = self.say(B), self.say(C)
            gate.set()
            await self.until(lambda: not self.a.steer_n, "settled")
        self.assertEqual([s.state for s in (one, two, three)], ["pending"] * 3, "nothing goes in once it is off")
        self.assertEqual([x for x in self.a.q._queue if x in (one, two, three)], [one, two, three])


if __name__ == "__main__":
    unittest.main()
