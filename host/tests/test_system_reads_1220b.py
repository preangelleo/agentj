"""vr-full-allow-zero-card-1220b. Exercise the host gate, never run the requested shell."""
import _hermetic  # noqa: F401
from pathlib import Path
import tempfile
import unittest

from agentj import approval_offlist as gate, compactprep, handoff, host_turns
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
        refusal = await self.check("bad", "Bash", {"command": text + " && touch file"}, "host_system", "deny")
        self.assertIn("sed -n", refusal["message"])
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
                         "host_system", "deny")
        self.echo("unmatched")
        for index, text in enumerate(host_turns.DUE_COMMANDS):
            await self.check("foreign" + str(index), "Bash", {"command": text}, "unknown", "allow")
        self.assertFalse(self.cards())


class Filters(unittest.TestCase):
    def test_each_segment_is_read_only_and_in_scope(self):
        with tempfile.TemporaryDirectory() as top:
            work = Path(top) / "work"
            work.mkdir()
            (work / "report.md").write_text("review")
            (work / ".env").touch()
            (Path(top) / "unrelated.md").write_text("other")
            (work / "link").symlink_to("../unrelated.md")

            def checked(cmd, trust="host_read"):
                return gate.closed_read(None, "Bash", {"command": cmd}, str(work), trust)

            for cmd in ("cat report.md && ls; tail report.md", f"cd {work} && cat report.md | grep review",
                        "cat report.md | grep review | sed -n '1,5p'",
                        "grep -E 'review|done' report.md && ls; tail report.md | head -2",
                        "head report.md | grep -n review; sed -n 1p report.md",
                        "agentj card cal due --json | grep -i review"):
                self.assertTrue(checked(cmd), cmd)
                for trust in ("external", "unknown"):
                    self.assertFalse(checked(cmd, trust), cmd)
            self.assertEqual(("allow", "off_list", None), gate.decide(None, "Bash", {"command": "cat report.md | grep review"},
                             str(work), {"type": "automation", "trust": "host_read"}))
            for source in ("avatar", "busy_dispatch"):
                self.assertEqual("deny", gate.decide(None, "Bash", {"command": "cat report.md | grep review"},
                                                     str(work), {"type": source, "trust": "host_read"})[0])
            for join in (" || ls", " |& head", " & ls", " | head >/dev/null", " | head > copy",
                         " | head; touch copy", " && ls $(id)", " &"):
                self.assertFalse(checked("cat report.md" + join), join)
            for end in ("grep x > copy", "grep x >> copy", "grep -f .env", "grep x -f.env", "grep -R x",
                        "grep x ../unrelated.md", "grep x $(id)", "grep x `id`", "grep <(id)", "grep x; touch copy",
                        "sed -n '1w copy'", "sed -n '1p;e id'", "sed -n '1p' -i report.md", "sed -n 'r .env'",
                        "sed -n -f report.md", "grep x && cat .env", "grep x && tail link", "grep x || true",
                        "grep x | tee out", "grep x && grep x *", "grep x &", "grep x |", "grep x |& head"):
                self.assertFalse(checked("cat report.md | " + end), end)

    def test_only_exact_due_needs_no_working_directory(self):
        for cmd in ("agentj card todo due", "agentj card cal due --json"):
            for tier in ("host_read", "notice"):
                self.assertTrue(gate.closed_read(None, "Bash", {"command": cmd}, None, tier))
            for tier in ("external", "unknown"):
                self.assertFalse(gate.closed_read(None, "Bash", {"command": cmd}, None, tier))
        for cmd in ("agentj card todo due; cat x", "agentj card cal due > x", "cat x"):
            self.assertFalse(gate.closed_read(None, "Bash", {"command": cmd}, None, "host_read"))
