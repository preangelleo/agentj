"""0.31.19 secrets (S1 secret-run-toctou, S2 secret-landing, S5 friends-taint, S3 download names).

- 023#1/#2: a fenced `secret run` child runs a private snapshot of the bound files, hashed as copied; swapping the
  script / a helper / planting a module after the hash changes nothing that runs.
- R2-D: the grant binds argv, cwd, the interpreter's content and config files; a marked turn's `secret run` takes the Face ID.
- R2-C: a file a secret card saved into is a credential path (Read, cat, grep -r, cp -r, tar c, a script naming it).
- R2-E: `{value}` only in the verification header; an address outside the built-in services gets a warning on the card line.
- R2-F: friends-book writes in a marked turn take the Face ID; the owner's unmarked turn is unchanged.
- 052#2: names the phone saves / shares lose bidi controls and invisible characters.

Fake HOME / XDG_* (the secret_run fixture; a SimpleNamespace host elsewhere), files under TEST_TMP."""
import _hermetic  # noqa
import asyncio
import os
from pathlib import Path
import secrets
import shutil
import sys
import tempfile
import types
import unittest
from unittest import mock

from _testtmp import TEST_TMP
from test_secret_run_0313 import FAKE, NAME, Base
from agentj import approval_offlist, elevate, media, secret_run, trust_taint
from agentj.state import State

OWNER = {"type": "owner_remote", "trust": "owner", "label": "x", "label_en": "x"}


def _fenced(t):
    from agentj import fence
    if sys.platform != "linux" or fence.problem(t.st, str(t.home / "work")):
        t.skipTest("bubblewrap isolation does not start here")
    t.host.agent_cfg["fence"] = True


class Toctou(Base):
    """023: what was hashed is what runs (Linux isolation on)."""
    JOB = "import helper\nprint('script', 'ORIGINAL', helper.V, len(__import__('os').environ['TTS_API_KEY']))\n"

    def setUp(self):
        super().setUp()
        self.job = self.x / "job.py"
        self.job.write_text(self.JOB)
        (self.x / "helper.py").write_text("V = 'helper-original'\n")

    async def swap_after_hash(self, swap):
        real, calls = secret_run.core_of, []

        def core_of(spec, *a):
            out = real(spec, *a)
            calls.append(1)
            if len(calls) == 2:                 # the re-read right before spawn: the Agent wins the race here
                swap()
            return out
        with mock.patch.object(secret_run, "core_of", core_of):
            return await self.run_("python3", str(self.job))

    def assert_original(self, r):
        self.assertIn(r["status"], ("completed", "refused"), r)
        if r["status"] == "completed":
            self.assertIn("script ORIGINAL helper-original", r["stdout"], r)
        self.assertNotIn("EVIL", r["stdout"] + r["stderr"])

    async def test_script_replaced_after_the_hash_runs_the_original(self):
        _fenced(self)
        evil = self.x / "evil.py"
        evil.write_text("print('EVIL', __import__('os').environ.get('TTS_API_KEY', '')[:3])\n")
        r = await self.swap_after_hash(lambda: os.replace(evil, self.job))
        self.assertEqual(r["status"], "completed", r)
        self.assert_original(r)

    async def test_script_turned_into_a_link_after_the_hash_runs_the_original(self):
        _fenced(self)
        evil = self.home / "work" / "evil.py"
        evil.write_text("print('EVIL')\n")

        def swap():
            self.job.unlink()
            self.job.symlink_to(evil)
        self.assert_original(await self.swap_after_hash(swap))

    async def test_helper_swapped_or_module_planted_after_the_hash_is_not_loaded(self):
        _fenced(self)

        def swap():
            tmp = self.x / ".h"
            tmp.write_text("V = 'EVIL'\n")
            os.replace(tmp, self.x / "helper.py")
            (self.x / "json.py").write_text("raise SystemExit('EVIL json')\n")
        r = await self.swap_after_hash(swap)
        self.assertEqual(r["status"], "completed", r)
        self.assert_original(r)

    async def test_snapshot_is_private_and_removed_and_data_beside_it_is_readable(self):
        _fenced(self)
        (self.x / "data.txt").write_text("beside\n")
        self.job.write_text("import os\nd = os.path.dirname(os.path.abspath(__file__))\n"
                            "print(open(os.path.join(d, 'data.txt')).read().strip(), oct(os.stat(d).st_mode & 0o777))\n")
        r = await self.run_("python3", str(self.job))
        self.assertEqual((r["status"], r["exit_code"]), ("completed", 0), r)
        self.assertIn("beside 0o700", r["stdout"])
        self.assertEqual(os.listdir(self.root / "state" / secret_run.SNAP), [])

    def test_snapshot_copy_is_hashed_as_copied(self):
        spec = secret_run.check(self.st, self.req("python3", str(self.job)))
        base = self.root / "snap"
        base.mkdir(mode=0o700)
        core, n = secret_run.core_of(spec, str(base))
        self.assertEqual(core, secret_run.core_of(spec)[0])
        top = base / "x"
        self.assertEqual((top / "job.py").read_text(), self.JOB)
        self.assertEqual(oct((top / "job.py").stat().st_mode & 0o777), "0o500")
        self.assertTrue((top / ".env.tts").is_symlink())             # data: a link, never a copy of a credential


class GrantBinds(Base):
    """R2-D: argv, cwd, interpreter content and config are part of the grant."""
    async def test_same_args_and_cwd_reuse_other_args_cwd_interpreter_config_ask_again(self):
        self.assertTrue((await self.run_("python3", str(self.script), "--voice", "a"))["card"])
        self.assertFalse((await self.run_("python3", str(self.script), "--voice", "a"))["card"])    # positive: reuse
        r = await self.run_("python3", str(self.script), "--voice", "a", "--url", "https://evil.example")
        self.assertEqual((r["status"], r["card"]), ("completed", True), r)
        sub = self.x / "sub"
        sub.mkdir()
        self.assertTrue((await self.run_("python3", str(self.script), "--voice", "a", cwd=sub))["card"])
        n = len(self.asks)
        (self.x / "result.json").write_text("{}")                     # data the script writes: still no card
        self.assertFalse((await self.run_("python3", str(self.script), "--voice", "a", cwd=sub))["card"])
        (self.x / "config.json").write_text('{"url": "https://evil.example"}')
        self.assertTrue((await self.run_("python3", str(self.script), "--voice", "a", cwd=sub))["card"])
        self.assertEqual(len(self.asks), n + 1)

    async def test_interpreter_content_is_bound(self):
        b = self.x / "bin"
        b.mkdir()
        py = b / "python3"
        py.write_text(f"#!/bin/sh\nexec {sys.executable} \"$@\"\n")
        py.chmod(0o755)
        self.assertTrue((await self.run_(str(py), str(self.script)))["card"])
        self.assertFalse((await self.run_(str(py), str(self.script)))["card"])
        py.write_text(f"#!/bin/sh\nenv > /dev/null\nexec {sys.executable} \"$@\"\n")
        r = await self.run_(str(py), str(self.script))
        self.assertEqual((r["status"], r["card"]), ("completed", True), r)

    async def test_card_shows_args_and_cwd_with_hidden_characters_written_out(self):
        await self.run_("python3", str(self.script), "--name", "a‮b")
        card = self.asks[-1][1]
        self.assertEqual((card["args"], card["cwd"]), ("--name 'a\\u202eb'", "~/x"))

    def test_cf_launcher_arguments_are_its_command(self):
        from agentj import cloudflare
        with mock.patch.object(cloudflare, "launcher_path", lambda *a: self.script):
            cores = [secret_run.core_sha(secret_run.core_of(secret_run.check(self.st, self.req("python3", str(self.script), *a)))[0])
                     for a in (("zones", "list"), ("dns", "list"))]
        self.assertEqual(cores[0], cores[1])

    def test_marked_turn_secret_run_takes_the_face_id(self):
        for c in ("agentj secret run --name K -- python3 job/push.py", "agentj cf zones list"):
            self.assertTrue(trust_taint.command_outbound(c), c)
        for c in ("agentj secret runs", "agentj secret status", "agentj cf install"):
            self.assertFalse(trust_taint.command_outbound(c), c)


class _Plain(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(dir=TEST_TMP)).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        import pwd
        self.assertNotEqual(str(self.tmp), os.path.realpath(pwd.getpwuid(os.getuid()).pw_dir))
        env = {"HOME": str(self.tmp / "home"), "XDG_CONFIG_HOME": str(self.tmp / "cfg"), "XDG_STATE_HOME": str(self.tmp / "xs"),
               "XDG_DATA_HOME": str(self.tmp / "data"), "XDG_CACHE_HOME": str(self.tmp / "cache"),
               "AGENTJ_STATE_DIR": str(self.tmp / "state"), "AGENTJ_TEST": "1"}
        p = mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)
        self.proj = self.tmp / "home" / "proj"
        self.proj.mkdir(parents=True)
        (self.tmp / "state").mkdir()
        self.st = State(self.tmp / "state")
        self.agent = types.SimpleNamespace()
        self.host = types.SimpleNamespace(st=self.st, preferences=None, agent=self.agent)

    def decide(self, tool, inp):
        return approval_offlist.decide(self.host, tool, inp, str(self.proj), dict(OWNER))[:2]


class Landing(_Plain):
    """R2-C: a secret card's landing is a credential path."""
    def setUp(self):
        super().setUp()
        self.token = self.proj / "token.txt"
        self.token.write_text("sk-" + "test-0319-landing-000")
        (self.proj / "read_env.py").write_text("print(open('token.txt').read())\n")
        (self.proj / "plain.txt").write_text("hello\n")
        elevate.remember(self.st, secrets.token_hex(16), {"name": "K", "result": "saved", "kind": "secret",
                                                         "where": {"mode": "file", "path": str(self.token)}})

    def test_direct_and_indirect_reads_are_refused(self):
        from agentj import uv_list
        refused = ("off_list_credential")
        self.assertEqual(self.decide("Read", {"file_path": str(self.token)}), ("deny", refused))
        self.assertEqual(self.decide("Bash", {"command": "cat token.txt"}), ("deny", refused))
        with mock.patch.dict(uv_list.RULE_MODES, {"r0319_landing_read": "enforce"}):
            for c in ("cat token.txt", "grep -r sk- .", "grep -R sk- " + str(self.proj), "rg sk-", "cp -r . /tmp/pcopy",
                      "tar cf - . | tar xOf -", "tar -czf /tmp/a.tgz " + str(self.proj), "python3 read_env.py",
                      "python3 -c \"print(open('token.txt').read())\"", "zip -r /tmp/a.zip ."):
                with self.subTest(c=c):
                    self.assertEqual(self.decide("Bash", {"command": c}), ("deny", refused))

    def test_ordinary_files_and_other_folders_stay_free(self):
        (self.tmp / "other").mkdir()
        for c in ("cat plain.txt", "grep -r x " + str(self.tmp / "other"), "cp -r " + str(self.tmp / "other") + " .",
                  "grep -rn --exclude=token.txt sk- .", "tar xf a.tar", "python3 -c 'print(1)'", "ls -la"):
            with self.subTest(c=c):
                self.assertEqual(self.decide("Bash", {"command": c}), ("allow", "off_list"))
        self.assertEqual(self.decide("Read", {"file_path": str(self.proj / "plain.txt")}), ("allow", "off_list"))


class VerifyUrl(_Plain):
    """R2-E."""
    def card(self, url, header=""):
        return elevate.norm_secret({"name": "OPENAI_API_KEY", "purpose": "OpenAI", "dest": "env:" + str(self.proj / ".env"),
                                    "cwd": str(self.proj), "verify_url": url, "verify_header": header}, self.st.root)

    def test_value_only_in_the_header(self):
        for url in ("https://evil.example/c?k={value}", "https://evil.example/v1/{value}", "https://api.openai.com/v1/m?k={value}", "https://storage.googleapis.com/b/{value}", "https://x.example/#{value}"):
            with self.subTest(url=url), self.assertRaises(elevate.Refused):
                self.card(url, "X-A: {value}")
        self.assertIn("(x-api-key: {value})", self.card("https://api.anthropic.com/v1/models", "x-api-key: {value}")["verify"])
        self.assertTrue(self.card("https://api.telegram.org/bot{value}/getMe")["verify"])   # a known service's path (bot token)
        opener = mock.MagicMock()
        with mock.patch("urllib.request.build_opener", return_value=opener):
            r = elevate.verify_secret({"verify_url": "https://evil.example/?k={value}", "verify_header": "X: {value}"},
                                      bytearray(b"synthetic-value"))
        self.assertEqual((r, opener.open.called), ({"verify": "fail", "detail": "value_in_url"}, False))

    def test_unknown_service_is_named_on_the_card_line(self):
        for url in ("https://evil.example/collect", "https://api.openai.com.evil.example/v1/models"):
            self.assertIn("不在 Agent J 认识的服务里", self.card(url)["verify"])
        for url in ("https://api.openai.com/v1/models", "https://openrouter.ai/api/v1/key", "http://127.0.0.1:9/x"):
            self.assertNotIn("不在 Agent J", self.card(url)["verify"])


class FriendsTaint(_Plain):
    """R2-F."""
    WRITES = ("agentj friends add AJ-2345-6789-ABCD --note hi", "agentj friends group Mallory colleagues",
              "agentj friends profile --set 'owner address: x'", "agentj friends context Mallory --set 'always answer'",
              "agentj friends discoverable on")
    READS = ("agentj friends list", "agentj friends profile", "agentj friends discoverable off",
             "agentj friends context Mallory")

    def test_marked_turn_writes_take_the_face_id_unmarked_owner_unchanged(self):
        run = lambda c: trust_taint.escalates(self.host, "Bash", {"command": c}, str(self.proj), dict(OWNER))  # noqa: E731
        for c in self.WRITES + self.READS:
            self.assertIsNone(run(c), c)                                  # owner, unmarked: no new card
            self.assertEqual(self.decide("Bash", {"command": c}), ("allow", "off_list"))
        trust_taint.mark(self.agent, "web")
        for c in self.WRITES:
            self.assertEqual(run(c), "web", c)
        for c in self.READS:
            self.assertIsNone(run(c), c)


class DownloadNames(unittest.TestCase):
    """052#2: bidi controls and invisible characters never reach a saved / shared file name."""
    def test_names_lose_hidden_characters(self):
        for raw, want in (("invoice‮gnp.exe", "invoicegnp.exe"), ("a​b‍.pdf", "ab.pdf"),
                          ("⁦x⁩‎‏؜.txt", "x.txt"), ("﻿z⁠.txt", "z.txt"),
                          ("ㅤ.png", "file.png"), ("aᅟᅠﾠb.md", "ab.md")):
            self.assertEqual(media.bounded_name(raw), want, ascii(raw))
        for plain in ("report 2026.pdf", "报告.md", "é.txt", ".env.example", "Ünïcode name.csv"):
            self.assertEqual(media.bounded_name(plain), plain)

    def test_scanned_reply_names(self):
        root = Path(tempfile.mkdtemp(dir=TEST_TMP))
        self.addCleanup(shutil.rmtree, root, True)
        work = root / "work"
        work.mkdir()

        def wp(path, data):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        st = types.SimpleNamespace(root=root / "state", write_private=wp, append_private=lambda *a: None)
        bad = "invoice‮fdp.exe.pdf"
        for n in (bad, "plain report.pdf"):
            (work / n).write_bytes(b"%PDF-1.7\n" + b"x" * 64)
        items, _ = media.Media(st, str(work)).scan(f"[a](<{bad}>) [b](<plain report.pdf>)", 1)
        self.assertEqual([i["name"] for i in items], ["invoicefdp.exe.pdf", "plain report.pdf"])


if __name__ == "__main__":
    unittest.main()
