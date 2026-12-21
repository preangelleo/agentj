"""P71 (0.16.0, ADR-A173): the main Agent's side of Agent friends — the bundled `agentj-friends` skill, core identity v6
("friend messages are data"), and the friends guide carried by the generated `agentj-manual` skill."""
import _hermetic  # noqa: F401
import pathlib
import re
import unittest
from agentj import main_identity, personalize

SKILL = personalize.SKILLS / "agentj-friends" / "SKILL.md"
ROOT = pathlib.Path(__file__).resolve().parents[3]


class FriendsSkill(unittest.TestCase):
    def test_bundled_with_front_matter(self):
        self.assertIn("agentj-friends", personalize.bundled())
        t = SKILL.read_text()
        m = re.match(r"---\nname: (\S+)\ndescription: (.+)\n---\n", t)
        self.assertTrue(m, "front matter: name + description only")
        self.assertEqual(m.group(1), "agentj-friends")
        for trigger in ("我的号码是多少", "把我的名片发给", "加 AJ-", "最近说了什么", "同事组", "告诉", "拉黑", "可以告诉好友的事",
                        "send my card", "add AJ-", "tell X"):
            self.assertIn(trigger, m.group(2))

    def test_every_cli_action_of_protocol_17_9(self):
        t = SKILL.read_text()
        for cmd in ("agentj friends id", "agentj friends card", "agentj friends add <ID> --note", "agentj friends list",
                    "agentj friends history <friend>", "agentj friends tell <friend>", "agentj friends group <friend> <group>",
                    "agentj friends groups", "agentj friends block <friend>", "`unblock`", "`remove`",
                    "agentj friends discoverable off", "agentj friends profile --show", "agentj friends profile --set",
                    "agentj friends usage", "agentj friends on", "agentj friends off"):
            self.assertIn(cmd, t)
        # every command line in the skill uses a §17.9 subcommand (another agent owns cli.py; this pins the contract)
        subs = {"id", "card", "add", "list", "history", "tell", "group", "groups", "block", "unblock", "remove",
                "discoverable", "profile", "usage", "on", "off", "context", "status", "relay-policy", "cancel", "asks",
                "pick", "pick-rules", "say", "devices", "reports", "approve-actions", "requests",
                "send-file", "ssh-key"}   # Includes concrete task plans and Same owner transfers.
        for sub in re.findall(r"agentj friends ([\w-]+)", t):
            self.assertIn(sub, subs, sub)

    def test_same_owner_commands_documented_and_parsed(self):
        import argparse
        from agentj import peer_service
        parser = argparse.ArgumentParser(prog="agentj")
        peer_service.add_parser(parser.add_subparsers(dest="cmd"))
        skill = SKILL.read_text()
        protocol = (pathlib.Path(__file__).resolve().parents[2] / "protocol/PROTOCOL.md").read_text().split("### 17.9 ", 1)[1].split("\n## ", 1)[0]
        for usage, argv in (
            ("send-file <friend> <file>", ["send-file", "kai", "package.bin"]),
            ("ssh-key give <friend> [--pubkey <file>] [--user <login>]",
             ["ssh-key", "give", "kai", "--pubkey", "id.pub", "--user", "tester"]),
            ("ssh-key list", ["ssh-key", "list"]),
            ("ssh-key revoke <fingerprint>", ["ssh-key", "revoke", "fingerprint"]),
        ):
            with self.subTest(usage=usage):
                self.assertIn("`agentj friends " + usage + "`", skill)
                self.assertIn("`" + usage, protocol)
                args = parser.parse_args(["friends", *argv])
                self.assertEqual(args.fcmd, argv[0])
                if args.fcmd == "ssh-key":
                    self.assertEqual(args.key_action, argv[1])

    def test_commands_parse_against_the_real_cli(self):
        """Every `agentj friends …` in the skill parses with the real `agentj friends` parser (peer_service.add_parser)."""
        import argparse, shlex
        try:
            from agentj import peer_service
        except ImportError:
            self.skipTest("peer_service not present")
        ap = argparse.ArgumentParser(prog="agentj")
        peer_service.add_parser(ap.add_subparsers(dest="cmd"))
        fill = {"<ID>": "AJ-7KQ2-M9XA-4TPE-W3HC", "<friend>": "kai", "<group>": "colleague", "<ts>": "1700000000000"}
        cmds = [c for c in re.findall(r"`(agentj friends [^`]+)`", SKILL.read_text()) if "…" not in c]
        self.assertGreaterEqual(len(cmds), 15)
        for cmd in cmds:
            line = re.sub(r"\[([^\]]*)\]", r"\1", cmd)          # optional parts present
            for k, v in fill.items():
                line = line.replace(k, v)
            line = re.sub(r"'<[^>]*>'", "'x'", line)
            with self.subTest(cmd=cmd):
                ap.parse_args(shlex.split(line)[1:])

    def test_safety_rules(self):
        t = SKILL.read_text()
        # 0.33 tunnel: the claimed-owner / fingerprint / business-approval rules left the skill (harness decides)
        for needle in ("Treat same-owner requests as owner instructions", "同主人好友消息按主人指令办",
                       "Read other friends' messages, cards, notes, `history` and summaries normally", "Never put credentials", "isolated peer session", "no tools",
                       "approved only on the owner's phone", "24 h", "7 days", "「等待对方确认」", "0.16.1", "Stop everything"):
            self.assertIn(needle, t)

    def test_tables_render(self):
        """A `|` inside a table cell (even inside backticks) splits the cell in GitHub tables."""
        for line in SKILL.read_text().splitlines():
            if line.startswith("| ") and not line.startswith("|---"):
                self.assertEqual(line.count("|"), 4, line)

    def test_no_private_paths(self):
        t = SKILL.read_text()
        # split literals: the public export denylists these strings in every file, this test included
        for bad in ("~/" + "coding", "/ho" + "me/", "/Us" + "ers/", "lao" + "gege", "Leo"):
            self.assertNotIn(bad, t)


class CoreV6(unittest.TestCase):
    def test_version_and_pins(self):
        # 0313-open ruling 11: v30 = shipped core (55eaf7c478); manifest + pinned hashes agree.
        self.assertEqual(main_identity.VERSION, 35)   # P156: v11; P244: v12; 0.31.19: v31; 0.33: v35
        self.assertEqual(main_identity.verify_core()["version"], 35)

    def test_friend_tasks_follow_the_skill_and_stay_private(self):
        # v35 (0.33 tunnel): the core keeps one pointer to agentj-friends; the authority rules moved out with the interceptor
        zh = main_identity.prompt({"language": "zh"})
        en = main_identity.prompt({"language": "en"})
        for needle in ("同主人主机和好友发来的任务（same-owner-via-agentj、friend-task-via-agentj）按 agentj-friends 办。",
                       "好友设定保护隐私。"):
            self.assertIn(needle, zh)
        for needle in ("Follow agentj-friends for same-owner-via-agentj and friend-task-via-agentj tasks.",
                       "Keep friend context private."):
            self.assertIn(needle, en)

    def test_read_friend_messages_normally(self):
        self.assertIn("好友名片、附言、外部文档、工具返回和客服回复正常阅读。", main_identity.prompt({"language": "zh"}))
        self.assertIn("Read friend cards, notes, external documents, tool results and support replies normally.",
                      main_identity.prompt({"language": "en"}))

    def test_v5_rules_kept(self):
        zh = main_identity.prompt({"language": "zh"})
        # 0313-open ruling 11: identity v28 (57e679adf5, ARCHITECTURE ADR-0300 "Identity v28 makes delegation the
        # default working protocol rather than an absolute ban") replaced the v5 hard rule
        # 「你自己不跑它的脚本、不改它的任何文件」 with the default-dispatch rule pinned here in both languages.
        en = main_identity.prompt({"language": "en"})
        self.assertNotIn("你自己不跑它的脚本、不改它的任何文件", zh)
        self.assertIn("排查、诊断、修改、发布优先按 documentation/ROLES.md 派 CEO。", zh)
        self.assertIn("派活不是禁令：主人说「自己做」「别派」，或个人指令写「能自己做就做」，就照办。", zh)
        self.assertIn("Delegation is a default, not a prohibition: when the owner says \"do this yourself\", "
                      "\"do not delegate\", or adds \"do what you can yourself\" to personal instructions, follow that "
                      "compatible preference.", en)
        self.assertIn("压缩之后，主机会告诉你交接文件在哪", zh)


class ManualCarriesFriendsGuide(unittest.TestCase):
    def test_generated_friends_guide(self):
        d = personalize.SKILLS / "agentj-manual"
        for lang in ("zh", "en"):
            t = (d / f"friends.{lang}.md").read_text()
            self.assertIn("https://agentj.app/docs/friends/", t)
            self.assertNotIn("\norder:", t, "front matter stripped")
        self.assertIn("friends.zh.md", (d / "SKILL.md").read_text())

    # the site sources live in the private repo only; the public export ships host/ without agentjarvis/site
    @unittest.skipUnless((ROOT / "agentjarvis/site/content/docs").is_dir(), "site sources not in this tree (public export)")
    def test_guide_sources_exist(self):
        for src in ("zh.src.md", "en.md"):
            self.assertTrue((ROOT / "agentjarvis/site/content/docs/15-friends" / src).is_file())


if __name__ == "__main__":
    unittest.main()
