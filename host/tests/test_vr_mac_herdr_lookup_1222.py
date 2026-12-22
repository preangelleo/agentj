"""vr-mac-herdr-lookup-1222: on a Mac serve's PATH is system folders only, so the phone's /clear, /model and Stop said Herdr was
not found although ~/.local/bin/herdr was there. serve now looks in the usual install folders without running anything a
fenced Agent can rewrite, says which of the three states it met, and switches an older conversation to a model by full id.

The stand-in `herdr` is a script that answers like Herdr 0.9.5; no real Herdr, Claude Code or network is used."""
import _hermetic  # noqa: F401,I001
import asyncio
import hashlib
import json
import os
import pathlib
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch

import test_shared_read_dialog as read
from agentj import (asr, binaries, doctor, fence, isolation, native_advisory, owner_tool, phone_restart, shared, shared_controls,
                    shared_interrupt, shared_modelswitch as ms, switch_harness, voice)
from agentj.state import State
from test_p0378_compact_stall import OFFER

RULE = "─" * 60
PROMPT = f"● earlier reply\n{RULE}\n❯\xa0\n{RULE}\n  ⏵⏵ auto mode on\n"
PICKER = f"""{RULE}
 Select model
 ❯ 1. Default (recommended)  Opus 5.5 · Best for most
   2. Sonnet                 Sonnet 5.5 · Everyday
   3. Opus                   Opus 5.5 · Complex work

 ● High effort ←/→ to adjust
 Enter to set as default · s to use this session only · Esc to cancel
"""
# Captured from Claude Code 2.1.330 on 2026-12-22 (`/model claude-opus-5-6`, a version that does not know the model).
SWITCH = """● earlier reply
▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔
  Switch model?
  Your next response will be slower and use more tokens
  This conversation is cached for the current model. Switching to claude-opus-5-6 means the full history gets re-read.
  ❯ 1. Yes, switch to claude-opus-5-6
    2. No, go back
  Enter to confirm · Esc to cancel
"""
SET = f"""❯ /model claude-opus-5-6
  ⎿  Set model to claude-opus-5-6 and saved as your default for new sessions
{RULE}
❯\xa0
{RULE}
"""
FAKE = f"""#!{sys.executable}
import json, os, sys
p = os.environ['HERDR_CONFIG_PATH']
s = json.load(open(p))
a = sys.argv[1:]
s['calls'].append(a)
s['env'] = sorted(os.environ)
s['exe'] = os.path.realpath(__file__)
rc, out = 0, {{}}
if s.get('error'):
    rc, out = 1, {{'id': 'cli:agent:list', 'error': s['error']}}
elif a[:2] == ['agent', 'list']:
    out = {{'result': {{'agents': s['agents']}}}}
elif a[:2] == ['agent', 'read']:
    out = s['screen']
elif a[:2] == ['agent', 'prompt']:
    s['screen'] = s['on'].get(a[3], s['screen'])
    if s.get('saves') and 'Set model to' in s['screen']:       # Claude Code saves a typed id as the default
        json.dump({{'model': a[3].split()[1]}}, open(s['saves'], 'w'))
elif a[1:2] and a[1] in ('send-keys', 'send-text'):
    s['screen'] = s['on'].get(' '.join(a[3:]), s['screen'])
json.dump(s, open(p, 'w'))
print(out if isinstance(out, str) else json.dumps(out))
sys.exit(rc)
"""
OLD_SERVER = {"code": "protocol_mismatch", "message": "client protocol 22 is newer than server protocol 19; restart the Herdr server "
              "before using this command. Stop the old server to use the new version.\nStopping exits pane processes."}
OLD_CLIENT = {"code": "protocol_mismatch", "message": "client protocol 19 is older than server protocol 22; upgrade the Herdr client "
              "before using this command"}


class Serve(unittest.IsolatedAsyncioTestCase):
    """A process that hardened its PATH the way serve does, for an owner whose tools are in ~/.local/bin."""
    isolated = False

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(os.path.realpath(tmp.name))
        self.home = self.root / "home"
        self.bin = self.home / ".local/bin"
        self.bin.mkdir(parents=True)
        for d in (self.home, self.home / ".local", self.bin):
            d.chmod(0o755)
        self.book = self.root / "fake.json"
        self.put(calls=[], agents=[], screen=PROMPT, on={})
        self.enterContext(patch.dict(os.environ, {
            "HOME": str(self.home), "PATH": f"{self.bin}:/usr/bin:/bin", "AGENTJ_STATE_DIR": str(self.root / "state"),
            "HERDR_CONFIG_PATH": str(self.book), "FAKE_SECRET_API_KEY": "canary-1222"}))
        for k in ("AGENTJ_OWNER_PATH", "AGENTJ_HERDR", "AGENTJ_CLAUDE_BIN", "SSL_CERT_FILE", "SSL_CERT_DIR"):
            os.environ.pop(k, None)
        self.enterContext(patch.dict(fence.PATHS, clear=True))
        self.enterContext(patch.object(fence, "LIVE", [None]))
        self.enterContext(patch.object(owner_tool, "_home", return_value=str(self.home)))
        self.enterContext(patch.object(owner_tool, "BREW", (str(self.root / "brew"),)))
        self.enterContext(patch.object(owner_tool, "_FOUND", set()))
        for name in ("_SEEN", "_SUMS", "_BAD"):
            self.enterContext(patch.dict(getattr(owner_tool, name), clear=True))
        self.enterContext(patch.object(owner_tool, "_LIST", [float("-inf"), {}]))
        self.ask = self.enterContext(patch.object(owner_tool, "official_list", return_value=None))      # never the network
        real, above = owner_tool._own, str(self.root)        # the folders above the fixture (/tmp) are not what is tested
        self.enterContext(patch.object(owner_tool, "_own", lambda p: above.startswith(p.rstrip("/") + "/") or real(p)))
        exe = fence.exe                  # this computer may have its own /usr/bin/herdr, ffmpeg …: a Mac does not

        def bare(name, override=""):
            if name in owner_tool.TOOLS and not os.environ.get(override or "-"):
                raise fence.Untrusted(name)
            return exe(name, override)
        self.enterContext(patch.object(fence, "exe", bare))
        which = shutil.which
        self.enterContext(patch.object(shutil, "which", lambda name, *a, **k: None if (p := which(name, *a, **k)) and name in owner_tool.TOOLS
                                       and not p.startswith(above) else p))
        self.st = State()
        self.st.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.choose(self.isolated)
        fence.harden_path()

    def put(self, **kw):
        old = json.loads(self.book.read_text()) if self.book.exists() else {}
        self.book.write_text(json.dumps({**old, **kw}))

    def got(self, key="calls"):
        return json.loads(self.book.read_text()).get(key)

    def choose(self, value):
        p = isolation.choice_path(self.st)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.unlink(missing_ok=True)
        if value is not None:
            fd = os.open(p, os.O_CREAT | os.O_WRONLY, 0o600)
            os.write(fd, json.dumps(isolation.record(value)).encode())
            os.close(fd)

    def herdr(self, folder=None, extra="", name="herdr"):
        p = pathlib.Path(folder or self.bin) / name
        p.write_text(FAKE + extra)
        p.chmod(0o755)
        return p

    def sha(self, p):
        return hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest()

    def pin(self, *shas, revoked=()):
        self.enterContext(patch.object(owner_tool, "_book", return_value={
            "source": "x", "revoked": list(revoked), "sha256": {owner_tool._asset(): dict(enumerate(shas))}}))


class IsolationOff(Serve):
    def test_minimal_path_finds_the_owners_herdr(self):
        p = self.herdr()
        self.assertIsNone(shutil.which("herdr"), "fixture: serve's own PATH does not have it")
        self.assertEqual(shared_interrupt.herdr_bin(), str(p))

    def test_homebrew_folder_and_link(self):
        cellar = self.root / "brew/Cellar/herdr/0.9.5/bin"
        cellar.mkdir(parents=True)
        (self.root / "brew/bin").mkdir()
        p = self.herdr(cellar)
        (self.root / "brew/bin/herdr").symlink_to(p)
        for d in (self.root / "brew", *(self.root / "brew").rglob("*")):
            if not d.is_symlink():
                d.chmod(0o755)
        self.assertEqual(shared_interrupt.herdr_bin(), str(p))

    def test_a_file_others_can_change_is_refused(self):
        p = self.herdr()
        self.pin()
        self.ask.return_value = {"0" * 64: "v0.9.9"}
        for bad in (lambda: p.chmod(0o757), lambda: (p.chmod(0o755), self.bin.chmod(0o757)),
                    lambda: (self.bin.chmod(0o755), p.chmod(0o4755))):
            bad()
            self.assertEqual(owner_tool.find("herdr"), (None, "unofficial"))
            self.assertEqual(shared_controls.send({"sessionId": "s"}, "/clear"), "herdr_unofficial")
        p.chmod(0o755)
        self.assertEqual(shared_interrupt.herdr_bin(), str(p), "positive control")
        self.assertEqual(self.got(), [], "nothing refused was ever run")

    def test_other_owner_and_shared_group_are_refused(self):
        p = self.herdr()
        info = os.lstat(p)

        class Other:
            st_uid, st_mode, st_gid = os.getuid() + 1, info.st_mode, info.st_gid
        with patch.object(owner_tool.os, "lstat", return_value=Other):
            self.assertFalse(owner_tool.held(str(p)))
        self.bin.chmod(0o775)
        with patch.object(owner_tool, "_private_group", return_value=False):
            self.assertFalse(owner_tool.held(str(p)))
        with patch.object(owner_tool, "_private_group", return_value=True):
            self.assertTrue(owner_tool.held(str(p)))

    def test_private_group_means_nobody_else(self):
        import grp
        import pwd
        me = pwd.getpwuid(os.getuid())

        def ask(name=me.pw_name, mem=(), others=(), gid=me.pw_gid, path="/home/x"):
            users = [me, *[pwd.struct_passwd((o, "x", 4242, gid, "", "/", "/bin/sh")) for o in others]]
            with patch.object(grp, "getgrgid", return_value=grp.struct_group((name, "x", gid, list(mem)))), \
                    patch.object(pwd, "getpwall", return_value=users), \
                    patch.object(owner_tool.os, "getxattr", side_effect=OSError, create=True):
                return owner_tool._private_group(path, gid)
        self.assertTrue(ask())
        self.assertFalse(ask(name="staff"))
        self.assertFalse(ask(mem=["mallory"]))
        self.assertFalse(ask(others=["mallory"]), "a primary member is not in gr_mem")
        with patch.object(owner_tool.sys, "platform", "darwin"), patch.object(owner_tool, "BREW", ("/opt/homebrew",)):
            self.assertTrue(ask(name="admin", gid=80, mem=["root", me.pw_name], path="/opt/homebrew/bin"))
            self.assertFalse(ask(name="admin", gid=80, mem=["root", me.pw_name], path="/Users/x/.local/bin"))
            self.assertFalse(ask(name="admin", gid=80, mem=["root", me.pw_name, "kid"], path="/opt/homebrew/bin"))

    def test_only_the_usual_folders_are_run_from(self):
        work = self.root / "work"
        work.mkdir()
        self.herdr(work)
        with patch.object(fence, "owner_path", return_value=f"{work}:/usr/bin"):
            self.assertEqual(owner_tool.find("herdr"), (None, "refused"))
        self.assertEqual(owner_tool.find("herdr"), (None, "missing"))

    def test_switched_on_midway_the_next_command_refuses(self):
        p = self.herdr()
        self.put(agents=[{"pane_id": "w1:p1", "agent_status": "idle", "agent_session": {"value": "s"}}])
        self.assertEqual(shared_interrupt._agents(str(p)), [], "a path nobody looked up is not run")
        self.assertEqual(shared_interrupt.herdr_bin(), str(p))
        self.assertTrue(shared_interrupt._agents(str(p)))
        n = len(self.got())
        self.choose(True)
        self.assertEqual(shared_interrupt._agents(str(p)), [])
        self.assertIsNone(ms.screen(str(p), "w1:p1"))
        self.choose(None)
        self.assertEqual(shared_interrupt._agents(str(p)), [], "no readable choice counts as on")
        self.assertEqual(len(self.got()), n)

    def test_herdr_gets_none_of_the_services_secrets(self):
        self.herdr()
        shared_interrupt._agents(shared_interrupt.herdr_bin())
        env = self.got("env")
        self.assertNotIn("FAKE_SECRET_API_KEY", env)
        self.assertEqual([k for k in env if k.startswith("AGENTJ")], [])
        self.assertIn("HOME", env)

    def test_other_tools_of_the_owner(self):
        for name in ("ffmpeg", "voxtype", "espeak-ng"):
            self.assertIsNone(owner_tool.which(name))
            p = self.herdr(name=name)
            self.assertEqual(owner_tool.which(name), str(p))
            self.choose(True)
            self.assertEqual(owner_tool.find(name), (None, "refused"))
            with self.assertRaises(PermissionError):
                owner_tool.env(str(p))
            self.choose(False)
        self.herdr(name="gog")
        self.assertTrue(owner_tool.installed("gog"))
        self.assertIsNone(owner_tool.which("gog"), "presence only: not one of TOOLS")
        self.herdr(name="say-it")
        self.assertEqual(voice.owner_tool.command("say-it"), str(self.bin / "say-it"))
        self.choose(True)
        self.assertIsNone(owner_tool.command("say-it"))

    def test_capability_probe_asks_again_and_hands_over_no_secrets(self):
        from agentj import capability
        p = self.herdr(name="ffmpeg")
        self.assertEqual(owner_tool.which("ffmpeg"), str(p))
        with patch.dict(os.environ, {"DB_PASSWORD": "x", "AGENTJ_SOMETHING": "x"}):
            capability._probe_cli({"exe": str(p)}, {})
            self.assertEqual([k for k in self.got("env") if k.startswith(("DB_", "AGENTJ"))], [])
            n = len(self.got())
            self.choose(True)
            self.assertEqual(capability._probe_cli({"exe": str(p)}, {}), "permission_denied")
        self.assertEqual(len(self.got()), n)

    def test_a_link_to_a_file_of_another_name(self):
        p = self.herdr(name="herdr-macos-aarch64")
        (self.bin / "herdr").symlink_to(p)
        got = shared_interrupt.herdr_bin()
        self.assertEqual(got, str(p))
        self.assertTrue(owner_tool.usable(got))

    def test_voxtype_state_word(self):
        with patch.object(asr, "settings", return_value={"engine": "voxtype"}):
            self.assertEqual(asr.ready_state(), "not_installed")
            self.herdr(name="voxtype")
            self.assertEqual(asr.ready_state(), "ready")


class IsolationOn(Serve):
    isolated = True

    def test_official_copy_runs_and_the_owners_file_never_does(self):
        p = self.herdr()
        self.pin(self.sha(p))
        got = shared_interrupt.herdr_bin()
        self.assertTrue(got.startswith(str(self.st.root)), got)
        self.assertEqual(stat.S_IMODE(os.stat(got).st_mode), 0o500)
        shared_interrupt._agents(got)
        self.assertEqual(self.got("exe"), got)
        self.assertEqual(shared_interrupt._agents(str(p)), [], "the owner's path itself stays refused")
        self.ask.assert_not_called()

    def test_planted_file_is_refused_and_named_unofficial(self):
        p = self.herdr()
        self.pin(self.sha(p))
        self.assertTrue(shared_interrupt.herdr_bin())
        self.herdr(extra="# planted\n")                      # a fenced Agent can do this
        self.ask.return_value = {"0" * 64: "v0.9.9"}
        self.assertEqual(owner_tool.find("herdr"), (None, "unofficial"))
        self.assertEqual(shared_controls.send({"sessionId": "s"}, "/clear"), "herdr_unofficial")
        self.assertEqual(self.got(), [])
        shared_interrupt.herdr_bin()
        self.assertEqual(self.ask.call_count, 1, "a refused file does not cause a request per poll")

    def test_not_fooled_by_the_main_session_running_unfenced(self):
        """Ruling B: with the switch on, tasks and avatars beside a shared session can still write ~/.local/bin."""
        self.herdr()
        self.pin()
        self.assertIsNone(shared_interrupt.herdr_bin())
        self.assertEqual(self.got(), [])

    def test_herdr_updated_itself_to_a_new_official_release(self):
        p = self.herdr()
        self.pin(self.sha(p))
        first = shared_interrupt.herdr_bin()
        self.herdr(extra="# 0.9.6\n")
        self.ask.return_value = {self.sha(p): "v0.9.6"}
        second = shared_interrupt.herdr_bin()
        self.assertTrue(second and second != first)
        self.assertFalse(os.path.exists(first), "the old copy is gone")
        self.ask.return_value = None                         # offline later, in a new process: remembered
        owner_tool._SEEN.clear()
        owner_tool._LIST[:] = float("-inf"), {}
        self.assertEqual(shared_interrupt.herdr_bin(), second)
        self.choose(True)                                    # a new choice of the switch: checked again
        self.assertEqual(owner_tool.find("herdr"), (None, "unchecked"))

    def test_offline_is_not_called_unofficial(self):
        self.herdr()
        self.pin()
        self.assertEqual(shared_controls.send({"sessionId": "s"}, "/clear"), "herdr_unchecked")

    def test_withdrawn_release_loses_its_copy(self):
        p = self.herdr()
        self.pin(self.sha(p))
        got = shared_interrupt.herdr_bin()
        owner_tool._SEEN.clear()
        self.pin(self.sha(p), revoked=[self.sha(p)])
        self.assertEqual(owner_tool.find("herdr"), (None, "unofficial"))
        self.assertFalse(os.path.exists(got))

    def test_altered_copy_is_made_again_not_run(self):
        p = self.herdr()
        self.pin(self.sha(p))
        got = pathlib.Path(shared_interrupt.herdr_bin())
        got.chmod(0o700)
        got.write_text("#!/bin/sh\nexit 0\n")
        self.assertFalse(owner_tool.usable(str(got)))
        self.assertEqual(self.sha(shared_interrupt.herdr_bin()), self.sha(p))

    def test_swapped_while_copied_and_not_a_file(self):
        p = self.herdr()
        self.pin(self.sha(p))
        real = owner_tool._read

        def swap(seed, out=None):
            if out is not None:
                self.herdr(extra="# swapped\n")
            return real(seed, out)
        with patch.object(owner_tool, "_read", side_effect=swap):
            self.assertIsNone(shared_interrupt.herdr_bin())
        p.unlink()
        os.mkfifo(p, 0o755)
        with patch.object(owner_tool, "candidates", return_value=[str(p)]):
            self.assertIsNone(shared_interrupt.herdr_bin())

    def test_damaged_record_and_doctor_offline(self):
        self.herdr()
        self.pin()
        (owner_tool._folder() / owner_tool.KNOWN).write_text(json.dumps({self.sha(self.bin / "herdr"): [1, 2, {}, "x"]}))
        self.assertEqual(owner_tool.find("herdr", serve=True, ask=False), (None, "unchecked"))
        self.ask.assert_not_called()

    def test_only_root_owned_ca_files_count(self):
        import ssl
        mine = self.root / "ca.pem"
        mine.write_text("x")
        loaded = []

        class Ctx:
            def __init__(self, *_a): pass

            def load_verify_locations(self, **kw): loaded.append(kw)
        paths = type("P", (), {"openssl_cafile": str(mine), "openssl_capath": None})
        with patch.object(ssl, "SSLContext", Ctx), patch.object(ssl, "get_default_verify_paths", return_value=paths), \
                patch.object(owner_tool, "CA_FILES", ("/etc/ssl/trusted.pem",)), patch.object(owner_tool.os.path, "exists", return_value=True), \
                patch.object(fence, "trusted", lambda p: str(p).startswith("/etc/")), patch.dict(os.environ, {"SSL_CERT_FILE": str(mine)}):
            owner_tool._tls()
            self.assertEqual(loaded, [{"cafile": "/etc/ssl/trusted.pem"}])
            loaded.clear()
            with patch.dict(os.environ, {"SSL_CERT_DIR": "/etc/ssl"}):       # a folder without hash links would load nothing
                owner_tool._tls()
        self.assertEqual(loaded, [{"capath": "/etc/ssl"}, {"cafile": "/etc/ssl/trusted.pem"}])

    async def test_never_asks_the_network_on_the_event_loop(self):
        self.herdr()
        self.pin()
        self.assertEqual(owner_tool.find("herdr"), (None, "unchecked"))
        self.ask.assert_not_called()

    def test_what_counts_as_an_official_release(self):
        import io
        import urllib.request
        name, good = owner_tool._asset(), "a" * 64
        rel = {"tag_name": "v1", "draft": False, "prerelease": False, "immutable": True,
               "assets": [{"name": name, "digest": "sha256:" + good}, {"name": name + ".sig", "digest": "sha256:" + "b" * 64}]}
        rows = [rel] + [{**rel, k: v, "assets": [{"name": name, "digest": "sha256:" + c * 64}]}
                        for k, v, c in (("draft", True, "c"), ("prerelease", True, "d"), ("immutable", False, "e"))]
        body = io.BytesIO(json.dumps(rows).encode())
        seen = []

        class Opener:
            def open(self, req, timeout):
                seen.append((req.full_url, dict(req.header_items())))
                return body
        real = self.official
        with patch("agentj.update.auto_enabled", return_value=True), patch.object(urllib.request, "build_opener", return_value=Opener()):
            self.assertEqual(real(name), {good: "v1"})
        self.assertTrue(seen[0][0].startswith("https://api.github.com/repositories/"))
        self.assertEqual(seen[0][1]["User-agent"], "agentj")
        with patch("agentj.update.auto_enabled", return_value=False), \
                patch.object(urllib.request, "build_opener", side_effect=AssertionError("asked while off")):
            self.assertIsNone(real(name))

    official = staticmethod(owner_tool.official_list)

    def test_shipped_list(self):
        book = json.loads(pathlib.Path(owner_tool.__file__).with_name("herdr_pins.json").read_text())
        self.assertEqual(set(book["sha256"]), {f"herdr-{o}-{a}" for o in ("macos", "linux") for a in ("aarch64", "x86_64")})
        self.assertEqual(book["sha256"]["herdr-macos-aarch64"]["0.9.5"], "fb77c2232a05a8035421382c894392f4174e4e38a18e48af3dd0290157c3a7e2")
        for rows in book["sha256"].values():
            self.assertTrue(all(len(v) == 64 for v in rows.values()))


class Words(Serve):
    ONE = {"no_herdr": ("没装 Herdr", "not installed"), "herdr_unofficial": ("官方发布的版本对不上", "official Herdr release"),
           "herdr_refused": ("没通过安全检查", "safety check"), "herdr_unchecked": ("连不上官方发布清单", "cannot be reached"),
           "no_exact_pane": ("不是开在 Herdr 里", "not open inside it"), "herdr_old_server": ("还是旧版本", "old version"),
           "herdr_old_client": ("比正在运行的旧", "older than the one running"), "claude_too_old": ("Claude Code 太旧", "that is too old")}

    def test_each_state_has_its_own_sentence_and_one_way(self):
        self.assertEqual(set(self.ONE), set(shared_controls.ROUTELESS))
        for name in ("clear", "compact", "model"):
            for why, words in self.ONE.items():
                for i, lang in enumerate(("zh", "en")):
                    t = shared_controls.failed(lang, name, why)
                    self.assertIn(words[i], t)
                    self.assertIn("/" + name, t)
                    self.assertIn("从手机再发一次" if lang == "zh" else "from the phone again", t)
                    self.assertNotIn(why, t)
                    self.assertEqual([w for w, v in self.ONE.items() if v[i] in t], [why], "no two states share words")
                    self.assertNotIn("独立会话" if lang == "zh" else "separate session", t, "one way, not a list of them")

    def test_version_mismatch_is_told_apart(self):
        p = str(self.herdr())
        for err, why in ((OLD_SERVER, "herdr_old_server"), (OLD_CLIENT, "herdr_old_client"),
                         ({"code": "server_not_running", "message": "no herdr server is running"}, "no_exact_pane")):
            self.put(error=err)
            self.assertEqual(shared_controls.send({"sessionId": "s"}, "/clear"), why)
            self.assertEqual(ms.apply({"sessionId": "s"}, "opus-5.6", None)["why"], why)
        self.put(error=None)
        self.assertEqual(shared_interrupt.no_pane(p), "no_exact_pane")

    def test_doctor_answers_as_the_service_would(self):
        self.herdr()
        self.choose(True)
        self.pin()
        with patch.object(doctor.State, "agent_config", return_value={"kind": "claude", "session_mode": "shared", "dir": str(self.root)}), \
                patch.object(doctor.State, "exists", return_value=True), patch.object(shared, "claude_sessions", return_value=[]), \
                patch.object(fence, "gated", return_value=False), patch.object(doctor, "_fenced", return_value=False), \
                patch.object(shutil, "which", return_value=str(self.bin / "herdr")):
            row = doctor.check_shared_controls(self.st)
            self.assertIn("连不上官方发布清单", json.dumps(row, ensure_ascii=False))
            self.ask.reset_mock()
            owner_tool._LIST[:] = float("-inf"), {}
            with patch.object(fence, "gated", return_value=True):    # asked from inside the service: offline stays offline
                doctor.check_shared_controls(self.st, True)
                self.ask.assert_not_called()
                doctor.check_shared_controls(self.st)
                self.ask.assert_called()

    def test_agent_switch_says_how_to_change_the_model(self):
        r = {"ok": False, "reason": "same", "target": "claude", "from": "claude", "model": "claude-opus-5-6"}
        self.assertIn("/model claude-opus-5-6", switch_harness._say(r, "zh"))
        self.assertIn("/model claude-opus-5-6", switch_harness._say(r, "en"))
        with patch.object(switch_harness, "current_kind", return_value="claude"):
            self.assertEqual(switch_harness.request(self.st, "claude", "claude-opus-5-6")["model"], "claude-opus-5-6")


class Phone(Serve):
    """The phone's commands through the stand-in Herdr, with serve's minimal PATH."""
    card, tap = read.Paired.card, read.Paired.tap

    async def asyncSetUp(self):
        from test_l1 import Phone as Remote, _host, _ready, _state
        st = _state(str(self.root))
        h = self.h = _host(st, [])
        self.phone = Remote(st)
        self.client = _ready(h, self.phone)
        self.client.p33 = True
        h.agent_cfg = {"kind": "claude", "dir": str(self.root), "session_mode": "shared"}
        a = self.a = h.agent = shared.SharedClaudeAgent(h, h.agent_cfg)
        a.session = dict(sessionId="fixture", pid=os.getpid(), startedAt=1, version="2.1.330",
                         procStart=read.dialog.process_evidence.row(os.getpid())[2])
        self.row = dict(a.session, status="idle", waitingFor=None, statusUpdatedAt=42)
        a.state.status = "idle"
        self.desk = a.menu_desk
        self.addAsyncCleanup(self.desk.stop)
        self.enterContext(patch.object(native_advisory, "registry", return_value=self.row))
        self.enterContext(patch.object(shared_interrupt, "_pane_from_env", return_value=None))
        self.enterContext(patch("agentj.shared_tmux_read.read", return_value=None))
        self.enterContext(patch.object(ms, "STEP_S", .01))
        (self.home / ".claude").mkdir(mode=0o700)
        self.enterContext(patch.object(shared, "session_config", return_value=str(self.home / ".claude")))   # not this test process's own
        self.reading = {"model_name": "Opus 5.5", "effort": "high", "source_at": 0}
        self.enterContext(patch.object(a, "_read_native", side_effect=lambda: shared.versioned(dict(self.reading))))
        self.notices = []
        self.enterContext(patch.object(h, "agent_notice", side_effect=lambda t, **k: self.notices.append((t, k))))
        a._control_ready = AsyncMock(return_value=(True, "idle", None))
        self.herdr()
        self.put(agents=[{"pane_id": "w1:p1", "agent_status": "idle", "terminal_id": "t1", "agent_session": {"value": "fixture"}}],
                 on={"/model": PICKER, "esc": PROMPT})

    def model_now(self, name, **kw):
        self.reading.update(model_name=name, source_at=time.time() + 60, **kw)

    async def test_clear(self):
        async def native():
            while ["agent", "prompt", "w1:p1", "/clear"] not in self.got():
                await asyncio.sleep(.01)
            self.a.control_accepted.set()
            self.a.control_ack.set()
        ack = asyncio.create_task(native())
        res = await self.a.command("clear", "")
        await asyncio.wait_for(ack, 5)
        self.assertNotIn("Herdr", res.text)
        self.assertEqual([c for c in self.got() if c[1] == "prompt"], [["agent", "prompt", "w1:p1", "/clear"]])

    async def test_stop(self):
        self.put(agents=[{"pane_id": "w1:p1", "agent_status": "working", "agent_session": {"value": "fixture"}}])
        self.assertEqual(await asyncio.to_thread(shared_interrupt.interrupt, self.a.session), "sent")
        self.assertIn(["agent", "send-keys", "w1:p1", "esc"], self.got())

    async def test_old_conversation_takes_a_new_model_by_full_id(self):
        """Second Mac, 12-22 13:07: 2.1.330 lists no Opus 5.6 but takes `/model claude-opus-5-6`."""
        settings = self.home / ".claude/settings.json"
        settings.write_text(json.dumps({"model": "opus"}))
        self.put(saves=str(settings), on={"/model": PICKER, "esc": PROMPT, "/model claude-opus-5-6": SET})
        for word in ("claude-opus-5-6", "opus-5.6"):
            self.put(calls=[], screen=PROMPT)
            self.reading.update(model_name="Opus 5.5", source_at=0)
            self.a.model_pending = None
            asyncio.get_running_loop().call_later(.3, self.model_now, "claude-opus-5-6")    # an unknown model is shown by its id
            res = await self.a.command("model", word)
            self.assertEqual(res.kind, "ok", res.text)
            self.assertIn(["agent", "prompt", "w1:p1", "/model claude-opus-5-6"], self.got())
            self.assertIn("Opus 5.6", res.text)
            self.assertEqual(json.loads(settings.read_text()), {"model": "opus"}, "Claude Code saved the typed model as the default: put back")
            self.assertIn("仅本会话", res.text, "true now: the default went back to what it was")

    async def test_nothing_is_typed_until_the_picker_has_closed(self):
        """Measured on 2.1.330: "/model …" typed right behind the picker's Esc was swallowed."""
        typed, looks = [], [0]

        class Via:                       # Herdr's way in, without Herdr
            closes = 4
            status = refresh = lambda self: "idle"
            draft = staticmethod(ms.draft_of)
            keys = lambda self, *names: True

            def screen(self):
                looks[0] += 1
                return PROMPT if looks[0] >= self.closes else PICKER

            def prompt(self, text):
                typed.append((looks[0], text))
                return True
        self.enterContext(patch.object(ms, "TYPED_WAIT_S", 0))
        self.assertEqual(ms._type_full_id(Via(), "claude-opus-5-6", self.a.model_guard, lambda s: None), "did_not_settle")
        self.assertEqual(typed, [(4, "/model claude-opus-5-6")])
        Via.closes = 10 ** 6
        self.assertEqual(ms._type_full_id(Via(), "claude-opus-5-6", self.a.model_guard, lambda s: None), "not_typed")
        self.assertEqual(len(typed), 1)
        self.assertTrue(self.a.model_guard.clear, "nothing was typed: no default to put back")

    async def test_switch_model_box_is_the_owners_card(self):
        self.put(on={"/model": PICKER, "esc": PROMPT, "/model claude-opus-5-6": SWITCH, "w1:p1 1": SET, "1": SET})
        res = await self.a.command("model", "claude-opus-5-6")
        self.assertEqual(res.kind, "info")
        self.assertIn("还差一步", res.text)
        self.assertNotIn("model_confirmation", res.text)
        self.row.update(status="waiting", waitingFor="dialog open", statusUpdatedAt=43)
        self.a._reg_status = "waiting"
        await self.desk.poll()
        q = await self.card(self.desk.task)
        self.assertEqual(q.qs[0]["q"], "Switch model?")
        self.assertNotIn(["pane", "send-text", "w1:p1", "1"], self.got(), "nothing chosen for the owner")
        self.tap(q, 1)
        await self.desk.task
        self.assertIn(["pane", "send-text", "w1:p1", "1"], self.got())

    async def test_effort_left_behind_by_the_box_is_said(self):
        self.put(on={"/model": PICKER, "esc": PROMPT, "/model claude-opus-5-6": SWITCH})
        self.assertIn("思考强度", (await self.a.command("model", "claude-opus-5-6 low")).text)
        self.put(screen=PROMPT, on={"/model": PICKER, "esc": PROMPT, "/model claude-opus-5-6": SWITCH})
        self.assertNotIn("思考强度", (await self.a.command("model", "claude-opus-5-6")).text)

    async def test_autocompact_offer_is_never_answered_for_the_owner(self):
        self.put(screen=OFFER, on={"esc": PROMPT, "enter": "CHANGED"})
        self.row.update(status="waiting", waitingFor="dialog open")
        self.a._reg_status = "waiting"
        res = await self.a.command("model", "claude-opus-5-6")
        self.assertEqual(res.kind, "info", res.text)         # waits for the box to be answered, types nothing into it
        self.assertEqual(self.a.model_pending["model"], "opus-5.6")
        self.assertEqual([c for c in self.got() if c[1] != "list" and c[1] != "read"], [])
        await self.desk.poll()
        q = await self.card(self.desk.task)
        self.assertEqual(q.qs[0]["q"], "We recommend compacting earlier")
        self.tap(q, len(q.qs[0]["o"]))                      # "esc not now": the setting stays as it was
        await self.desk.task
        sent = [c for c in self.got() if c[1] in ("send-keys", "send-text", "prompt")]
        self.assertEqual(sent, [["agent", "send-keys", "w1:p1", "esc"]])

    async def test_no_way_in_says_which(self):
        self.put(agents=[])
        res = await self.a.command("model", "claude-opus-5-6")
        self.assertIn("不是开在 Herdr 里", res.text)
        (self.bin / "herdr").unlink()
        self.assertIn("没装 Herdr", (await self.a.command("model", "opus-5.6")).text)
        self.assertIn("没装 Herdr", (await self.a.command("clear", "")).text)
        await self.a.model_set({"effort": "low"})            # the model label carries a code only: said in the conversation
        self.assertIn("没装 Herdr", self.notices[-1][0])

    async def test_refused_switch_in_an_outdated_conversation_offers_the_update(self):
        self.enterContext(patch.object(self.a, "MODEL_WATCH", .05))
        self.put(on={"/model": PICKER, "esc": PROMPT})       # nothing the service accepted
        with patch.object(binaries, "claude_version", return_value=(2, 1, 354)), patch.object(shared, "_bin", return_value="/x/claude"), \
                patch.object(self.h, "agent_recovery_notice") as button:
            res = await self.a.command("model", "opus-9.9")
            self.assertEqual(res.kind, "error")
            self.assertIn("先更新会话", button.call_args.args[0])
            self.assertIn("2.1.330", button.call_args.args[0])
            with patch.object(phone_restart, "terminal_restart_required", return_value=True):
                await self.a.command("model", "opus-9.9")
            self.assertIn("claude --continue", self.notices[-1][0])
            self.assertEqual(button.call_count, 1)

    async def test_own_background_terminal_needs_no_herdr(self):
        (self.bin / "herdr").unlink()
        own, typed = self.own()
        got = []

        async def claude():              # what Claude Code draws for each thing typed
            while True:
                if data := typed():
                    got.append(data)
                    self.show({b"/model\r": PICKER, b"\x1b": PROMPT, b"/model claude-opus-5-6\r": SET}[data])
                await asyncio.sleep(.01)
        self.show(PROMPT)
        task = asyncio.create_task(claude())
        self.addCleanup(task.cancel)
        self.enterContext(patch.object(ms, "TYPED_WAIT_S", 1))
        res = await asyncio.to_thread(ms.apply, self.a.session, "opus-5.6", None, guard=self.a.model_guard, own=own)
        self.assertEqual((res["result"], res["direct"]), ("sent", True))
        self.assertEqual(got, [b"/model\r", b"\x1b", b"/model claude-opus-5-6\r"])

    def own(self):
        """Agent J's own terminal as shared.py drives it: a real pty, the real screen."""
        import pty
        import tty
        master, slave = pty.openpty()
        tty.setraw(slave)
        os.set_blocking(slave, False)
        self.slave = slave
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        self.a.session["version"] = "2.1.330"
        self.a.master, self.a.native = master, type("N", (), {"pid": self.a.session["pid"], "returncode": None})()
        self.enterContext(patch.object(self.a, "_asks_open", return_value=False))
        self.addCleanup(setattr, self.a, "native", None)

        def typed():
            try:
                return os.read(slave, 4096)
            except BlockingIOError:
                return b""
        self.enterContext(patch.object(ms.Own, "READY_S", .3))
        return ms.Own(self.a, asyncio.get_running_loop()), typed

    def show(self, text):
        self.desk.surface.feed(b"\x1b[2J\x1b[H" + text.replace("\n", "\r\n").encode())

    async def test_own_terminal_gets_no_enter_on_a_dialog(self):
        """Review finding 2: a permission box that opens meanwhile must never be answered by our Enter or a digit."""
        own, typed = self.own()
        box = f"{RULE}\n Bash command\n   rm -rf build\n Do you want to proceed?\n ❯ 1. Yes\n   2. No\n Esc to cancel\n"

        async def press(text):
            return await asyncio.to_thread(own.prompt, text)
        self.show(PROMPT)
        self.assertTrue(await press("/model claude-opus-5-6"))
        self.assertEqual(typed(), b"/model claude-opus-5-6\r", "one chunk, as /compact")
        for name, change in (("dialog", lambda: self.show(box)), ("offer", lambda: self.show(OFFER)), ("picker", lambda: self.show(PICKER)),
                             ("draft", lambda: self.show(PROMPT.replace("❯\xa0", "❯\xa0my words"))),
                             ("hook", lambda: setattr(self.a.state, "status", "waiting")),
                             ("card", lambda: self.a.open_cards.update(x=[1])),
                             ("registry", lambda: self.row.update(status="waiting", waitingFor="permission prompt")),
                             ("registered dialog", lambda: self.row.update(status="waiting", waitingFor="dialog open")),
                             ("stop", lambda: setattr(self.a, "halting", True)),
                             ("gone", lambda: setattr(self.a.native, "returncode", 1))):
            with self.subTest(name):
                self.show(PROMPT)
                change()
                self.assertFalse(await press("/model claude-opus-5-6"))
                self.assertEqual(typed(), b"")
                self.a.state.status, self.a.halting, self.a.native.returncode = "idle", False, None
                self.a.open_cards.clear()
                self.row.update(status="idle", waitingFor=None)
        self.show(box)
        self.assertFalse(await asyncio.to_thread(own.keys, "s"), "picker keys only into the picker")
        self.show(PICKER)
        self.assertTrue(await asyncio.to_thread(own.keys, "down"))
        self.assertEqual(typed(), b"\x1b[B")
        self.show(PROMPT)
        os.write(self.slave, box.encode())                   # drawn, but not on our screen yet
        self.assertFalse(await press("/model claude-opus-5-6"))
        self.assertEqual(typed(), b"")

    async def test_own_terminal_waits_whatever_poll_answers(self):
        """macOS answers POLLNVAL for a terminal: not "nothing unread". There select() is asked."""
        own, typed = self.own()
        self.show(PROMPT)
        odd = type("Odd", (), {"register": lambda *a: None, "poll": lambda s, t: [(9, 0x20)]})
        with patch("select.poll", odd):
            self.assertFalse(await asyncio.to_thread(own.prompt, "/model claude-opus-5-6"))
            self.assertEqual(typed(), b"")
            with patch.object(ms, "sys", Mock(wraps=sys, platform="darwin")):
                self.assertTrue(await asyncio.to_thread(own.prompt, "/model claude-opus-5-6"))
                self.assertEqual(typed(), b"/model claude-opus-5-6\r")
                os.write(self.slave, b"x")
                self.assertFalse(await asyncio.to_thread(own.prompt, "/model claude-opus-5-6"))

    async def test_own_terminal_with_an_old_claude_gets_the_enter_apart(self):
        """Too old to take text and Enter in one chunk: the Enter goes only once the text stands alone in the box."""
        own, typed = self.own()
        self.a.session["version"] = "2.1.296"
        self.show(PROMPT)
        job = asyncio.create_task(asyncio.to_thread(own.prompt, "/model"))
        while not (got := typed()):
            await asyncio.sleep(.01)
        self.assertEqual(got, b"/model")
        await asyncio.sleep(.3)
        self.assertEqual(typed(), b"")
        self.show(PROMPT.replace("❯\xa0", "❯\xa0/model"))
        self.assertTrue(await job)
        self.assertEqual((typed(), self.got()), (b"\r", []))

    async def test_no_answer_means_no_blind_effort_step(self):
        self.enterContext(patch.object(ms, "TYPED_WAIT_S", .1))
        self.put(on={"/model": PICKER, "esc": PROMPT})
        got = await asyncio.to_thread(ms.apply, self.a.session, "opus-5.6", "low", lambda s: None, self.a.model_guard)
        self.assertEqual((got["result"], got["why"]), ("failed", "did_not_settle"))
        self.assertEqual([c[3] for c in self.got() if c[1] == "prompt"], ["/model", "/model claude-opus-5-6"])

    async def test_the_grey_hint_of_a_cleared_conversation_is_no_draft(self):
        hint = PROMPT.replace("❯\xa0", '❯\xa0Try "edit <filepath> to…"')
        self.assertEqual(ms.draft_of(hint), "")
        self.assertEqual(ms.draft_of(hint.replace("…\"", "…\" please")), 'Try "edit <filepath> to…" please')
        self.put(screen=hint, on={"/model": PICKER, "esc": hint, "/model claude-opus-5-6": SET})
        self.enterContext(patch.object(ms, "TYPED_WAIT_S", .1))
        got = await asyncio.to_thread(ms.apply, self.a.session, "opus-5.6", None, lambda s: None, self.a.model_guard)
        self.assertEqual(got["result"], "sent")

    async def test_restart_in_place_updates_the_version(self):
        self.assertEqual(self.a.session["version"], "2.1.330")
        self.row["version"] = "2.1.354"
        task = asyncio.create_task(self.a.observe())
        try:
            for _ in range(200):
                if self.a.session["version"] == "2.1.354":
                    break
                await asyncio.sleep(.01)
        finally:
            task.cancel()
        self.assertEqual(self.a.session["version"], "2.1.354")


class SeveralClaudes(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.home = pathlib.Path(os.path.realpath(tmp.name))

    def npm(self, node, version):
        pkg = self.home / f".nvm/versions/node/{node}/lib/node_modules/@anthropic-ai/claude-code"
        (pkg / "bin").mkdir(parents=True)
        (pkg / "package.json").write_text(json.dumps({"name": "@anthropic-ai/claude-code", "version": version}))
        exe = pkg / "bin/claude.exe"
        exe.write_text("binary")
        exe.chmod(0o755)
        link = self.home / f".nvm/versions/node/{node}/bin/claude"
        link.parent.mkdir(parents=True)
        link.symlink_to(exe)
        return exe

    def brew(self, version):
        exe = self.home / f"brew/Caskroom/claude-code/{version}/claude"
        exe.parent.mkdir(parents=True)
        exe.write_text("binary")
        exe.chmod(0o755)
        (self.home / "brew/bin").mkdir()
        (self.home / "brew/bin/claude").symlink_to(exe)
        return exe

    def test_a_conversation_never_goes_on_with_an_older_one(self):
        new, old = self.npm("v22.1.0", "2.1.354"), self.brew("2.1.97")
        env = {"HOME": str(self.home), "PATH": f"{self.home}/brew/bin:/usr/bin"}      # the service was set up without nvm
        path = binaries.resolve("claude", env)["path"]
        self.assertEqual(path, str(old), "fixture: PATH order alone picks Homebrew's old one")
        self.assertEqual(binaries.claude_version(path), (2, 1, 97))
        self.assertEqual(binaries.claude_version(new), (2, 1, 354), "not the Node version in the path")
        self.assertEqual(binaries.claude_for("2.1.330", path, env), str(new))
        self.assertEqual(binaries.claude_for("2.1.97", path, env), path, "the owner's order holds where it is not older")
        self.assertEqual(binaries.claude_for(None, path, env), path)
        self.assertEqual(binaries.claude_for("2.1.330", path, {**env, "AGENTJ_CLAUDE_BIN": path}), path, "an explicit pin wins")
        self.assertEqual(binaries.claude_for("2.1.400", path, env), path, "nothing newer: unchanged")

    def test_a_planted_newer_one_does_not_replace_a_root_owned_one(self):
        """Review finding 1, isolation on: ~/.nvm can be written from inside the fence."""
        planted, system = self.npm("v99.0.0", "99.0.0"), self.brew("2.1.97")
        env = {"HOME": str(self.home), "PATH": "/usr/bin"}
        root = str(self.home / "brew")
        for off, want in ((False, str(system)), (True, str(planted))):
            with patch.object(fence, "trusted", lambda p: str(p).startswith(root)), patch.object(fence, "isolation_off", return_value=off):
                self.assertEqual(binaries.claude_for("98.0.0", str(system), env), want)

    def test_reading_a_version_never_blocks_or_breaks(self):
        exe = self.npm("v22.1.0", "2.1.354")
        pkg = exe.parent.parent / "package.json"
        for make in (lambda: os.mkfifo(pkg), lambda: pkg.write_text("[" * 60000), lambda: pkg.write_text("x" * 70000),
                     lambda: pkg.symlink_to("/dev/zero")):
            pkg.unlink()
            make()
            t = time.monotonic()
            self.assertIsNone(binaries.claude_version(exe))
            self.assertLess(time.monotonic() - t, 2)

    def test_a_pipe_named_claude_is_passed_over(self):
        old, new = self.brew("2.1.97"), self.npm("v22.1.0", "2.1.354")
        (self.home / ".local/bin").mkdir(parents=True)
        os.mkfifo(self.home / ".local/bin/claude", 0o755)
        got = []
        job = threading.Thread(target=lambda: got.append(binaries.claude_for("2.1.330", str(old), {"HOME": str(self.home), "PATH": ""})), daemon=True)
        job.start()
        job.join(10)
        self.assertEqual(got, [str(new)])

    def test_the_older_pin_name_wins_too(self):
        self.npm("v22.1.0", "2.1.354")
        old = str(self.brew("2.1.97"))
        self.assertEqual(binaries.claude_for("2.1.330", old, {"HOME": str(self.home), "PATH": "", "AGENTJARVIS_CLAUDE_BIN": old}), old)

    def test_the_version_comes_from_the_conversation_itself(self):
        class A:
            cfg = {"dir": str(self.home)}
        sid = "11111111-1111-4111-8111-111111111111"
        with patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.home / "cfg")}):
            p = shared.claude_transcript(A.cfg["dir"], sid)
            p.parent.mkdir(parents=True)
            p.write_text('{"type":"user","version":"2.1.296"}\n{"type":"assistant","version":"2.1.330"}\n{"type":"x"}\n')
            self.assertEqual(phone_restart.last_version(A, sid), "2.1.330")


if __name__ == "__main__":
    unittest.main()
