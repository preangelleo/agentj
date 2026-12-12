"""R0115/R0114 catalog: pure data, no real network, services or account state."""
import _hermetic  # noqa: F401
import asyncio
import copy
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from agentj import model_catalog as catalog, model_limits, usage
from agentj.state import State


def payload():
    return {"schema": "agentj.models/v1", "revision": 1,
            "harnesses": {"codex": [{"id": "future-model", "name": "Future Model", "efforts": ["high"]}]},
            "prices": {"future-model": {"in": 3, "out": 9, "cr": .3}},
            "limits": {"future-model": {"openai_input": 900000, "context": 1000000}}}


def envelope(data=None, raw=None):
    text = raw if raw is not None else json.dumps(data if data is not None else payload(), ensure_ascii=False)
    return json.dumps({"sha256": hashlib.sha256(text.encode()).hexdigest(), "payload": text}).encode()


class Catalog(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ.get("AGENTJ_TEST_TMP", os.environ.get("TEST_TMP")))
        self.addCleanup(self.tmp.cleanup)
        self.st = State(Path(self.tmp.name) / "state")
        self.st.root.mkdir()
        self.patch = mock.patch.object(catalog, "_current", catalog.builtin())
        self.patch.start()
        self.addCleanup(self.patch.stop)
        remote = mock.patch.object(catalog, "_remote", False)
        remote.start()
        self.addCleanup(remote.stop)

    def refresh(self, raw=None, error=None):
        with mock.patch.object(catalog, "_download", side_effect=error, return_value=raw or envelope()):
            return catalog.refresh(self.st)

    def test_exact_contract(self):
        p = {"schema": "agentj.models/v1", "revision": 1,
             "harnesses": {"codex": [{"id": "gpt-6.3-astra", "name": "GPT-6.3-Astra",
                                       "efforts": ["low", "medium", "high", "xhigh"]}]},
             "prices": {"gpt-6.3-astra": {"in": 8, "out": 40, "cr": .4}},
             "limits": {"gpt-6.3-astra": {"openai_input": 922000}}}
        self.assertEqual(catalog.decode(envelope(p)), p)
        p.update(harnesses={}, prices={}, limits={})
        self.assertEqual(catalog.decode(envelope(p)), p)

    def test_publisher_optional_fields_revision_and_missing_rate(self):
        p = payload(); p["revision"] = 2
        p["harnesses"] = {"gemini": [{"id": "future-model", "name": "Future"}]}
        p["limits"] = {"future-model": {}}
        self.assertEqual(catalog.decode(envelope(p)), p)
        self.assertIsNone(usage.estimate({"cw": 1000}, {"in": 8, "out": 40, "cr": .4}))
        for price in ({"in": 0, "out": 1, "cr": 0}, {"in": 1, "out": 1}):
            p["prices"] = {"future-model": price}
            with self.assertRaises(ValueError):
                catalog.decode(envelope(p))

    def test_strict_schema_bounds(self):
        invalid = []
        for key, value in (("schema", "other"), ("revision", True), ("revision", 0), ("endpoint", "https://example.com")):
            p = payload(); p[key] = value; invalid.append(p)
        for key, value in (("agentsrelay_input", 999999), ("context", True), ("context", 0), ("context", 100000001)):
            p = payload(); p["limits"]["future-model"][key] = value; invalid.append(p)
        for key, value in (("in", float("nan")), ("out", -1), ("cr", 10001), ("cw", True), ("url", "https://example.com")):
            p = payload(); p["prices"]["future-model"][key] = value; invalid.append(p)
        for row in ({"id": "bad\ncommand", "name": "Bad", "efforts": []},
                    {"id": "good", "name": "bad‮", "efforts": []},
                    {"id": "good", "name": "Good", "efforts": ["high", "high"]},
                    {"id": "good", "name": "Good", "efforts": ["execute"]},
                    {"id": "good", "name": "Good", "efforts": None, "default": True}):
            p = payload(); p["harnesses"]["codex"] = [row]; invalid.append(p)
        p = payload(); p["harnesses"]["shell"] = []; invalid.append(p)
        p = payload(); p["harnesses"]["codex"] *= 2; invalid.append(p)
        p = payload(); p["prices"] = {str(i): {"in": 1, "out": 1, "cr": .1} for i in range(4097)}; invalid.append(p)
        for p in invalid:
            with self.subTest(p=p), self.assertRaises(ValueError):
                catalog.decode(envelope(p))
        for raw in (b'{}', envelope(raw='{"schema":"a","schema":"b"}'),
                    b'{"sha256":"a","sha256":"b","payload":"{}"}', b'x' * (catalog.MAX_BYTES + 1)):
            with self.subTest(raw=raw[:40]), self.assertRaises(ValueError):
                catalog.decode(raw)

    def test_cache_revalidated_network_failure_and_tamper(self):
        self.refresh()
        self.assertIn("future-model", catalog.snapshot()["prices"])
        self.assertTrue(catalog.cache_path(self.st).exists())
        self.refresh(error=OSError("offline"))
        self.assertIn("future-model", catalog.snapshot()["prices"])
        raw = json.loads(envelope()); raw["payload"] += " "
        catalog.cache_path(self.st).write_text(json.dumps(raw))
        self.refresh(error=OSError("offline"))
        self.assertNotIn("future-model", catalog.snapshot()["prices"])

    def test_schema_or_integrity_failure_does_not_use_old_cache(self):
        for raw in (b'{}', envelope(raw='{}')):
            self.refresh()
            self.refresh(raw=raw)
            self.assertNotIn("future-model", catalog.snapshot()["prices"])
            self.refresh(error=OSError("offline"))
            self.assertNotIn("future-model", catalog.snapshot()["prices"])

    def test_remote_replacement_removes_old_rows(self):
        self.refresh()
        p = payload(); p.update(harnesses={}, prices={}, limits={})
        self.refresh(raw=envelope(p))
        self.assertNotIn("future-model", catalog.snapshot()["prices"])
        self.assertNotIn("future-model", [r["id"] for r in catalog.models("codex", [])])
        self.assertIsNone(model_limits.codex_context_limit("future-model", None, {"provider_kind": "openai"}))

    def test_all_harnesses_overlay_preserves_native_authority(self):
        for kind in ("claude", "codex", "opencode", "dsh", "kimi", "qwen"):
            p = payload(); p["harnesses"] = {kind: p["harnesses"]["codex"]}
            self.refresh(raw=envelope(p))
            native = [{"id": "future-model", "name": "Native", "efforts": ["low"], "disabled": True, "default": True}]
            out = catalog.models(kind, native)
            row = next(r for r in out if r["id"] == "future-model")
            self.assertTrue(row["disabled"])
            self.assertTrue(row["default"])
            self.assertEqual(row["efforts"], ["low"])
            self.assertEqual(native[0]["name"], "Native")
            self.assertNotIn("future-model", [r["id"] for r in catalog.models(kind, [], blocked={"future-model"})])

    def test_base_agent_projection_never_accumulates_remote(self):
        from agentj.agent import Agent
        a = Agent.__new__(Agent); a.kind = "codex"; a.models_cache = []
        self.refresh()
        self.assertIn("future-model", [r["id"] for r in a.models_cache])
        p = payload(); p.update(harnesses={}, prices={}, limits={})
        self.refresh(raw=envelope(p))
        self.assertNotIn("future-model", [r["id"] for r in a.models_cache])
        self.assertEqual(a._native_models_cache, [])

    def test_review_unknown_opencode_keeps_existing_default(self):
        self.assertEqual(model_limits.opencode_context_limit("vendor", "unknown-model"), 200000)
        self.refresh()
        self.assertEqual(model_limits.opencode_context_limit("vendor", "unknown-model"), 200000)
        self.assertEqual(model_limits.opencode_context_limit("vendor", "future-model"), 1000000)

    def test_review_full_native_list_keeps_remote_current_and_default(self):
        from agentj.agent import Agent
        a = Agent.__new__(Agent); a.kind = "codex"
        a.cfg = {"model": "native-39"}
        native = [{"id": f"native-{i}", "name": f"Native {i}", "efforts": None,
                   "default": i == 38} for i in range(40)]
        a.models_cache = native
        rows = a.models_cache
        ids = [r["id"] for r in rows]
        self.assertEqual(len(rows), 40)
        self.assertIn("gpt-6.3-astra", ids)
        self.assertIn("gpt-6.2-astra", ids)
        self.assertIn("native-39", ids)
        self.assertIn("native-38", ids)
        self.assertEqual(a._native_models_cache, native)
        self.refresh()
        self.assertIn("future-model", [r["id"] for r in a.models_cache])
        p = payload(); p.update(harnesses={}, prices={}, limits={})
        self.refresh(raw=envelope(p))
        self.assertEqual([r["id"] for r in a.models_cache], [r["id"] for r in native])

    def test_review_remote_names_order_and_candidate_default_only(self):
        from agentj.agent import Agent
        a = Agent.__new__(Agent); a.kind = "codex"; a.cfg = {}
        a.models_cache = [{"id": "native", "name": "Native", "efforts": ["low"],
                           "disabled": True, "default": True}]
        p = payload(); p["harnesses"]["codex"] = [
            {"id": "future-model", "name": "First", "efforts": ["high"], "default": True},
            {"id": "native", "name": "Renamed", "efforts": ["high"], "default": False}]
        self.refresh(raw=envelope(p))
        rows = a.models_cache
        self.assertEqual([r["id"] for r in rows], ["future-model", "native"])
        self.assertEqual(rows[1]["name"], "Renamed")
        self.assertEqual(rows[1]["efforts"], ["low"])
        self.assertTrue(rows[1]["disabled"])
        self.assertTrue(rows[1]["default"])
        self.assertTrue(rows[0]["catalog_default"])
        self.assertNotIn("default", rows[0])
        self.assertEqual(a.cfg, {})
        self.assertIsNone(a.cur_model())
        for value in (1, "true", None):
            p["harnesses"]["codex"][0]["default"] = value
            with self.assertRaises(ValueError):
                catalog.decode(envelope(p))
        p["harnesses"]["codex"][0]["default"] = True
        p["harnesses"]["codex"][1]["default"] = True
        with self.assertRaises(ValueError):
            catalog.decode(envelope(p))

    def test_exact_prices_unknown_and_owner_override(self):
        for model in ("gpt-6.2-astra", "gpt-6.3-astra"):
            price = usage.price_of(model)
            self.assertEqual({k: price[k] for k in ("in", "cr", "out")}, {"in": 8, "cr": .4, "out": 40})
            self.assertEqual(usage.estimate({"i": 1000000, "cr": 1000000, "o": 1000000}, price), 48.4)
        for unknown in ("gpt-6.3-astra-ultra", "claude-fable-5-99", "claude-opus-5-99", "new-model"):
            self.assertIsNone(usage.price_of(unknown))
            self.assertIsNone(usage.estimate({"i": 100}, usage.price_of(unknown)))
        self.refresh()
        self.assertEqual(usage.price_of("future-model")["in"], 3)
        with mock.patch.object(usage, "owner_prices", return_value={"future-model": {"in": 7, "out": 8}}):
            self.assertEqual(usage.price_of("future-model", self.st)["src"], "owner")

    def test_limits_only_sourced_and_never_remote_pool_policy(self):
        self.refresh()
        self.assertEqual(model_limits.codex_context_limit("future-model", None, {"provider_kind": "openai"}), 900000)
        self.assertIsNone(model_limits.codex_context_limit("future-model", None, {"provider_kind": "agentsrelay"}))
        self.assertEqual(model_limits.codex_context_limit("future-model", 123, {"provider_kind": "openai"}), 123)
        self.assertEqual(model_limits.opencode_context_limit("vendor", "future-model"), 1000000)
        self.assertEqual(model_limits.opencode_context_limit("vendor", "unknown-model"), 200000)
        self.assertIsNone(model_limits.codex_context_limit("gpt-6.2-astra", None, {"provider_kind": "openai"}))

    def test_fixed_https_download_no_redirect_or_env_url(self):
        with mock.patch.object(catalog.urllib.request, "build_opener") as build:
            build.return_value.open.return_value.__enter__.return_value.read.return_value = envelope()
            with mock.patch.dict(os.environ, {"AGENTJ_TEST": "0", "AGENTJ_MODEL_CATALOG_URL": "http://127.0.0.1/ignored"}):
                catalog._download()
            req = build.return_value.open.call_args.args[0]
            self.assertEqual(req.full_url, "https://agentj.app/models/catalog-v1.json")
            self.assertEqual(req.get_method(), "GET")
            self.assertNotIn("Authorization", req.headers)
            self.assertIsNone(catalog.NoRedirect().redirect_request(req, None, 302, "", {}, "http://example.com"))

    def test_loopback_refresh_replacement_and_offline_cache(self):
        import http.server
        import threading
        import urllib.request
        box = [envelope()]
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(box[0])
            def log_message(self, *args):
                pass
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        def transport():
            with urllib.request.urlopen(f"http://127.0.0.1:{server.server_port}/catalog", timeout=2) as response:
                return response.read(catalog.MAX_BYTES + 1)
        try:
            with mock.patch.object(catalog, "_download", side_effect=transport):
                catalog.refresh(self.st)
                self.assertIn("future-model", catalog.snapshot()["prices"])
                p = payload(); p.update(harnesses={}, prices={}, limits={})
                box[0] = envelope(p)
                catalog.refresh(self.st)
                self.assertNotIn("future-model", catalog.snapshot()["prices"])
        finally:
            server.shutdown(); server.server_close(); worker.join()
        self.refresh(error=OSError("offline"))
        self.assertNotIn("future-model", catalog.snapshot()["prices"])

    def test_actual_adapter_classes_share_nonaccumulating_projection(self):
        from agentj.agent import ClaudeAgent
        from agentj.agent_codex import CodexAgent
        from agentj.agent_opencode import OpenCodeAgent
        from agentj.agent_opencode2 import OpenCodeV2Agent
        from agentj.agent_dsh import DshAgent
        from agentj.agent_kimi import KimiAgent
        from agentj.agent_qwen import QwenAgent
        for cls in (ClaudeAgent, CodexAgent, OpenCodeAgent, OpenCodeV2Agent, DshAgent, KimiAgent, QwenAgent):
            with self.subTest(adapter=cls.__name__):
                a = cls.__new__(cls)
                mid = "vendor/future-model" if a.kind == "opencode" else "future-model"
                native = [{"id": "vendor/native", "name": "Native", "efforts": None}] if a.kind == "opencode" else []
                a.models_cache = native
                p = payload(); p["harnesses"] = {a.kind: [{"id": mid, "name": "Future", "efforts": []}]}
                self.refresh(raw=envelope(p))
                self.assertIn(mid, [r["id"] for r in a.models_cache])
                p.update(harnesses={}, prices={}, limits={})
                self.refresh(raw=envelope(p))
                self.assertNotIn(mid, [r["id"] for r in a.models_cache])
                self.assertEqual(a._native_models_cache, native)

    def test_codex_native_hidden_and_unavailable_survive_overlay(self):
        from agentj.agent_codex import CodexAgent
        a = CodexAgent.__new__(CodexAgent)
        a.models_cache = []
        a.proc = object()
        a.host = mock.Mock()
        a.cur_model = lambda: None
        a.meter = mock.Mock()
        a.persist = False
        a.unavailable_models = {"gpt-6.3-astra"}
        a.call = mock.AsyncMock(side_effect=[{"data": [{"id": "gpt-6.2-astra", "hidden": True}]}, {}])
        asyncio.run(a.refresh_models())
        self.assertNotIn("gpt-6.2-astra", [r["id"] for r in a.models_cache])
        row = next(r for r in a.models_cache if r["id"] == "gpt-6.3-astra")
        self.assertTrue(row["disabled"])

    def test_refresh_runs_io_on_worker_not_event_loop(self):
        import threading
        host = mock.Mock(st=self.st)
        threads = []
        def transport():
            threads.append(threading.get_ident())
            return envelope()
        with mock.patch.object(catalog, "_download", side_effect=transport):
            asyncio.run(catalog.update(host))
        self.assertNotEqual(threads, [threading.get_ident()])
        host.models_changed.assert_called_once()

    def _opencode_41st(self, flag):
        from agentj.agent_opencode import OpenCodeAgent
        from agentj.agent_opencode2 import OpenCodeV2Agent
        from agentj import provider_runtime
        for cls in (OpenCodeAgent, OpenCodeV2Agent):
            for duplicate in (False, True):
                with self.subTest(adapter=cls.__name__, flag=flag, duplicate=duplicate):
                    a = cls.__new__(cls); a.host = mock.Mock(); a.cfg = {}
                    a.models_cache = []
                    models = {f"native-{i}": {} for i in range(40)}
                    models["restricted"] = {flag: True}
                    local = {"vendor": {"models": {"restricted": {}}}} if duplicate else {}
                    p = payload(); p["harnesses"] = {"opencode": [
                        {"id": "vendor/restricted", "name": "Remote", "efforts": [], "default": True}]}
                    self.refresh(raw=envelope(p))
                    with mock.patch.object(provider_runtime, "configured", return_value=local):
                        a._set_models({"providers": [{"id": "vendor", "models": models}], "connected": ["vendor"]})
                    rows = {r["id"]: r for r in a.models_cache}
                    if flag == "hidden":
                        self.assertNotIn("vendor/restricted", rows)
                    else:
                        self.assertIn("vendor/restricted", rows)
                        self.assertTrue(rows["vendor/restricted"].get("disabled"))
                    self.assertNotIn("vendor/restricted", [r["id"] for r in a.usable_models])

    def test_review_opencode_41st_hidden_never_reintroduced(self):
        self._opencode_41st("hidden")

    def test_review_opencode_41st_disabled_never_reenabled(self):
        self._opencode_41st("disabled")

    def test_l1_complete_restrictions_with_bounded_display_iterator(self):
        from agentj.agent_opencode import OpenCodeAgent
        from agentj import provider_runtime
        class BoundedDisplay(dict):
            def items(self):
                for i, pair in enumerate(dict.items(self)):
                    if i >= 40:
                        raise AssertionError("display enumeration exceeded budget")
                    yield pair
        models = BoundedDisplay({f"m-{i}": {} for i in range(40)})
        models["hidden"] = {"hidden": True}
        models["disabled"] = {"disabled": True}
        a = OpenCodeAgent.__new__(OpenCodeAgent); a.host = mock.Mock(); a.cfg = {}; a.models_cache = []
        p = payload(); p["harnesses"] = {"opencode": [
            {"id": "vendor/hidden", "name": "Hidden", "default": True},
            {"id": "vendor/disabled", "name": "Disabled"}]}
        self.refresh(raw=envelope(p))
        with mock.patch.object(provider_runtime, "configured", return_value={}):
            a._set_models({"providers": [{"id": "vendor", "models": models}]})
        rows = {r["id"]: r for r in a.models_cache}
        self.assertNotIn("vendor/hidden", rows)
        self.assertTrue(rows["vendor/disabled"]["disabled"])
        self.assertIn("vendor/hidden", a._hidden_models)
        self.assertIn("vendor/disabled", a._disabled_models)

    def test_l1_builtin_retains_native_priority_remote_retains_publisher_order(self):
        native = [{"id": "native", "name": "Native", "disabled": True, "efforts": ["low"]}]
        self.assertEqual(catalog.models("codex", native)[0]["id"], "native")
        p = payload(); p["harnesses"]["codex"] += [{"id": "native", "name": "Renamed", "efforts": ["high"]}]
        self.refresh(raw=envelope(p))
        rows = catalog.models("codex", native)
        self.assertEqual([r["id"] for r in rows], ["future-model", "native"])
        self.assertTrue(next(r for r in rows if r["id"] == "native")["disabled"])

    def test_l1_stateless_update_does_not_touch_disk_or_network(self):
        from types import SimpleNamespace
        with mock.patch.object(catalog, "refresh") as refresh:
            asyncio.run(catalog.update(SimpleNamespace()))
        refresh.assert_not_called()

    def test_review_cache_symlink_fifo_and_predictable_tmp_are_refused(self):
        import stat
        target = Path(self.tmp.name) / "outside"
        target.write_bytes(envelope())
        path = catalog.cache_path(self.st)
        path.symlink_to(target)
        with self.assertRaises(OSError):
            catalog._read_cache(self.st)
        path.unlink()
        os.mkfifo(path)
        with self.assertRaises(OSError):
            catalog._read_cache(self.st)
        path.unlink()
        sentinel = b"unchanged external target"
        target.write_bytes(sentinel)
        path.with_suffix(path.suffix + ".tmp").symlink_to(target)
        path.with_name(path.name + ".tmp").symlink_to(target) if not path.with_name(path.name + ".tmp").exists() else None
        self.refresh()
        self.assertEqual(target.read_bytes(), sentinel)
        self.assertTrue(stat.S_ISREG(path.lstat().st_mode))
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_review_cache_ttl_future_and_offline_does_not_renew(self):
        import time
        self.refresh()
        path = catalog.cache_path(self.st)
        stamp = time.time() - 60
        os.utime(path, (stamp, stamp))
        self.refresh(error=OSError("offline"))
        self.assertEqual(path.stat().st_mtime, stamp)
        for stamp in (time.time() - 8 * 86400, time.time() + 3600):
            self.refresh()
            os.utime(path, (stamp, stamp))
            self.refresh(error=OSError("offline"))
            self.assertNotIn("future-model", catalog.snapshot()["prices"])

    def test_real_state_log_keeps_g44_fields_only(self):
        self.st.log("busy_sweep", serve=12, held=3, random_payload="discard")
        row = json.loads(self.st.log_path.read_text().strip())
        self.assertEqual((row["serve"], row["held"]), (12, 3))
        self.assertNotIn("random_payload", row)


if __name__ == "__main__":
    unittest.main()
