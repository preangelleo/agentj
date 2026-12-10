"""R-0074: local HTTP fixture, persistent sampling, and safe user-visible notices."""
import argparse
import asyncio
import contextlib
import http.client
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agentj import heartbeat, history, state


class WatchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from agentj import web_watch
        self.mod = web_watch
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.host = self.make_host()
        self.body = b"<p>Out of stock</p><script>dynamic one</script>"
        self.redirect = None
        self.status = 200
        self.wait_response = None
        self.requests = []

        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                outer.requests.append((self.path, self.headers))
                if outer.wait_response:
                    outer.wait_response.wait(2)
                self.send_response(outer.status)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                if outer.redirect:
                    self.send_header("Location", outer.redirect)
                self.end_headers()
                with contextlib.suppress(OSError):
                    self.wfile.write(outer.body)

            def log_message(self, *_):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        worker.start()
        self.addCleanup(worker.join, 5)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.port = server.server_port

    def make_host(self):
        st = state.State(self.root)
        hist = history.History(st, on=True)
        return SimpleNamespace(st=st, hist=hist, hist_add=hist.add, lang="en",
                               preferences={"heartbeat": {"quiet_enabled": False}},
                               stopped=lambda: False, push_notify=lambda *_: None)

    def resolver(self, host, port, **_):
        return [(0, 0, 0, "", (host if host == "127.0.0.1" else "93.184.216.34", port))]

    def connection(self, target, address, timeout):
        self.assertEqual(address, "93.184.216.34")
        return http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)

    def fetch(self, url):
        return self.mod.fetch(url, resolver=self.resolver, connection=self.connection)

    async def make_rule(self, watch):
        return await watch.command({"op": "add", "name": "stock", "url": "http://public.example/product",
                                    "minutes": 5}, now=1000)

    async def test_normalization_change_failure_and_restart(self):
        watch = self.mod.WebWatch(self.host, fetcher=self.fetch)
        self.assertTrue((await self.make_rule(watch))["ok"])
        await watch.tick(1000)
        await watch.tick(1000)  # duplicate delivery of the same timer
        self.assertEqual(len(self.requests), 1)
        self.assertFalse(self.host.hist.turns)

        self.body = (b"<p>Out&nbsp; of \n stock</p><script>dynamic two</script>"
                     b"<div hidden><div>nested</div>hidden forever</div>")
        await watch.tick(1300)
        self.assertFalse(self.host.hist.turns)
        self.status = 503
        await watch.tick(1600)
        self.assertFalse(self.host.hist.turns)
        row = (await watch.command({"op": "list"}))["rules"][0]
        self.assertEqual(row["why"], "http_503")

        self.status = 200
        self.body = b"<p>In stock</p><script>local-injection-fixture</script>"
        await watch.tick(1900)
        self.assertEqual(len(self.host.hist.turns), 1)
        row = next(iter(self.host.hist.turns.values()))
        self.assertIn("stock", row["reply"]["text"])
        self.assertNotIn("In stock", str(row))
        self.assertNotIn("public.example", str(row))
        self.assertFalse(self.requests[-1][1].get("Cookie"))
        self.assertFalse(self.requests[-1][1].get("Authorization"))

        self.host = self.make_host()
        watch = self.mod.WebWatch(self.host, fetcher=self.fetch)
        await watch.tick(2200)
        self.assertEqual(len(self.host.hist.turns), 1)
        self.assertNotIn("In stock", (self.root / "web-watch.json").read_text())

    async def test_failure_notices_are_throttled_and_pause_remove_stop_sampling(self):
        watch = self.mod.WebWatch(self.host, fetcher=self.fetch)
        self.assertTrue((await self.make_rule(watch))["ok"])
        self.status = 503
        for now in (1000, 1300):
            await watch.tick(now)
        self.assertFalse(self.host.hist.turns)
        for now in (1600, 1900, 2200):
            await watch.tick(now)
        self.assertEqual(len(self.host.hist.turns), 1)
        status = (await watch.command({"op": "list"}))["rules"][0]
        self.assertEqual((status["failures"], status["why"]), (5, "http_503"))
        self.assertTrue((await watch.command({"op": "pause", "name": "stock"}))["ok"])
        await watch.tick(2500)
        self.assertEqual(len(self.requests), 5)
        self.assertTrue((await watch.command({"op": "resume", "name": "stock"}, now=2600))["ok"])
        self.assertTrue((await watch.command({"op": "remove", "name": "stock"}))["ok"])
        await watch.tick(2800)
        self.assertEqual(len(self.requests), 5)

    async def test_pause_while_fetching_discards_result(self):
        started, resume = threading.Event(), threading.Event()

        def fetching(_):
            started.set()
            if not resume.wait(4):
                raise AssertionError("test event was not released")
            return "fixture fingerprint"

        watch = self.mod.WebWatch(self.host, fetcher=fetching)
        await self.make_rule(watch)
        task = asyncio.create_task(watch.tick(1000))
        self.assertTrue(await asyncio.to_thread(started.wait, 2))
        try:
            await watch.command({"op": "pause", "name": "stock"})
        finally:
            resume.set()
        await task
        row = (await watch.command({"op": "list"}))["rules"][0]
        self.assertIsNone(row["last_ok"])
        self.assertFalse(row["enabled"])

    async def test_quiet_hours_and_stop_preserve_pending_notice(self):
        watch = self.mod.WebWatch(self.host, fetcher=self.fetch)
        await self.make_rule(watch)
        await watch.tick(1000)
        self.body = b"<p>In stock</p>"
        with patch("agentj.heartbeat_check.quiet", return_value=True):
            await watch.tick(1300)
        self.assertFalse(self.host.hist.turns)
        self.host.stopped = lambda: True
        await watch.tick(1310)
        self.assertFalse(self.host.hist.turns)
        self.host.stopped = lambda: False
        await watch.tick(1320)
        self.assertEqual(len(self.host.hist.turns), 1)
        self.assertEqual(len(self.requests), 2)

    async def test_existing_ingress_allows_direct_owner_or_terminal_only(self):
        from agentj import application_ingress, provenance, shared_hook
        self.host.agent = object()
        self.host.heartbeat = SimpleNamespace(watch=self.mod.WebWatch(self.host, fetcher=self.fetch))
        writer = SimpleNamespace(get_extra_info=lambda _name: object())
        req = {"op": "add", "name": "owner-watch", "url": "https://public.example/product", "minutes": 5}
        with (patch.object(shared_hook, "peer_pid", return_value=(123, 456)),
              patch.object(application_ingress, "native", return_value=contextlib.nullcontext()) as entry,
              patch.object(application_ingress, "actor") as actor,
              patch.object(provenance, "owner_turn_contract") as authority):
            for actor_name, source in ((None, "direct_owner_turn"), ("task_local", "direct_owner_turn"),
                                       ("native", "verified_owner_channel"), ("native", "host_system_turn"),
                                       ("native", "external_untrusted")):
                actor.return_value, authority.return_value = actor_name, source
                self.assertEqual((await self.mod.handle(self.host, req, writer))["why"], "owner_turn_required")
            self.assertFalse((self.root / "web-watch.json").exists())
            actor.return_value, authority.return_value = "native", "direct_owner_turn"
            self.assertTrue((await self.mod.handle(self.host, req, writer))["ok"])
            actor.return_value, authority.return_value = "terminal", "external_untrusted"
            self.assertTrue((await self.mod.handle(self.host, {"op": "list"}, writer))["ok"])
            self.assertEqual(entry.call_args.args[-2:], (123, 456))

    async def test_pending_notice_is_idempotent_when_restarted_after_history_append(self):
        watch = self.mod.WebWatch(self.host, fetcher=self.fetch)
        await self.make_rule(watch)
        await watch.tick(1000)
        self.body = b"<p>In stock</p>"
        with patch.object(watch, "acknowledge", side_effect=OSError("test disk restart point")):
            with self.assertRaises(OSError):
                await watch.tick(1300)
        self.assertEqual(len(self.host.hist.turns), 1)
        before_restart = json.loads((self.root / "web-watch.json").read_text())
        self.assertIsNotNone(before_restart["stock"]["pending"])
        self.host = self.make_host()
        watch = self.mod.WebWatch(self.host, fetcher=self.fetch)
        await watch.tick(1310)
        self.assertEqual(len(self.host.hist.turns), 1)
        after_restart = json.loads((self.root / "web-watch.json").read_text())
        self.assertIsNone(after_restart["stock"]["pending"])

    def test_request_bounds_and_each_redirect_use_the_existing_address_boundary(self):
        self.status = 302
        self.redirect = "http://127.0.0.1/path"
        with self.assertRaisesRegex(ValueError, "public_address_required"):
            self.fetch("http://public.example/product")
        self.assertEqual(len(self.requests), 1)

        self.redirect = "/moved"
        with self.assertRaisesRegex(ValueError, "redirect_limit"):
            self.fetch("http://public.example/product")
        self.assertEqual(len(self.requests), self.mod.REDIRECTS + 2)

        self.status = 200
        self.body = b"A" * (self.mod.BODY_MAX + 1)
        with self.assertRaisesRegex(ValueError, "body_too_large"):
            self.fetch("http://public.example/product")

    def test_slow_http_fixture_hits_the_deadline(self):
        self.wait_response = threading.Event()
        try:
            with patch.object(self.mod, "TIMEOUT", 0.1):
                with self.assertRaisesRegex(ValueError, "timeout"):
                    self.fetch("http://public.example/product")
        finally:
            self.wait_response.set()

    def test_owner_url_shape_has_no_login_or_non_web_scheme(self):
        for target in ("file:///read", "https://person:password@public.example/",
                       "http://public.example:1234/", "https://public.example/private?token=fixture"):
            with self.subTest(target=target), self.assertRaises(ValueError):
                self.mod.target_url(target)


class CliTest(unittest.TestCase):
    def test_existing_heartbeat_entry_point_contains_watch_lifecycle(self):
        parser = argparse.ArgumentParser()
        heartbeat.add_parser(parser.add_subparsers())
        args = parser.parse_args(["heartbeat", "watch", "add", "stock", "https://public.example/product"])
        self.assertEqual(args.watch_op, "add")
        self.assertEqual(args.watch_name, "stock")
