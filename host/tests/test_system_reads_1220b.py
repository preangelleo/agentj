"""vr-full-allow-zero-card-1220b. Exercise the host gate, never run the requested shell.

0.33.0 zero-intercept: the closed read-only filter (approval_offlist.closed_read/decide) is gone; system turns
keep the source label and every harness call passes with no card. The Filters class was removed with it.
"""
import _hermetic  # noqa: F401

from agentj import compactprep, handoff, host_turns
import test_autonomy_journeys_1219 as journeys
import test_p477_assistant_principle as wording


class VerifiedReads(journeys.Native):
    async def test_system_prompts_match_every_advertised_read(self):
        self.system_turn()
        for lang in ("zh", "en"):
            notice = wording.BackgroundDone().notice(lang)
            for command in host_turns.SYSTEM_READS:
                self.assertIn(command, notice)
        for index, command in enumerate(host_turns.SYSTEM_READS):
            if command == "Read":
                await self.check(str(index), command, self.read, "host_system", "allow")
                continue
            example = {"ls": "ls", "grep": f"cat {self.report} | grep -n review",
                       "sed -n": f"cat {self.report} | sed -n '1,3p'"}
            text = example.get(command, command if command.startswith("agentj ") else f"{command} {self.report}")
            await self.check(str(index), "Bash", {"command": text}, "host_system", "allow")
        text = f"grep -in 'review' {self.report} && tail {self.report} | sed -n 1p; ls -la"
        await self.check("chain", "Bash", {"command": text}, "host_system", "allow")
        # 0.33.0 zero-intercept: a write chained after the advertised reads is the harness's call, not refused here.
        await self.check("write", "Bash", {"command": text + " && touch file"}, "host_system", "allow")
        self.assertFalse(self.cards())

    async def test_recovery_reminders_are_separate_read_only_commands(self):
        self.system_turn(compact=True)
        for lang in ("zh", "en"):
            for prompt in (compactprep.NOTE[lang], handoff.recover_text(lang, "compact", False)):
                for command in host_turns.DUE_COMMANDS:
                    self.assertIn(command, prompt)
        for index, text in enumerate((*host_turns.DUE_COMMANDS, " && ".join(host_turns.DUE_COMMANDS))):
            await self.check(str(index), "Bash", {"command": text}, "host_system", "allow")
        await self.check("mixed", "Bash", {"command": "agentj card todo due; agentj card cal add x"},
                         "host_system", "allow")
        self.echo("unmatched")
        for index, text in enumerate(host_turns.DUE_COMMANDS):
            await self.check("foreign" + str(index), "Bash", {"command": text}, "unknown", "allow")
        self.assertFalse(self.cards())

