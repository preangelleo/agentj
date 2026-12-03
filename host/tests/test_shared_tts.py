"""Shared speech admission, provider selection, model selection, cache and wire."""
import _hermetic

import asyncio
import base64
import io
import json
import os
import tempfile
import wave
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from agentj import elevate, fence, keys, keys_found, media, preferences as p, serve, service, uv_list, voice
from agentj.state import State
from test_p208_voice import wav_bytes
from test_p352_keys import Base as KeyPageFixture

from agentj import shared_tts


class SharedTTS(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.st = State(Path(temp.name) / "state")
        self.st.init(relay="ws://127.0.0.1:1")
        env = patch.dict(os.environ, {"HOME": temp.name, "XDG_CONFIG_HOME": str(self.st.root / "config"),
                                      "AGENTJ_STATE_DIR": str(self.st.root), "AGENTJ_TEST": "1"}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        creds = patch.object(shared_tts, "_credentials", lambda: {
            name: os.environ[name] for name in shared_tts.CREDENTIAL_NAMES if name in os.environ
        })
        creds.start()
        self.addCleanup(creds.stop)

    def test_scoped_key_store_is_in_native_credential_read_inventory(self):
        path = str(shared_tts.credential_file())
        self.assertIn(path, uv_list.credential_paths())
        self.assertTrue(media._denied(Path(path).parts))
        self.assertTrue(uv_list.credential_reads("Read", {"file_path": path}))
        self.assertTrue(uv_list.credential_reads("Bash", {"command": "cat " + path}))
        self.assertFalse(uv_list.credential_reads("Read", {"file_path": path + ".notes"}))

    def test_scoped_key_file_is_not_a_general_discovery_source(self):
        with patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.st.root.parent / "prefs")}):
            protected = shared_tts.credential_file()
            ordinary = protected.parent / "application-keys"
            prefs = {"api_keys": {"extra_env_files": [str(protected), str(ordinary)]}}
            host = SimpleNamespace(st=self.st, preferences=prefs)
            with patch.object(keys_found, "read_file", return_value="EXAMPLE_KEY=synthetic"), \
                 patch.object(keys_found, "manager_env", return_value={}):
                rows = keys_found.sources(host, str(protected.parent / "service-keys"))
        self.assertEqual([row.get("path") for row in rows], [str(ordinary)])

    def test_full_preferences_frame_redacts_credential_metadata_and_keeps_safe_ids(self):
        prefs = p.validate({})
        canary = "synthetic-private-canary"
        p.put(prefs, "voice.tts.phone_voice", canary)
        p.put(prefs, "voice.tts.spoken_model", "model-" + canary[4:14])
        p.put(prefs, "voice.tts.voice", "PublicVoiceId")
        host = SimpleNamespace(preferences=prefs, st=self.st, config_problem=None, host_info=lambda s: {})
        with patch.dict(os.environ, {"ELEVENLABS_API_KEY": canary}), patch("agentj.wake.keyword", return_value=""):
            value = serve.Host.preferences_msg(host)["value"]
        self.assertNotIn(canary, json.dumps(value))
        self.assertNotIn(canary[4:14], json.dumps(value))
        self.assertEqual(value["voice"]["tts"]["voice"], "PublicVoiceId")

    def test_default_includes_only_configured_providers(self):
        prefs = p.validate({})
        host = SimpleNamespace(preferences=prefs)
        self.assertEqual(shared_tts.view(host)["provider"], "phone")
        self.assertTrue(shared_tts.view(host)["compress"])
        with patch.dict(os.environ, {"ELEVENLABS_API_KEY": "fixture", "VOLCENGINE_TTS_ACCESS_KEY": "fixture"}):
            view = shared_tts.view(host)
            self.assertEqual(view["providers"], ["phone", "elevenlabs"])
            self.assertEqual(view["provider"], "elevenlabs")
            self.assertNotIn("fixture", json.dumps(view))
            p.put(prefs, "voice.tts.shared_provider", "phone")
            self.assertEqual(shared_tts.view(host)["provider"], "phone")
            with patch.dict(os.environ, {"VOLCENGINE_TTS_APP_ID": "fixture-app"}):
                self.assertEqual(shared_tts.view(host)["providers"], ["phone", "elevenlabs", "volcengine"])

    def test_same_text_and_voice_are_generated_once_and_rechecked_on_replay(self):
        audio = wav_bytes()
        prefs = p.validate({})
        with patch.dict(os.environ, {"ELEVENLABS_API_KEY": "fixture"}), \
             patch.object(voice, "synthesize", return_value=audio) as synth, \
             patch.object(voice, "_outbound_speech") as check:
            with ThreadPoolExecutor(2) as pool:
                complete = list(pool.map(lambda _: shared_tts.render(self.st, "**Literal phrase**", prefs), range(2)))
            self.assertCountEqual(complete, [(audio, False), (audio, True)])
            self.assertEqual(synth.call_count, 1)
            self.assertEqual(synth.call_args.args[0], "**Literal phrase**")
            self.assertEqual(check.call_count, 2)
            files = list((self.st.root / "voice" / "audio").glob("*.wav"))
            self.assertEqual(len(files), 1)
            self.assertEqual(files[0].stat().st_mode & 0o777, 0o600)
            shared_tts.clear(self.st)
            self.assertEqual(list((self.st.root / "voice" / "audio").glob("*.wav")), [])
            self.assertEqual(shared_tts.render(self.st, "**Literal phrase**", prefs), (audio, False))
            self.assertEqual(synth.call_count, 2)
            check.side_effect = voice.SpeechError("unsafe_text")
            with self.assertRaises(voice.SpeechError):
                shared_tts.render(self.st, "**Literal phrase**", prefs)
            self.assertEqual(synth.call_count, 2)

    def test_cache_separates_voice_provider_and_model(self):
        prefs = p.validate({})
        with patch.dict(os.environ, {"ELEVENLABS_API_KEY": "fixture", "VOLCENGINE_TTS_ACCESS_KEY": "test",
                                    "VOLCENGINE_TTS_APP_ID": "app-id"}), \
             patch.object(voice, "synthesize", return_value=wav_bytes()) as synth, \
             patch.object(voice, "_outbound_speech"):
            self.assertFalse(shared_tts.render(self.st, "Read once.", prefs, provider="elevenlabs")[1])
            self.assertFalse(shared_tts.render(self.st, "Read once.", prefs, provider="elevenlabs",
                                               voice_id="FixtureVoice12")[1])
            self.assertFalse(shared_tts.render(self.st, "Read once.", prefs, provider="volcengine",
                                               voice_id="S_clone")[1])
            tts = synth.call_args.args[1]["voice"]["tts"]
            resource = voice.volc_resource({"voice": {"tts": tts}})
            family, version = resource.rsplit("-", 1)
            self.assertEqual(family, "seed-icl")
            self.assertEqual(version, tts["model"].rsplit("-", 1)[1])
            legacy = p.validate({"voice": {"tts": {"mode": "cloud", "provider": "elevenlabs", "voice": "FixtureVoice12",
                                                   "model": "eleven_multilingual_v2"}}})
            self.assertFalse(shared_tts.render(self.st, "Read once.", legacy)[1])
            self.assertEqual(synth.call_count, 4)

    def test_provider_contracts_return_pcm_wav_using_only_host_credentials(self):
        prefs = p.validate({"voice": {"tts": {"text_prefix": {"elevenlabs": "Old prefix "}}}})
        with patch.dict(os.environ, {"ELEVENLABS_API_KEY": "fixture-eleven-value"}), \
             patch.object(voice, "_request", return_value=b"\x01\x00" * 800) as request, \
             patch.object(voice, "_outbound_speech", side_effect=lambda text, _: text):
            audio, cached = shared_tts.render(self.st, "Sample.", prefs)
        self.assertFalse(cached)
        self.assertTrue(audio.startswith(b"RIFF"))
        url, key, body = request.call_args.args[:3]
        self.assertTrue(url.startswith(voice.TTS_ELEVEN_URL))
        self.assertEqual(key, "fixture-eleven-value")
        self.assertEqual(json.loads(body)["text"], "Sample.")
        self.assertEqual(request.call_args.kwargs["auth_header"], "xi-api-key")
        pcm = base64.b64encode(b"\x01\x00" * 800).decode()
        response = (json.dumps({"code": 0, "data": pcm}) + '{"code":20000000}').encode()
        opener = Mock()
        opener.open.return_value = io.BytesIO(response)
        with patch.dict(os.environ, {"VOLCENGINE_TTS_API_KEY": "fixture-volc-value",
                                     "VOLCENGINE_TTS_ACCESS_KEY": "fixture-old-value",
                                     "VOLCENGINE_TTS_APP_ID": "fixture-app"}), \
             patch.object(voice.urllib.request, "build_opener", return_value=opener), \
             patch.object(voice, "_outbound_speech", side_effect=lambda text, _: text):
            audio, cached = shared_tts.render(self.st, "朗读测试。", prefs, voice_id="S_fixture_clone")
        self.assertFalse(cached)
        self.assertTrue(audio.startswith(b"RIFF"))
        req = opener.open.call_args.args[0]
        self.assertEqual(req.full_url, voice.TTS_VOLC_URL)
        self.assertEqual(req.get_header("X-api-key"), "fixture-volc-value")
        self.assertIsNone(req.get_header("X-api-access-key"))
        self.assertIsNone(req.get_header("X-api-app-key"))
        family, version = req.get_header("X-api-resource-id").rsplit("-", 1)
        self.assertEqual((family, version), ("seed-icl", "2.0"))
        self.assertEqual(json.loads(req.data)["req_params"]["model"], "seed-tts-2.0-standard")

    def test_dedicated_keys_never_enter_model_environment_and_removal_takes_effect(self):
        host = SimpleNamespace(preferences=p.validate({}))
        key_file = shared_tts.credential_file()
        key_file.parent.mkdir(parents=True)
        self.assertIn(str(key_file.parent.resolve()), fence.protected_paths(self.st))
        service_file = self.st.root / "fixture-service"
        service_file.write_text("VOLCENGINE_TTS_API_KEY=generic-fixture-key\n")
        service_file.chmod(0o600)
        with patch.dict(os.environ, {"AGENTJ_SERVICE_ENV_FILE": str(service_file)}), \
             patch.object(shared_tts, "_credentials", lambda: service.private_env(key_file, shared_tts.CREDENTIAL_NAMES)):
            self.assertEqual(shared_tts.view(host)["provider"], "phone")
            key_file.write_text("VOLCENGINE_TTS_API_KEY=fixture-key-for-speech-only\n")
            key_file.chmod(0o600)
            service.load_launch_binary_env()
            service.reload_service_env(host.preferences)
            self.assertNotIn("VOLCENGINE_TTS_API_KEY", os.environ)
            self.assertEqual(shared_tts.view(host)["provider"], "volcengine")
            self.assertNotIn("fixture-key", json.dumps(shared_tts.view(host)))
            with self.assertRaises(voice.SpeechError):
                shared_tts.guard_text("Fragment: for-speech", host.preferences, None)
            key_file.write_text("")
            self.assertEqual(shared_tts.view(host)["provider"], "phone")

    def test_upgrade_preserves_explicit_legacy_reply_until_shared_adoption(self):
        host = SimpleNamespace(preferences=p.validate({"voice": {"tts": {"mode": "host"}}}))
        with patch("agentj.preferences.read", return_value=("", {"voice": {"tts": {"mode": "host"}}})):
            self.assertTrue(shared_tts.view(host)["legacy_reply"])
            with patch.dict(os.environ, {"ELEVENLABS_API_KEY": "fixture-dedicated"}):
                self.assertNotIn("legacy_reply", shared_tts.view(host))
        with patch("agentj.preferences.read", return_value=("", {"voice": {"tts": {"mode": "host",
                                                                               "shared_compress": True}}})):
            self.assertNotIn("legacy_reply", shared_tts.view(host))

    def test_full_text_chunks_are_combined_and_cached(self):
        prefs = p.validate({})
        long_text = "A line of text read without rewriting. " * 120
        with patch.dict(os.environ, {"ELEVENLABS_API_KEY": "fixture"}), \
             patch.object(voice, "synthesize", return_value=wav_bytes(100)) as synth, \
             patch.object(voice, "_outbound_speech"):
            audio, cached = shared_tts.render(self.st, long_text, prefs)
            self.assertFalse(cached)
            self.assertEqual(synth.call_count, 2)
            self.assertEqual("".join(call.args[0] for call in synth.call_args_list), long_text)
            with wave.open(io.BytesIO(audio), "rb") as recorded:
                self.assertEqual(recorded.getnframes(), 200)
            self.assertEqual(shared_tts.render(self.st, long_text, prefs), (audio, True))
            self.assertEqual(synth.call_count, 2)

    def test_only_live_bound_low_cost_models_are_options(self):
        prefs = p.validate({})
        agent = SimpleNamespace(kind="codex", models_cache=[
            {"id": "gpt-pro", "name": "Pro"},
            {"id": "gpt-test-mini", "name": "Mini", "efforts": ["low", "medium"]},
            {"id": "gpt-disabled-mini", "name": "Unavailable", "disabled": True},
        ])
        host = SimpleNamespace(preferences=prefs, agent=agent)
        self.assertEqual(shared_tts.view(host)["models"], [{"id": "codex:gpt-test-mini", "name": "Mini"}])
        p.put(prefs, "voice.tts.shared_model", "codex:gpt-test-mini")
        agent.models_cache = []
        self.assertEqual(shared_tts.view(host)["models"], [])
        self.assertTrue(shared_tts.view(host)["model_unavailable"])
        self.assertIsNone(shared_tts.selected_route(host))
        agent.kind = "opencode"
        agent.models_cache = [{"id": "unconnected/doubao-lite", "name": "Unconnected"}]
        agent.usable_models = [{"id": "ark/doubao-lite", "name": "豆包 Lite"}]
        self.assertEqual(shared_tts.view(host)["models"], [{"id": "opencode:ark/doubao-lite", "name": "豆包 Lite"}])

    def test_reply_only_rewrite_switch_and_cached_script(self):
        prefs = p.validate({})
        route = {"kind": "claude", "model": "haiku", "effort": "low"}
        result = {"text": "Short reply.", "tools": [], "i": 10, "o": 5}
        with patch("agentj.spoken._run_harness", return_value=result) as run, patch.object(voice, "_outbound_speech"):
            p.put(prefs, "voice.tts.shared_compress", False)
            self.assertEqual(shared_tts.reply_script(self.st, "**Full reply.**", prefs, route)["text"], "Full reply.")
            run.assert_not_called()
            p.put(prefs, "voice.tts.shared_compress", True)
            self.assertEqual(shared_tts.reply_script(self.st, "**Full reply.**", prefs, route)["text"], "Short reply.")
            self.assertTrue(shared_tts.reply_script(self.st, "**Full reply.**", prefs, route)["cached"])
            self.assertEqual(run.call_count, 1)
            shared_tts.clear(self.st)
            self.assertFalse(shared_tts.reply_script(self.st, "**Full reply.**", prefs, route)["cached"])
            self.assertEqual(run.call_count, 2)


class ReadAloudKeyCard(KeyPageFixture):
    def test_real_signed_uv_saves_scoped_key_without_generic_disclosure(self):
        from _p541_device import Phone, _owner_host
        from test_f17 import answer, enroll
        from test_l1 import _ready

        sent = []
        host = _owner_host(self.st, sent)
        phone = enroll(self.st, Phone(self.st))
        session = _ready(host, phone, cid=9)
        session.p33 = True
        name = "VOLCENGINE_TTS_API_KEY"
        value = "test-canary-read-aloud-do-not-project"

        async def run():
            await host._app(session, {"t": "keys_set", "r": "one", "scope": "tts", "name": name})
            for _ in range(200):
                cards = [row for _, row in sent if row.get("t") == "elev"]
                if cards:
                    break
                await asyncio.sleep(0.01)
            self.assertTrue(cards, "missing paired secret card")
            shown = cards[0]
            self.assertTrue(shown["passkey_required"])
            self.assertEqual(shown["key_scope"], "tts")
            self.assertTrue(shown["envelope"]["source"]["verified"])
            future = host.elevate.cards[shown["id"]]["fut"]
            await host._app(session, answer(phone, shown, True, value))
            result = await asyncio.wait_for(future, 5)
            self.assertEqual(result["result"], "saved")
            await host._app(session, {"t": "keys_get", "r": "two"})
            self.assertNotIn(value, json.dumps(sent))
            self.assertNotIn(value[-4:], json.dumps([row for _, row in sent if row.get("t") == "keys"]))

        asyncio.run(run())
        self.assertEqual(service.private_env(shared_tts.credential_file(), {name}), {name: value})
        self.assertNotIn(value, self.envf.read_text())
        self.assertNotIn(value, self.audit_text())

    def test_paired_read_aloud_card_is_fixed_private_and_replaces(self):
        cards = []
        names = ("VOLCENGINE_TTS_API_KEY", "ANTHROPIC_API_KEY")

        async def request(card, gone=None, on_card=None):
            self.assertEqual(card["only"], self.s.device)
            self.assertEqual(card["settings_origin"], "keys")
            self.assertFalse(card["button_only"])
            self.assertEqual(card["key_scope"], "tts")
            self.assertEqual(Path(card["dest_spec"]["path"]), shared_tts.credential_file())
            cards.append(card)
            sealed = dict(card, id="a" * 32, fails=0)
            self.host.elevate._arm(sealed)
            if on_card:
                await on_card(sealed)
            elevate.write_secret(card["dest_spec"], bytearray(f"fixture-{len(cards)}", "ascii"))
            return {"result": "saved"}

        self.host.elevate.request = request

        async def submit():
            for index in range(2):
                await self.host._app(self.s, {"t": "keys_set", "r": f"ok{index}", "scope": "tts", "name": names[0],
                                              "dest": str(self.envf)})
                for _ in range(100):
                    if not self.host._keys_cards:
                        break
                    await asyncio.sleep(0.01)
            await self.host._app(self.s, {"t": "keys_set", "r": "invalid1", "scope": "tts", "name": names[1]})
            await self.host._app(self.s, {"t": "keys_set", "r": "invalid2", "scope": "elsewhere", "name": names[0]})

        asyncio.run(submit())
        results = {row["r"]: row for row in self.of("keys_res")}
        self.assertTrue(results["ok0"]["ok"])
        self.assertEqual(results["ok1"]["card"]["key_scope"], "tts")
        self.assertTrue(results["ok1"]["card"]["passkey_required"])
        self.assertFalse(results["invalid1"]["ok"])
        self.assertFalse(results["invalid2"]["ok"])
        self.assertEqual(len(cards), 2)
        self.assertEqual(service.private_env(shared_tts.credential_file(), {names[0]}), {names[0]: "fixture-2"})
        self.assertNotIn("fixture-", self.envf.read_text())
        self.assertNotIn("fixture-", json.dumps(results))


class SharedTTSWire(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        host = self.host = serve.Host.__new__(serve.Host)
        host.st = State(Path(temp.name) / "state")
        host.st.init(relay="ws://127.0.0.1:1")
        host.st.is_allowed = lambda pub: True
        self.session = SimpleNamespace(cid="ready", state="ready", pub=b"peer")
        host.sessions = {self.session.cid: self.session}
        host.preferences = p.validate({})
        host.agent_cfg = {}
        host.estop = {"on": False}
        host.hist = SimpleNamespace(get=lambda turn_id: {"end": "done", "reply": {"text": "**A reply**"}})
        host.send_app = AsyncMock(return_value=True)

    async def test_shared_card_reads_original_without_compression(self):
        with patch("agentj.shared_tts.reply_script") as rewrite, \
             patch("agentj.shared_tts.render", return_value=(wav_bytes(), False)) as render:
            await self.host.on_tts(self.session, {"r": "A" * 22, "shared": True, "text": "**Read literally.**"})
        rewrite.assert_not_called()
        self.assertEqual(render.call_args.args[1], "**Read literally.**")
        messages = [call.args[1] for call in self.host.send_app.call_args_list]
        self.assertEqual([message["t"] for message in messages], ["tts_chunk", "tts_end"])
        self.assertTrue(messages[-1]["ok"])

    async def test_shared_reply_compresses_only_from_completed_history(self):
        route = {"kind": "claude", "model": "haiku", "effort": "low"}
        with patch("agentj.shared_tts.selected_route", return_value=route), \
             patch("agentj.shared_tts.reply_script", return_value={"text": "Short."}) as rewrite, \
             patch("agentj.shared_tts.render", return_value=(wav_bytes(), False)) as render:
            await self.host.on_tts(self.session, {"r": "A" * 22, "shared": True, "id": 1})
        self.assertEqual(rewrite.call_args.args[1], "**A reply**")
        self.assertEqual(rewrite.call_args.args[3], route)
        self.assertEqual(render.call_args.args[1], "Short.")

    async def test_unpaired_remote_never_synthesizes(self):
        self.host.st.is_allowed = lambda pub: False
        with patch("agentj.shared_tts.render") as render:
            await self.host.on_tts(self.session, {"r": "A" * 22, "shared": True, "text": "Unauthorised"})
        render.assert_not_called()
        self.host.send_app.assert_not_awaited()

    async def test_mixed_payload_is_refused(self):
        with patch("agentj.shared_tts.render") as render:
            await self.host.on_tts(self.session, {"r": "A" * 22, "shared": True, "id": 1, "text": "wrong"})
        render.assert_not_called()
        self.assertEqual(self.host.send_app.call_args.args[1]["why"], "not_ready")
