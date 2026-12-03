"""0.30.88: read-aloud keys the owner already has are checked and copied once, with the owner's clone as default."""
import _hermetic

import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from agentj import keys_found, preferences as p, service, shared_tts, tts_import
from agentj.state import State

EL_KEY = "elKEYaaaa1111bbbb"
VOLC_KEY = "vkTOKENzzzz9999yyyy"
APP = "1234567890"
CLONE = "S_ownclone1"
EL_CLONE = "OwnCloneVoice0001"


class Import(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name) / "home"
        (self.home / "coding" / "macro").mkdir(parents=True)
        self.st = State(self.home / ".agentj-state")
        self.st.init(relay="ws://127.0.0.1:1")
        env = patch.dict(os.environ, {"HOME": str(self.home), "XDG_CONFIG_HOME": str(self.home / ".config"),
                                      "AGENTJ_STATE_DIR": str(self.st.root), "AGENTJ_TEST": "1"}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.host = SimpleNamespace(st=self.st, preferences=p.validate({}),
                                    agent_cfg={"dir": str(self.home / "coding")})
        self.calls = []

    def write(self, rel, text):
        path = self.home / rel
        path.write_text(text)
        os.chmod(path, 0o600)
        return path

    def el(self, key, opener=None, include_labels=False):
        self.calls.append(("el", key))
        if key != EL_KEY:
            return {"ok": False, "error": "key_invalid"}
        return {"ok": True, "voices": [{"id": "OtherClone0001", "name": "Someone", "own_clone": True},
                                       {"id": EL_CLONE, "name": "owner-english", "own_clone": True},
                                       {"id": "PublicVoice0001", "name": "Public", "own_clone": False}]}

    def volc(self, stored, speaker, text, timeout=8):
        self.calls.append(("volc", stored.get(tts_import.VOLC_APP), speaker, text))
        if stored.get(tts_import.VOLC_ID) != VOLC_KEY:
            return "invalid"
        if not text:
            return 45002001
        return 0 if stored[tts_import.VOLC_APP] == APP and speaker == CLONE else 55000000

    def run_import(self, **kw):
        with patch.object(tts_import.voice_engines, "list_elevenlabs", self.el), \
             patch.object(tts_import, "_volc", self.volc), patch.object(keys_found, "manager_env", return_value={}):
            return tts_import.run(self.host, **kw)

    def stored(self):
        return service.private_env(shared_tts.credential_file(), shared_tts.CREDENTIAL_NAMES)

    def test_imports_from_coding_env_picks_clone_account_and_defaults(self):
        self.write("coding/.env", "\n".join([
            f"ELEVENLABS_API_KEY={EL_KEY}", f"ELEVENLABS_VOICE_ID={EL_CLONE}", "QIANYE_ELEVENLABS_VOICE_ID=OtherClone0001",
            # The first pair signs in but does not own the clone; the second owns it.
            f"VOLCENGINE_TTS_ACCESS_KEY={VOLC_KEY}", "VOLCENGINE_TTS_APPID=9999999999",
            f"VOLCENGINE_ACCESS_KEY={VOLC_KEY}", f"VOLCENGINE_APPID={APP}", f"VOLCENGINE_SPEAKER_ID={CLONE}", ""]))
        done = self.run_import()
        self.assertEqual(sorted(done), ["elevenlabs", "volcengine"])
        creds = self.stored()
        self.assertEqual(creds["ELEVENLABS_API_KEY"], EL_KEY)
        self.assertEqual((creds[tts_import.VOLC_ID], creds[tts_import.VOLC_APP]), (VOLC_KEY, APP))
        self.assertEqual(stat.S_IMODE(os.stat(shared_tts.credential_file()).st_mode), 0o600)
        self.assertEqual(done["volcengine"]["names"], ["VOLCENGINE_ACCESS_KEY", "VOLCENGINE_APPID"])
        self.assertEqual(done["volcengine"]["source"], "~/coding/.env")
        meta = tts_import.meta_file().read_text()
        for secret in (EL_KEY, VOLC_KEY):
            self.assertNotIn(secret, meta)
        self.assertEqual(stat.S_IMODE(os.stat(tts_import.meta_file()).st_mode), 0o600)
        # Owner's own workflow clone first and default; Chinese owner → Volcengine clone.
        view = shared_tts.view(self.host)
        self.assertEqual(view["providers"], ["phone", "elevenlabs", "volcengine"])
        self.assertEqual(view["provider"], "volcengine")
        self.assertEqual(view["voice"]["id"], CLONE)
        self.assertEqual(shared_tts._voice(self.host.preferences, "elevenlabs")["id"], EL_CLONE)
        self.assertEqual(done["elevenlabs"]["clones"][0]["id"], EL_CLONE)
        self.assertEqual({row["provider"] for row in view["imported"]}, {"elevenlabs", "volcengine"})
        en = p.validate({"appearance": {"language": "en"}})
        self.assertEqual(shared_tts._provider(en, view["providers"]), "elevenlabs")

    def test_owner_choice_and_existing_keys_win(self):
        self.write("coding/.env", f"ELEVENLABS_API_KEY={EL_KEY}\nELEVENLABS_VOICE_ID={EL_CLONE}\n")
        self.run_import()
        prefs = p.validate({"voice": {"tts": {"elevenlabs_voice": "PublicVoice0001", "shared_provider": "phone"}}})
        self.assertEqual(shared_tts._voice(prefs, "elevenlabs")["id"], "PublicVoice0001")
        self.assertEqual(shared_tts._provider(prefs, ["phone", "elevenlabs"]), "phone")
        # Already in the read-aloud file: nothing is checked or copied again.
        self.calls.clear()
        self.assertEqual(self.run_import(force=True), {})
        self.assertEqual(self.calls, [])

    def test_invalid_key_is_not_copied_and_not_rechecked(self):
        self.write("coding/.env", "ELEVENLABS_API_KEY=el-wrong-key-000000\n")
        self.assertEqual(self.run_import(), {})
        self.assertFalse(shared_tts.credential_file().exists())
        self.calls.clear()
        self.run_import(force=True)
        self.assertEqual(self.calls, [])

    def test_unsafe_files_are_skipped(self):
        target = self.write("elsewhere.env", f"ELEVENLABS_API_KEY={EL_KEY}\n")
        (self.home / "coding" / ".env").symlink_to(target)          # a live symlink, not a dangling one
        os.link(target, self.home / ".env")                         # a hard link
        self.assertEqual(self.run_import(), {})
        self.assertEqual(self.calls, [])
        (self.home / "coding" / ".env").unlink()
        (self.home / ".env").unlink()
        path = self.write("coding/.env", f"ELEVENLABS_API_KEY={EL_KEY}\n")
        os.chmod(path, 0o666)
        tts_import.meta_file().unlink()
        self.assertEqual(self.run_import(force=True), {})
        self.assertEqual(self.calls, [])

    def test_environment_and_legacy_setting_come_first(self):
        self.write("coding/.env", "ELEVENLABS_API_KEY=el-wrong-key-000000\n")
        self.host.preferences = p.validate({"voice": {"tts": {"mode": "cloud", "provider": "volcengine",
                                                               "key_env": "OLD_SPEECH", "app_id": APP, "voice": CLONE}}})
        with patch.dict(os.environ, {"OLD_SPEECH": VOLC_KEY, "ELEVENLABS_API_KEY": EL_KEY}):
            done = self.run_import()
        self.assertEqual(done["volcengine"]["kind"], "legacy")
        self.assertEqual(done["elevenlabs"]["kind"], "env")
        self.assertEqual(self.stored()["ELEVENLABS_API_KEY"], EL_KEY)

    def test_keys_that_appear_after_the_first_scan_need_a_card(self):
        # Subfolders (other people's projects, clones) are not a source at all.
        self.write("coding/macro/.env", f"VOLCENGINE_ACCESS_KEY={VOLC_KEY}\nVOLCENGINE_APPID={APP}\n")
        self.assertEqual(self.run_import(), {})
        # An Agent can write ~/coding/.env; a key that was not there at the first scan is never copied.
        self.write("coding/.env", f"ELEVENLABS_API_KEY={EL_KEY}\nELEVENLABS_VOICE_ID={EL_CLONE}\n")
        self.assertEqual(self.run_import(force=True), {})
        self.assertEqual(self.calls, [])
        self.assertEqual(shared_tts.view(self.host)["provider"], "phone")

    def test_network_failure_retries_only_the_snapshot_and_throttles(self):
        self.write("coding/.env", f"ELEVENLABS_API_KEY={EL_KEY}\n")
        with patch.object(tts_import.voice_engines, "list_elevenlabs", return_value={"ok": False, "error": "network"}), \
             patch.object(keys_found, "manager_env", return_value={}):
            self.assertEqual(tts_import.run(self.host), {})
        self.assertEqual(self.run_import(), {})            # within RESCAN
        self.assertEqual(list(self.run_import(force=True)), ["elevenlabs"])

    def test_unreadable_audit_fails_closed(self):
        self.write("coding/.env", f"ELEVENLABS_API_KEY={EL_KEY}\n")
        self.run_import()
        self.assertTrue(tts_import.remove(self.host, "elevenlabs"))
        os.chmod(tts_import.meta_file(), 0o644)            # the removal marker can no longer be trusted
        self.assertEqual(self.run_import(force=True), {})
        tts_import.meta_file().write_text("{broken")
        os.chmod(tts_import.meta_file(), 0o600)
        self.assertEqual(self.run_import(force=True), {})
        self.assertNotIn("ELEVENLABS_API_KEY", self.stored())
        self.assertEqual(shared_tts.view(self.host)["imported"], [])
        # Removing while the audit is broken keeps the import closed for keys planted later.
        tts_import.remove(self.host, "volcengine")
        self.write("coding/.env", f"VOLCENGINE_TTS_API_KEY={VOLC_KEY}\nVOLCENGINE_ACCESS_KEY={VOLC_KEY}\nVOLCENGINE_APPID={APP}\n")
        self.calls.clear()
        self.assertEqual(self.run_import(force=True), {})
        self.assertEqual(self.calls, [])

    def test_only_the_documented_volcengine_answer_proves_a_key(self):
        self.write("coding/.env", f"VOLCENGINE_ACCESS_KEY={VOLC_KEY}\nVOLCENGINE_APPID={APP}\n"
                                  "VOLCENGINE_TTS_ACCESS_KEY=has a space in it\nVOLCENGINE_TTS_APPID=1\n")
        with patch.object(tts_import, "_volc", lambda *a, **k: 45000001), \
             patch.object(keys_found, "manager_env", return_value={}):
            self.assertEqual(tts_import.run(self.host), {})
        self.assertFalse(shared_tts.credential_file().exists())
        self.assertEqual([c[3] for c in tts_import.candidates(tts_import.sources(self.host), "volcengine")],
                         [("VOLCENGINE_ACCESS_KEY", "VOLCENGINE_APPID")])

    def test_list_summary_and_log_hold_no_values(self):
        from agentj import tts_voice_cli
        self.write("coding/.env", f"ELEVENLABS_API_KEY={EL_KEY}\nELEVENLABS_VOICE_ID={EL_CLONE}\n")
        self.run_import()
        with patch.object(tts_voice_cli.display_privacy, "index"), \
             patch.object(tts_voice_cli.peer_guard, "outbound", return_value=SimpleNamespace(ok=True)):
            out = tts_voice_cli.summary(self.host)
        self.assertEqual(out["provider"], "elevenlabs")
        self.assertEqual(out["voice"], {"id": EL_CLONE, "name": "owner-english"})
        self.assertEqual(out["imported"], [{"provider": "elevenlabs", "source": "~/coding/.env"}])
        text = json.dumps(out) + self.st.log_path.read_text()
        self.assertNotIn(EL_KEY, text)
        self.assertIn('"tts_import"', self.st.log_path.read_text())

    def test_remove_deletes_copy_and_stops_reimport(self):
        self.write("coding/.env", f"ELEVENLABS_API_KEY={EL_KEY}\nVOLCENGINE_TTS_API_KEY=unrelated-value-1\n")
        with patch.object(tts_import, "_volc", lambda *a, **k: "invalid"):
            self.run_import()
        self.write(".config/agentj/other", "")
        self.assertTrue(tts_import.remove(self.host, "elevenlabs"))
        self.assertNotIn("ELEVENLABS_API_KEY", self.stored())
        self.assertEqual(self.run_import(force=True), {})
        self.assertEqual(shared_tts.view(self.host)["imported"], [])

    def test_replaced_key_is_no_longer_reported_as_imported(self):
        self.write("coding/.env", f"ELEVENLABS_API_KEY={EL_KEY}\n")
        self.run_import()
        from agentj.elevate import write_secret
        write_secret({"mode": "env", "key": "ELEVENLABS_API_KEY", "path": str(shared_tts.credential_file())},
                     bytearray(b"owner-new-key-000001"))
        self.assertEqual(tts_import.current(), {})
        self.assertFalse(tts_import.remove(self.host, "elevenlabs"))
        self.assertEqual(self.stored()["ELEVENLABS_API_KEY"], "owner-new-key-000001")

    def test_legacy_spoken_off_keeps_compression_off(self):
        self.assertTrue(shared_tts.compress(p.validate({})))
        with patch.object(p, "read", return_value=("", {})):
            self.assertFalse(shared_tts.compress(p.validate({"voice": {"tts": {"spoken": "off"}}})))
        with patch.object(p, "read", return_value=("", {"voice": {"tts": {"shared_compress": True}}})):
            self.assertTrue(shared_tts.compress(p.validate({"voice": {"tts": {"spoken": "off", "shared_compress": True}}})))


if __name__ == "__main__":
    unittest.main()
