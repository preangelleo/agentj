"""vr-cloud-red-host-tail-1222: a host state file nobody may look at is not an absent one.

Python 3.14's Path.exists() / is_file() / is_symlink() answer False where 3.13 raised PermissionError. Where the absence of a state file
decides something (a new identity, «nothing was revoked», «not paused», a replayed request), that answer overwrote data or
skipped the check. `unseen()` gives every Python the 3.14 answer and denies the named files, so each case here is red on
3.13 as well without the fix. tests/test_p0269_fenced_doctor.py keeps the first cases (doctor, init, the fence)."""
import _hermetic  # noqa: F401,I001
import asyncio
import builtins
import contextlib
import errno
import io
import json
import os
import pathlib
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
from agentj import (asr, auto_update, config_migrations, control, credential_revoke, default_agent, friend_report,  # noqa: E402
                    instance, isolation, keep_awake, peer, preferences, queued_authority, remote_pair, security_rotation,
                    session_choice, subscriptions, wf_resume, working_root)
from agentj.core import askbridge, dispatcher, native_order, order_host, orders  # noqa: E402
from agentj.state import State, _write_private  # noqa: E402
from _testtmp import TEST_TMP  # noqa: E402
import test_0334_upgrade_retry as upgrade  # noqa: E402


@contextlib.contextmanager
def unseen(*paths, write=True):
    """`paths` (and what is below them) cannot be looked at or opened; write=False: stat only, the rest works."""
    hidden = [os.path.abspath(p) for p in paths]

    def wrap(real):
        def f(p, *a, **k):
            if isinstance(p, (str, bytes, os.PathLike)):
                s = os.path.abspath(os.fsdecode(p))
                if any(s == h or s.startswith(h + os.sep) for h in hidden):
                    raise PermissionError(errno.EACCES, "Permission denied", s)
            return real(p, *a, **k)
        return f

    def exists(p, **kw):
        return os.path.exists(p)

    with contextlib.ExitStack() as es:
        es.enter_context(patch.object(pathlib.Path, "exists", exists))
        es.enter_context(patch.object(pathlib.Path, "is_file", lambda p, **kw: os.path.isfile(p)))
        es.enter_context(patch.object(pathlib.Path, "is_symlink", lambda p: os.path.islink(p)))
        es.enter_context(patch.object(os, "stat", wrap(os.stat)))
        if write:
            es.enter_context(patch.object(os, "open", wrap(os.open)))
            es.enter_context(patch.object(io, "open", wrap(io.open)))
            es.enter_context(patch.object(builtins, "open", wrap(builtins.open)))
        yield


class _Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="present-", dir=TEST_TMP)
        self.addCleanup(tmp.cleanup)
        self.tmp = pathlib.Path(tmp.name)
        env = patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.tmp / "xdg"), "AGENTJ_STATE_DIR": str(self.tmp / "s")})
        env.start()
        self.addCleanup(env.stop)
        self.st = State(self.tmp / "s")
        self.st.init(relay="ws://127.0.0.1:1")

    def put(self, rel, value):
        p = self.st.root / rel
        p.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        _write_private(p, value if isinstance(value, bytes) else json.dumps(value).encode())
        return p


class StateFiles(_Base):
    def test_exists_looks_at_every_file_before_it_answers(self):
        """all(map(…)) stopped at the first missing file: the denied one behind it was never looked at."""
        self.st.x25519_path.unlink()
        for denied in (self.st.ed25519_path, self.st.config_path):
            with self.subTest(denied.name), unseen(denied), self.assertRaises(PermissionError):
                self.st.exists()
        self.assertFalse(self.st.exists())

    def test_init_with_one_key_missing_never_replaces_the_denied_other(self):
        before = self.st.ed25519_path.read_bytes()
        self.st.x25519_path.unlink()
        with unseen(self.st.ed25519_path), self.assertRaises(PermissionError):
            self.st.init(relay="ws://127.0.0.1:1")
        self.assertEqual(self.st.ed25519_path.read_bytes(), before)
        self.assertFalse(self.st.x25519_path.exists())

    def test_init_keeps_the_paired_devices_it_cannot_see_and_writes_nothing(self):
        """A damaged identity is made anew, but the allowlist stays; a denied devices.json ended as `{}`."""
        paired = b'{"d1": {"name": "phone"}}'
        _write_private(self.st.devices_path, paired)
        for p in (self.st.x25519_path, self.st.ed25519_path):
            p.unlink()
        with unseen(self.st.devices_path), self.assertRaises(PermissionError):
            self.st.init(relay="ws://127.0.0.1:1")
        self.assertEqual(self.st.devices_path.read_bytes(), paired)
        self.assertFalse(self.st.ed25519_path.exists(), "refused after a new key was already written")
        self.st.init(relay="ws://127.0.0.1:1")                      # visible again: a new identity, the same devices
        self.assertEqual(self.st.devices_path.read_bytes(), paired)

    def test_init_does_not_take_a_denied_root_for_a_new_one(self):
        with unseen(self.st.root), self.assertRaises(PermissionError):
            self.st.init(relay="ws://127.0.0.1:1", force=True)

    def test_check_perms_does_not_skip_a_file_it_cannot_see(self):
        self.st.check_perms()
        for p in (self.st.devices_path, self.st.config_path):
            with self.subTest(p.name), unseen(p), self.assertRaises(PermissionError):
                self.st.check_perms()
        os.chmod(self.st.config_path, 0o644)
        with self.assertRaisesRegex(PermissionError, "0600"):
            self.st.check_perms()

    def test_a_denied_removal_ledger_counts_as_paired(self):
        self.assertFalse(self.st.paired_ever())
        with unseen(self.st.removed_path, write=False):
            self.assertTrue(self.st.paired_ever())
        self.put("removed.json", {})
        with unseen(self.st.removed_path):
            self.assertTrue(self.st.paired_ever())

    def test_the_fresh_setup_receipt_needs_a_visible_removal_ledger(self):
        root = self.tmp / "work"
        root.mkdir()
        fresh = State(self.tmp / "fresh")
        with patch.dict(os.environ, {"AGENTJ_STATE_DIR": str(fresh.root)}):
            fresh.init(relay="ws://127.0.0.1:1")
            got = working_root._InitialRootSetup(fresh, root)
            doc = isolation.with_choice(fresh, preferences.validate(preferences.read()[1]), preferences.read()[1])
            preferences.put(doc, "agent.working_root", str(root.resolve()))
            self.assertTrue(got.live(fresh, doc))
            with unseen(fresh.removed_path, write=False):
                self.assertFalse(got.live(fresh, doc))


class Guards(_Base):
    def denied(self, path, call):
        with unseen(path), self.assertRaises(PermissionError):
            call()

    def test_revocation_journals(self):
        j = self.put("credential_revocations.json", {"epoch": 3, "fingerprints": [], "devices": []})
        self.denied(j, lambda: credential_revoke.read(self.st))
        self.denied(j, lambda: credential_revoke.require_compatible_version(self.st, "0.1.0"))
        h = self.put("credential_history.json", {})
        self.denied(h, lambda: credential_revoke.history(self.st))
        r = self.put("security_rotation.json", {"done": False, "old": []})
        self.denied(r, lambda: security_rotation.read(self.st))
        j.unlink()                                                  # the only journal left is the one it cannot see
        self.denied(r, lambda: credential_revoke.require_compatible_version(self.st, "0.1.0"))

    def test_an_unreadable_revocation_journal_admits_nobody(self):
        self.st.add_device(b"\1" * 32, "phone")
        self.assertEqual(len(self.st.devices()), 1)
        with unseen(self.put("credential_revocations.json", {"epoch": 3, "fingerprints": [], "devices": []})):
            self.assertEqual(self.st.devices(), {})

    def test_revocation_poll_sequence(self):
        p = self.put("credential_revoke_seq.json", 7)
        owner = credential_revoke.Revocations(NS(st=self.st))
        with patch.object(credential_revoke.cloud, "read_cloud", return_value={"api": "x"}), \
             patch.object(self.st, "write_private") as write:
            self.denied(p, lambda: asyncio.run(owner.sync(post=lambda *a, **k: None)))
        write.assert_not_called()

    def test_a_signed_pairing_request_is_used_once(self):
        q = {"id": "q1", "expires_at": int(time.time() * 1000) + 60_000}
        self.assertTrue(remote_pair.consume(self.st, q))
        self.assertFalse(remote_pair.consume(self.st, q))
        p = self.st.root / "remote_pair_nonces.json"
        self.denied(p, lambda: remote_pair.consume(self.st, q))
        self.assertFalse(remote_pair.consume(self.st, q))

    def test_the_foreign_content_mark(self):
        from agentj import serve
        host = NS(st=self.st)
        self.assertFalse(serve.Host._foreign_seen(host))
        serve.Host._foreign_seen(host, True)
        self.denied(self.st.root / "busy" / "foreign_seen", lambda: serve.Host._foreign_seen(host))

    def test_control_safety_policy(self):
        p = self.put("control_safety.json", {})
        self.denied(p, lambda: control.Control(NS(st=self.st, channel="c", sk=None)))

    def test_queued_authority_link(self):
        p = self.put("cloud.json", {})
        host = NS(st=self.st, agent=NS(session=None, kind="claude"), hist=NS(epoch=1))
        with patch.object(queued_authority.cloud, "read_cloud", return_value=None):
            self.denied(p, lambda: queued_authority._identity(host))

    def test_isolation_recorded_on_stays_on(self):
        cfg = self.st.config()
        cfg["isolation_default"] = False
        _write_private(self.st.config_path, json.dumps(cfg).encode())
        self.assertFalse(isolation.selected(self.st, {}))
        p = self.put("runtime/isolation-choice.json", isolation.record(True))
        self.assertTrue(isolation.selected(self.st, {}))
        with unseen(p):
            self.assertTrue(isolation.selected(self.st, {}))
        p.unlink()
        m = self.put("config-migrations/" + isolation.MIGRATION + ".json", {})
        with unseen(m):
            self.assertTrue(isolation.selected(self.st, {}))

    def test_isolation_from_a_config_it_cannot_see(self):
        with patch.object(State, "exists", return_value=False):       # what the fence answers for a denied state
            self.denied(self.st.config_path, lambda: isolation.install_choice(self.st, {}))

    def test_legacy_shared_mode(self):
        cfg = self.st.config()
        cfg["agent"] = {"kind": "claude", "dir": str(self.tmp)}
        _write_private(self.st.config_path, json.dumps(cfg).encode())
        m = self.put("config-migrations/" + session_choice.LEGACY_MIGRATION + ".json", {})
        self.assertFalse(session_choice.legacy_shared(self.st))
        with unseen(m):
            self.assertFalse(session_choice.legacy_shared(self.st))

    def test_friend_reports_and_workflow_resume(self):
        store = NS(_p=lambda name: self.st.root / name)
        r = friend_report.Reporter.__new__(friend_report.Reporter)
        r.store = store
        self.denied(self.put(friend_report.FILE, {"records": {}, "remarks": {}, "sent": []}), r._read)
        self.denied(self.put(wf_resume.FILE, {}), lambda: wf_resume._load(self.st))

    def test_event_subscriptions(self):
        r = subscriptions.Router(NS(st=self.st))
        _write_private(r.path, b'{"routes": {}, "pending": []}')
        with unseen(r.path), patch("agentj.heartbeat._read_regular", return_value=None), self.assertRaises(PermissionError):
            r._load()

    def test_the_owners_sleep_settings(self):
        p = self.put("keep-awake.json", {"version": 1, "system": "linux", "targets": []})
        self.denied(p, lambda: keep_awake.load(p))

    def test_the_provisional_agent_is_offered_once(self):
        once = self.put("default-agent/provisional", b"1\n")
        host = NS(st=self.st, preferences={})
        with patch.object(default_agent, "on", return_value=True), patch.object(default_agent, "_any_harness", return_value=False), \
             patch.object(default_agent, "_v2", return_value=True), patch.object(self.st, "set_agent_config") as set_agent, \
             unseen(once):
            self.assertIsNone(default_agent.provisional(host))
        set_agent.assert_not_called()

    def test_asr_setting(self):
        self.denied(self.st.config_path, lambda: asr._set_setting(self.st.root, engine="off"))


class Overwrites(_Base):
    def test_the_peer_identity(self):
        """load_or_create opens the folder up again (chmod 0700) before it writes: the old id was gone for good."""
        first = peer.PeerKeys.load_or_create(self.st).id
        d = self.st.root / "peer"
        for name in ("peer_x25519.key", "peer_ed25519.key"):
            with self.subTest(name), unseen(d / name, write=False), self.assertRaises(PermissionError):
                peer.PeerKeys.load_or_create(self.st)
        (d / "peer_x25519.key").rename(d / "moved")                  # missing first, denied second
        with unseen(d / "peer_ed25519.key", write=False), self.assertRaises(PermissionError):
            peer.PeerKeys.load_or_create(self.st)
        (d / "moved").rename(d / "peer_x25519.key")
        self.assertEqual(peer.PeerKeys.load(self.st).id, first)

    def test_the_api_key_pepper(self):
        from agentj.bots.store import Store as Bots
        from agentj.seat_api.store import Store
        bots = Bots(self.st.root / "bots")
        self.addCleanup(bots.db.close)
        Store(bots)
        p = bots.root / "api-pepper"
        before = p.read_bytes()
        with unseen(p, write=False), self.assertRaises(PermissionError):
            Store(bots)
        self.assertEqual(p.read_bytes(), before)

    def test_finished_config_migrations(self):
        config_migrations.run(self.st)
        self.assertEqual(config_migrations.run(self.st, pending=True)["pending"], [])
        with unseen(self.st.root / "config-migrations", write=False):
            with self.assertRaises(PermissionError):
                config_migrations.run(self.st, pending=True)
            with self.assertRaises(PermissionError):
                config_migrations.run(self.st)

    def test_a_failed_migration_keeps_what_it_could_not_see(self):
        choice = self.put("runtime/isolation-choice.json", isolation.record(True))
        good = self.put("runtime/last-good.json", {"kept": 1})
        only = [m for m in config_migrations.MIGRATIONS if m[0] == isolation.MIGRATION]
        for p in (choice, good):
            before = p.read_bytes()
            with self.subTest(p.name), patch.object(config_migrations, "MIGRATIONS", only), \
                 patch.object(preferences, "commit_files", side_effect=OSError("disk")), \
                 unseen(p, write=False), self.assertRaises(PermissionError):
                config_migrations.run(self.st)
            self.assertTrue(p.exists(), "the rollback deleted it")
            self.assertEqual(p.read_bytes(), before)

    def test_a_failed_config_write_keeps_last_good(self):
        preferences.ensure()
        good = self.put("runtime/last-good.json", {"kept": 1})
        raw = preferences.path().read_text()
        look = os.stat
        with unseen(good, write=False):
            deny = os.stat

            def save(*a):                       # save_good's chmod makes the folder visible again, then the disk fails
                os.stat = look
                raise OSError("disk")
            try:
                with patch.object(preferences, "save_good", save), self.assertRaises(OSError) as err:
                    preferences.commit_files(self.st, raw, preferences.validate(preferences.parse(raw)))
            finally:
                os.stat = deny
        self.assertIsInstance(err.exception, PermissionError)
        self.assertTrue(good.exists(), "last-good.json deleted by the failed write")

    def test_other_instances(self):
        root = self.tmp / "agentj-3"
        root.mkdir()
        for name in ("host_x25519.key", "config.json", "cloud.json"):
            (root / name).write_text("{}")
        with patch.object(instance, "state_root", return_value=root), patch.object(instance, "_run") as run:
            self.assertTrue(instance.exists(3))
            with unseen(root / "host_x25519.key"), self.assertRaises(PermissionError):
                instance.exists(3)
            with unseen(root / "config.json"), self.assertRaises(PermissionError):
                instance.exists(3)
            with unseen(root / "cloud.json"), self.assertRaises(PermissionError):
                instance.remove(3)
            run.assert_not_called()
            (root / "host_x25519.key").unlink()                      # missing first, denied second
            with unseen(root / "config.json"), self.assertRaises(PermissionError):
                instance.exists(3)
        self.assertTrue((root / "cloud.json").exists())


class Orders(_Base):
    def test_the_global_pause(self):
        dispatcher.set_paused(self.st.root, True)
        self.assertTrue(dispatcher.paused(self.st.root))
        with unseen(orders.root(self.st.root) / ".paused"), self.assertRaises(PermissionError):
            dispatcher.paused(self.st.root)

    def test_a_running_generation_is_not_launched_twice(self):
        p = self.put("order/execution.json", {"generation": "g"})
        o = NS(path=p.parent, id="o", state=lambda: "stale")
        self.assertEqual(askbridge.Server._generation(o), "g")
        with unseen(p):
            with self.assertRaises(PermissionError):
                askbridge.Server._generation(o)
            with patch.object(dispatcher, "_last_launch", return_value={}), patch.object(dispatcher, "_key", return_value="k"), \
                 self.assertRaises(PermissionError):
                dispatcher._occupied(o)

    def test_a_spent_budget_is_not_reset(self):
        p = self.put("order/native-budget.json", {"active": True})
        o = NS(path=p.parent, id="o", meta={"project": str(self.tmp), "fence": True}, events=lambda: [])
        with patch.object(native_order, "NativeState", return_value=self.st):
            with self.assertRaises(orders.OrderError) as err:
                native_order.Host(o, None, self.st.root)
            self.assertEqual(err.exception.code, "native_budget_unconfirmed")
            with unseen(p), self.assertRaises(PermissionError):
                native_order.Host(o, None, self.st.root)

    def test_a_replayed_order_request_is_refused(self):
        import hashlib
        parent = {"kind": "owner_turn", "session": "s", "harness": "claude"}
        digest = hashlib.sha256(json.dumps(parent, sort_keys=True).encode()).hexdigest()
        ledger = orders.root(self.st.root) / "_requests" / (digest + ".jsonl")
        host = NS(st=self.st, agent=NS(kind="claude"))
        req = {"args": {"action": "stop", "id": "none"}, "nonce": "0" * 32}
        with patch.object(order_host, "authority", return_value=(parent, {"dir": str(self.tmp)})), \
             patch.object(order_host.provenance, "turn_source", return_value={}):
            self.assertEqual(asyncio.run(order_host.handle(host, req))["why"], "bad_id")     # the nonce is spent now
            self.assertEqual(asyncio.run(order_host.handle(host, req))["why"], "replay")
            before = ledger.read_bytes()
            with unseen(ledger, write=False):
                again = asyncio.run(order_host.handle(host, req))
        self.assertEqual((again["result"], again["why"]), ("refused", "authority_or_shape"))
        self.assertEqual(ledger.read_bytes(), before)


class UpgradeAdvice(upgrade._Env):
    def test_no_older_version_is_offered_beside_a_journal_it_cannot_see(self):
        real = auto_update.recovery_commands
        with patch.object(auto_update, "recovery_commands", side_effect=real) as offered:
            result = self.attempt([(1, "error: broken")] * 3)
            self.assertEqual(result["result"], "rolled_back")
            self.assertTrue(offered.called)
            offered.reset_mock()
        journal = self.st.root / "credential_revocations.json"
        with patch.object(auto_update, "recovery_commands", side_effect=real) as offered, unseen(journal, write=False):
            result = self.attempt([(1, "error: broken")] * 3)
        offered.assert_not_called()
        self.assertIn(result["result"], ("rolled_back", "failed"))


if __name__ == "__main__":
    unittest.main()
