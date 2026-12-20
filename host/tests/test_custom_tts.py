"""No external services or owner state. Exercise the CLI and the paired host wire."""
import _hermetic

import base64
import contextlib
import http.server
import io
import json
import os
import secrets
import sys
import threading
import unittest
from unittest.mock import Mock, patch

import test_card_tts
from test_p208_voice import wav_bytes
from agentj import preferences as p, serve, service, shared_tts


class CustomSpeech(unittest.IsolatedAsyncioTestCase):
    synth = test_card_tts.CardSpeech.synth

    async def asyncSetUp(self):
        await test_card_tts.CardSpeech.asyncSetUp(self)
        self.host.st.log = Mock()
        requests = self.requests = []
        self.value = os.environ["MY_TTS_KEY"] = secrets.token_hex(18)
        self.wav = audio = wav_bytes()

        class Stub(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                requests.append((self.command, self.path, dict(self.headers), json.loads(body)))
                auth = self.headers.get("Authorization", "").removeprefix("Bearer ").encode()
                data = {"/json": json.dumps({"data": {"audio": base64.b64encode(audio).decode()}}).encode(),
                        "/error": auth, "/reflect": audio + auth, "/broken": b"not audio"}.get(self.path, audio)
                self.send_response({"/redirect": 307, "/error": 503}.get(self.path, 200))
                self.send_header("Location", "/raw")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_PUT = do_POST

        server = self.enterContext(http.server.HTTPServer(("127.0.0.1", 0), Stub))
        worker = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(server.shutdown)
        self.url = f"http://127.0.0.1:{server.server_port}"
        self.route = dict(type="http", url=self.url + "/raw",
                          headers={"Authorization": dict(key_env="MY_TTS_KEY", prefix="Bearer ")})
        self.configure()

    def configure(self, **patches):
        self.host.preferences = p.validate({"voice": {"tts": {"custom": {**self.route, **patches}}}})

    async def test_reply_and_cards_only_send_key_in_header(self):
        self.configure(voice="default", cards={"reply": {"voice": "narrator"},
                       "english": dict(type="http", url=self.url + "/json", method="PUT",
                                       body={"input": ["{text}"], "meta": "{kind}/{trigger}/{voice}"},
                                       audio_field="data.audio")})
        self.assertEqual(service.referenced_key_env(p.get(self.host.preferences, "voice.tts.custom")), {"MY_TTS_KEY"})
        self.assertTrue(shared_tts.view(self.host)["command"])
        self.assertNotIn("voice.tts.custom", serve.PREF_SET_KEYS)
        self.host.host_info = Mock(return_value={})
        self.host.preferences["voice"]["tts"].update(phone_voice=self.value, voice=self.value)
        view = json.dumps(self.host.preferences_msg())
        for private in (self.url, "MY_TTS_KEY", self.value, "narrator"):
            self.assertNotIn(private, view)
        passage = '明月 "hello"\n{voice}'
        for kind, trigger, source in [("reply", "auto", {"id": 1}), ("poem", "manual", {"text": passage}),
                                       ("english", "manual", {"text": passage})]:
            response = await self.synth(kind, trigger, **source)
            self.assertTrue(response["ok"], response)
            chunk = self.host.send_app.call_args_list[0].args[1]
            self.assertEqual(base64.b64decode(chunk["data"]), self.wav)
            self.assertNotIn(self.value, str(self.host.send_app.call_args_list))
        self.assertEqual(len(self.requests), 3)
        for row, kind, text, hint, trigger in [(self.requests[0], "reply", "A reply", "narrator", "auto"),
                                              (self.requests[1], "poem", passage, "default", "manual")]:
            method, path, headers, body = row
            self.assertTrue(headers.pop("Authorization") == "Bearer " + self.value)
            self.assertNotIn(self.value, str(row))
            self.assertEqual((method, path, body), ("POST", "/raw", dict(text=text, kind=kind, voice=hint, trigger=trigger)))
        method, path, headers, body = self.requests[2]
        self.assertNotIn("Authorization", headers)
        self.assertEqual((method, path, body), ("PUT", "/json", dict(input=[passage], meta="english/manual/bright")))
        self.assertNotIn(self.value, str(self.host.st.log.call_args_list))

    async def test_command_override_excludes_http_key_and_preserves_context(self):
        args = self.cfg["command"]
        from pathlib import Path
        stub = Path(args[1])
        stub.write_text("import os\nassert 'MY_TTS_KEY' not in os.environ\n" + stub.read_text())
        command = dict(type="command", command=args, voice="leo-voice")
        self.configure(cards={"poem": command})
        self.assertTrue((await self.synth("poem", text="verse"))["ok"])
        del os.environ["MY_TTS_KEY"]
        self.host.preferences = p.validate({"voice": {"tts": {"custom": command}}})
        self.assertTrue((await self.synth("reply", "auto", id=1))["ok"])
        self.assertEqual([json.loads(line) for line in self.events.read_text().splitlines()], [
            [text, {"AGENTJ_TTS_CARD_KIND": kind, "AGENTJ_TTS_TRIGGER": trigger, "AGENTJ_TTS_VOICE_HINT": "leo-voice"}]
            for text, kind, trigger in [("verse", "poem", "manual"), ("A reply", "reply", "auto")]])
        self.assertFalse(self.requests)

    async def test_failures_do_not_log_redirect_or_fall_back(self):
        for endpoint in ("/error", "/redirect", "/broken", "/reflect"):
            self.configure(url=self.url + endpoint)
            result = await self.synth("english", text="example")
            self.assertEqual(result["why"], "custom_tts")
            self.assertNotIn(self.value, str(self.host.send_app.call_args_list))
        self.assertEqual((await self.synth("poem", text=self.value))["why"], "unsafe_text")
        del os.environ["MY_TTS_KEY"]
        self.assertEqual((await self.synth("poem", text="example"))["why"], "custom_tts")
        self.assertEqual(len(self.requests), 4)
        self.assertNotIn(self.value, str(self.host.st.log.call_args_list))

    async def test_timeout_and_disabled_configuration(self):
        self.configure(timeout=7)
        with patch("agentj.tts_http._post", side_effect=TimeoutError) as post:
            self.assertEqual((await self.synth("poem", text="verse"))["why"], "custom_tts")
            self.assertEqual(post.call_args.args[3], 7)
            post.assert_called_once()
        self.host.preferences = p.validate({"voice": {"tts": {"custom": {}}}})
        self.assertNotIn("command", shared_tts.view(self.host))
        self.assertEqual((await self.synth("reply", id=1))["why"], "custom_tts")

    async def test_config_cli_rejects_bad_settings_without_echo(self):
        marker = "should-never-appear"
        for wrong in [None, [], dict(type="command", command=["stub", "--token", marker, "{output}"]),
                      dict(type="command", command=["stub", "--api-key=" + marker, "{output}"]),
                      dict(type="command", command=["stub", "-H", "Authorization: " + marker, "{output}"]), {"type": "other"}, dict(type="command", command=[sys.executable]),
                      *({**self.route, **fields} for fields in [
                          dict(url="http://speech.example.com"), dict(url=self.url + "?key=" + marker),
                          dict(method="GET"), dict(timeout=True), dict(timeout=121), dict(voice=[]),
                          dict(headers={"Authorization": marker}), dict(headers={"Host": {"key_env": "NAME"}}),
                          dict(headers={"X-Key": {"key_env": marker}}), dict(body={"text": "{typo}"}),
                          dict(body={"nested": [{"key_env": "OTHER_NAME"}], "text": "{text}"}),
                          dict(body={"token": marker, "text": "{text}"}), dict(audio_field="data..audio"),
                          dict(cards={"reply": {"url": self.url}}), dict(cards={"other": {"voice": "test"}})])]:
            with self.subTest(case=type(wrong).__name__), contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertNotEqual(p.command(["set", "voice.tts.custom", json.dumps(wrong), "--dry-run"]), 0)
                result = json.loads(out.getvalue())
                self.assertEqual(result["key"], "voice.tts.custom")
                self.assertRegex(result["error"], "[a-z]")
                self.assertRegex(result["error"], "[一-龥]")
                self.assertNotIn(marker, out.getvalue())
        self.assertFalse(self.requests)
