"""Shared read-aloud voice selection and preview commands exercise the owner-facing entry points."""
import _hermetic
import argparse
import asyncio
import base64
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from agentj import preferences, provenance, tts_voice_cli as cli

SAMPLE = "Can you hear me clearly?"
VOICE = "voiceExampleAbc"
AUDIO = b"RIFF\x0c\x00\x00\x00WAVEfmt test"


class CLI(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out = Path(self.tmp.name) / "preview.wav"
        root = argparse.ArgumentParser(prog="agentj")
        cli.add_parser(root.add_subparsers(required=True))
        self.parser = root

    def preview(self, *extra):
        return self.parser.parse_args(["tts", "voice", "preview", "--provider", "elevenlabs",
                                       "--voice", VOICE, "--say", SAMPLE, "--out", str(self.out), *extra])

    def test_preview_requires_explicit_confirmation_before_host_call(self):
        with patch.object(cli.elevate, "client_request") as call:
            self.assertEqual(cli.execute(self.preview()), {"ok": False, "error": "confirm_required"})
        call.assert_not_called()

    def test_preview_writes_private_wav_and_never_prints_audio_or_text(self):
        reply = {"ok": True, "audio_b64": base64.b64encode(AUDIO).decode(), "cached": True}
        with patch.object(cli.elevate, "client_request", return_value=reply) as call:
            out = cli.execute(self.preview("--confirm"))
        self.assertEqual(out, {"ok": True, "audio": str(self.out), "cached": True})
        self.assertEqual(self.out.read_bytes(), AUDIO)
        self.assertEqual(self.out.stat().st_mode & 0o777, 0o600)
        self.assertEqual(call.call_args.args[1], {"t": "tts_voice", "action": "preview", "provider": "elevenlabs",
                                                  "voice": VOICE, "say": SAMPLE, "confirm": True})

    def test_existing_file_is_refused_before_provider_call(self):
        self.out.write_bytes(b"keep me")
        with patch.object(cli.elevate, "client_request") as call:
            self.assertEqual(cli.execute(self.preview("--confirm")), {"ok": False, "error": "new_wav_required"})
        call.assert_not_called()
        self.assertEqual(self.out.read_bytes(), b"keep me")


class Host(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.host = SimpleNamespace(st=object(), agent=object(), preferences=preferences.defaults(),
                                    agent_cfg={"dir": "/tmp"}, apply_preferences=AsyncMock())
        self.req = {"t": "tts_voice", "action": "preview", "provider": "elevenlabs",
                    "voice": VOICE, "say": SAMPLE, "confirm": True}
        self.enterContext(patch.object(cli.application_ingress, "actor", return_value="terminal"))
        self.enterContext(patch.object(cli.application_ingress, "run", self.run_effect))
        self.enterContext(patch.object(cli.shared_tts, "configured", return_value=["phone", "elevenlabs"]))
        self.enterContext(patch.object(cli.shared_tts, "guard_text", return_value=VOICE))
        self.enterContext(patch.object(cli.shared_tts, "provider_key", return_value="synthetic-service-value"))

    async def run_effect(self, _host, fn, *args, **kwargs):
        return await asyncio.to_thread(fn, *args, **kwargs)

    async def test_missing_or_external_origin_cannot_spend_or_change_voice(self):
        for actor in (None, "native", "task_local"):
            with self.subTest(actor=actor), patch.object(cli.application_ingress, "actor", return_value=actor), \
                 patch.object(cli.provenance, "turn_source", return_value=provenance.telegram_group(1, 2, "proxy", 3)), \
                 patch.object(cli.shared_tts, "render") as render:
                result = await cli.handle(self.host, self.req)
                self.assertEqual(result, {"ok": False, "error": "owner_required"})
                render.assert_not_called()
        self.host.apply_preferences.assert_not_awaited()

    async def test_preview_preserves_active_selection_and_calls_shared_engine(self):
        with patch.object(cli.shared_tts, "render", return_value=(AUDIO, True)) as render:
            result = await cli.handle(self.host, self.req)
        self.assertEqual(result, {"ok": True, "audio_b64": base64.b64encode(AUDIO).decode(), "cached": True})
        render.assert_called_once_with(self.host.st, SAMPLE, self.host.preferences, source=self.host.agent_cfg,
                                       provider="elevenlabs", voice_id=VOICE)
        self.host.apply_preferences.assert_not_awaited()

    async def test_preview_bounds_and_provider_choice_are_checked_host_side(self):
        with patch.object(cli.shared_tts, "render") as render:
            for change, error in [({"say": "x" * 121}, "invalid_preview_text"),
                                  ({"confirm": False}, "confirm_required"),
                                  ({"provider": "volcengine"}, "provider_not_configured")]:
                result = await cli.handle(self.host, self.req | change)
                self.assertEqual(result, {"ok": False, "error": error})
        render.assert_not_called()

    async def test_voice_list_uses_public_metadata_and_discards_secret_fragments(self):
        sample = "vendor-private-value"
        owner_voice = {"id": VOICE, "name": "Avery", "own_clone": True,
                       "labels": {"gender": "female", "description": sample}, "body": sample}
        data = {"ok": True, "voices": [owner_voice, {"id": "exampleAbcd", "name": sample}]}
        with patch.object(cli.voice_engines, "list_elevenlabs", return_value=data), \
             patch.object(cli.display_privacy, "index") as load, \
             patch.object(cli.peer_guard, "outbound", side_effect=lambda value, _: SimpleNamespace(ok=value != sample)):
            load.return_value = MagicMock()
            result = await cli.handle(self.host, {"t": "tts_voice", "action": "list", "provider": "elevenlabs"})
        self.assertEqual(result, {"ok": True, "provider": "elevenlabs",
                                  "voices": [{"id": VOICE, "name": "Avery", "own_clone": True, "gender": "female"}]})

    def test_elevenlabs_adapter_drops_its_own_credential_from_legacy_metadata(self):
        key = "example-private-value"
        rows = {"voices": [{"voice_id": key, "name": "Voice"},
                           {"voice_id": VOICE, "name": key, "category": "cloned"}]}
        opener = MagicMock()
        opener.open.return_value.__enter__.return_value.read.return_value = json.dumps(rows).encode()
        result = cli.voice_engines.list_elevenlabs(key, opener=opener)
        self.assertEqual([row["id"] for row in result["voices"]], [VOICE])
        self.assertNotIn(key, json.dumps(result))

    def test_elevenlabs_catalog_defaults_to_fixed_endpoint_without_redirects(self):
        with patch("urllib.request.build_opener") as opener:
            response = opener.return_value.open.return_value.__enter__.return_value
            response.read.return_value = b'{"voices":[]}'
            result = cli.voice_engines.list_elevenlabs("synthetic")
            handler = opener.call_args.args[0]
            request = opener.return_value.open.call_args.args[0]
        self.assertTrue(result["ok"])
        self.assertIsNone(handler().redirect_request(None, None, 307, "", {}, "https://elsewhere.invalid/"))
        self.assertEqual(request.full_url, "https://api.elevenlabs.io/v2/voices?page_size=100&include_total_count=false")

    async def test_pasted_service_key_is_rejected_without_returning_it(self):
        request = {"t": "tts_voice", "action": "set", "provider": "elevenlabs", "voice": VOICE, "name": "test"}
        with patch.object(cli.shared_tts, "guard_text", side_effect=cli.voice.SpeechError("unsafe_text")):
            result = await cli.handle(self.host, request)
        self.assertEqual(result, {"ok": False, "error": "unsafe_text"})
        self.host.apply_preferences.assert_not_awaited()

    async def test_set_lands_only_the_selected_provider_name_and_id(self):
        async def apply(*, build):
            raw = await build()
            self.assertIsInstance(raw, str)
            self.host.preferences = preferences.validate(preferences.parse(raw))
            return {"ok": True, "applied": True}

        self.host.apply_preferences.side_effect = apply
        request = {"t": "tts_voice", "action": "set", "provider": "elevenlabs", "voice": VOICE, "name": "My voice"}
        result = await cli.handle(self.host, request)
        self.assertEqual(result, {"ok": True, "provider": "elevenlabs", "voice": {"id": VOICE, "name": "My voice"}})
        self.assertEqual(preferences.get(self.host.preferences, "voice.tts.shared_provider"), "elevenlabs")
        self.assertEqual(preferences.get(self.host.preferences, "voice.tts.elevenlabs_voice"), VOICE)
        self.assertEqual(preferences.get(self.host.preferences, "voice.tts.elevenlabs_voice_name"), "My voice")
        self.assertEqual(preferences.get(self.host.preferences, "voice.tts.mode"), "phone")
