"""0.31.0: the 4-second revocation poll wrote one `credential_revoke` line per round although nothing changed
(two hosts, one week: 12.5 of 13.7 万 lines, the 10 MB log rotated weekly). A round that changes no state writes
no line; every real revocation, local retirement and crash re-apply still writes its own."""
import _hermetic
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch
from agentj import credential_revoke as cr, cloud, wire, serve
from agentj.state import State


class _Fixture(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='aj-031-'); self.addCleanup(self.tmp.cleanup)
        self.st = State(Path(self.tmp.name) / 's'); self.st.init()
        host = wire.b64u(b'h' * 16)
        cloud._write_cloud_file(self.st, {'api': 'https://agentj.app/api', 'host_id': host, 'tenant': {'slug': 'p490qa', 'name': 'QA'},
                                          'linked_at': 1, 'last_seq': 0, 'via': 'code'})
        self.q = {'host': host, 'epoch': 0, 'fingerprints': [], 'queries': []}
        self.h = serve.Host(self.st, events='jsonl', read_stdin=False)
        self.h._drop_device = AsyncMock()
        self.lines = []
        real = self.st.log
        self.st.log = lambda ev, **kw: (self.lines.append((ev, kw)), real(ev, **kw))[1]

    def device(self, name):
        cred = wire.b64u(os.urandom(32)); pub = os.urandom(32)
        self.st.pair_device(pub, name, os.urandom(32)); self.st.set_passkey(pub, {'id': cred, 'sc': 0})
        return wire.device_id(pub), pub, 'm.agentj.app:' + cr.fingerprint(cred)

    def summary(self):
        return [kw for ev, kw in self.lines if ev == 'credential_revoke' and kw.get('result') == 'applied']

    def per_credential(self):
        return [kw for ev, kw in self.lines if ev == 'credential_revoke' and kw.get('phase') == 'applied']

    async def apply(self, q, times=1):
        for _ in range(times):
            await self.h.credential_revocations.apply(q)


class RevokeLogFlood(_Fixture):
    async def test_unchanged_rounds_write_at_most_one_line(self):
        self.device('phone')
        await self.apply(self.q, 200)                       # 200 polls ≈ 13 minutes of the 4-second loop
        self.assertLessEqual(len(self.summary()), 1)
        self.assertEqual(self.per_credential(), [])
        self.assertEqual(cr.read(self.st)['ack_epoch'], 0)   # the ACK itself is still committed
        self.h._drop_device.assert_not_awaited()

    async def test_unchanged_rounds_after_a_restart_stay_silent(self):
        await self.apply(self.q, 3)
        self.lines.clear()
        self.h = serve.Host(State(self.st.root), events='jsonl', read_stdin=False); self.h._drop_device = AsyncMock()
        real = self.h.st.log
        self.h.st.log = lambda ev, **kw: (self.lines.append((ev, kw)), real(ev, **kw))[1]
        await self.apply(self.q, 50)
        self.assertEqual(self.summary(), [])

    async def test_every_real_revocation_keeps_its_lines(self):
        a, pa, fa = self.device('a'); b, pb, fb = self.device('b'); self.device('kept')
        await self.apply(self.q, 5)
        self.lines.clear()
        await self.apply({**self.q, 'epoch': 1, 'fingerprints': [fa]})
        self.assertEqual([x['fingerprint'] for x in self.per_credential()], [fa.rsplit(':', 1)[1]])
        self.assertEqual([(x['epoch'], x['count']) for x in self.summary()], [(1, 1)])
        await self.apply({**self.q, 'epoch': 1, 'fingerprints': [fa]}, 100)     # the same snapshot keeps arriving
        self.assertEqual(len(self.summary()), 1); self.assertEqual(len(self.per_credential()), 1)
        await self.apply({**self.q, 'epoch': 2, 'fingerprints': [fa, fb]})
        self.assertEqual([x['fingerprint'] for x in self.per_credential()], [fa.rsplit(':', 1)[1], fb.rsplit(':', 1)[1]])
        self.assertEqual([(x['epoch'], x['count']) for x in self.summary()], [(1, 1), (2, 2)])
        await self.apply({**self.q, 'epoch': 3, 'fingerprints': [fa, fb]})      # account incident: new epoch, no new credential
        self.assertEqual([(x['epoch'], x['count']) for x in self.summary()], [(1, 1), (2, 2), (3, 2)])
        self.assertFalse(self.st.is_allowed(pa)); self.assertFalse(self.st.is_allowed(pb))
        self.assertEqual(self.h._drop_device.await_count, 2)

    async def test_local_retirement_at_the_same_epoch_is_logged(self):
        did, pub, fp = self.device('retired')
        await self.apply(self.q, 3)
        self.lines.clear()
        with self.st.devices_lock():                                            # what security_rotation's tombstone does
            j = cr.read(self.st); j['local_fingerprints'] = [fp.rsplit(':', 1)[1]]
            self.st.write_private(self.st.root / 'credential_revocations.json', json.dumps(j).encode())
        await self.apply(self.q, 20)
        self.assertEqual([x['count'] for x in self.summary()], [1])
        self.h._drop_device.assert_awaited_once_with(did, 'credential_revoked', True)

    async def test_reapply_after_a_crash_before_the_ack_is_logged(self):
        await self.apply({**self.q, 'epoch': 4})
        self.lines.clear()
        with self.st.devices_lock():                                            # journal advanced, ACK commit lost
            j = cr.read(self.st); j['ack_epoch'] = 0
            self.st.write_private(self.st.root / 'credential_revocations.json', json.dumps(j).encode())
        await self.apply({**self.q, 'epoch': 4}, 10)
        self.assertEqual([x['epoch'] for x in self.summary()], [4])
        self.assertEqual(cr.read(self.st)['ack_epoch'], 4)


class RevokeHeartbeat(_Fixture):
    """One `result=alive` line per hour of healthy polling (monotonic clock, injectable), whatever the number of rounds.
    Field names are ones State.LOG_FIELDS keeps: count = rounds in the hour, change = rounds that changed state."""
    def setUp(self):
        super().setUp()
        self.now = 1000.0
        r = self.h.credential_revocations
        r.clock = lambda: self.now; r.beat = [self.now, 0, 0]

    def alive(self):
        return [kw for ev, kw in self.lines if ev == 'credential_revoke' and kw.get('result') == 'alive']

    async def spin(self, q, hours, step):
        for _ in range(int(hours * 3600 / step)):
            self.now += step
            await self.h.credential_revocations.apply(q)

    async def test_idle_hours_write_one_line_each_whatever_the_round_count(self):
        await self.apply(self.q)                              # first-ever round: the one summary line
        self.h.credential_revocations.beat = [self.now, 0, 0]  # (that round is a change; start a clean hour)
        for step in (120, 40):                                 # 3× the rounds, the same number of lines
            self.lines.clear()
            await self.spin(self.q, 5, step)
            got = self.alive()
            self.assertIn(len(got), (4, 5, 6), step)
            self.assertEqual({x['change'] for x in got}, {0})
            self.assertTrue(all(abs(x['count'] - 3600 // step) <= 1 for x in got), got)
            self.assertEqual(self.summary(), [])
            self.assertEqual(set(got[0]) - self.st.LOG_FIELDS, set())    # nothing the log's allowlist would drop

    async def test_no_line_before_an_hour_and_none_for_the_first_round_after_a_restart(self):
        await self.spin(self.q, 0.9, 60)
        self.assertEqual(self.alive(), [])
        self.h = serve.Host(State(self.st.root), events='jsonl', read_stdin=False); self.h._drop_device = AsyncMock()
        real = self.h.st.log
        self.h.st.log = lambda ev, **kw: (self.lines.append((ev, kw)), real(ev, **kw))[1]
        await self.h.credential_revocations.apply(self.q)
        self.assertEqual(self.alive(), [])

    async def test_an_hour_with_changes_reports_how_many_and_keeps_each_record(self):
        a, pa, fa = self.device('a'); b, pb, fb = self.device('b')
        await self.apply(self.q)
        self.lines.clear(); self.h.credential_revocations.beat = [self.now, 0, 0]
        await self.spin(self.q, 0.25, 60)
        await self.apply({**self.q, 'epoch': 1, 'fingerprints': [fa]})
        await self.spin({**self.q, 'epoch': 1, 'fingerprints': [fa]}, 0.25, 60)
        await self.apply({**self.q, 'epoch': 2, 'fingerprints': [fa, fb]})
        await self.spin({**self.q, 'epoch': 2, 'fingerprints': [fa, fb]}, 0.6, 60)
        self.assertEqual([x['change'] for x in self.alive()], [2])
        self.assertEqual([(x['epoch'], x['count']) for x in self.summary()], [(1, 1), (2, 2)])
        self.assertEqual(len(self.per_credential()), 2)
        self.lines.clear()
        await self.spin({**self.q, 'epoch': 2, 'fingerprints': [fa, fb]}, 1.1, 60)
        self.assertEqual([x['change'] for x in self.alive()], [0])

    async def test_a_failed_round_is_not_counted(self):
        await self.apply(self.q)
        r = self.h.credential_revocations; r.beat = [self.now, 0, 0]
        for _ in range(3):
            with self.assertRaises(ValueError):
                await r.apply({**self.q, 'epoch': 0, 'fingerprints': ['m.agentj.app:' + 'a' * 64]})   # same epoch, other set
        self.assertEqual(r.beat[1:], [0, 0])


class RevokeIdleWrites(_Fixture):
    """An idle round used to rewrite the journal twice and the allowlist once (new inode + fsync every 4 s). Bytes already on
    disk in our own 0600 regular file are left alone; every other case, and every change, writes exactly as before."""
    FILES = ('credential_revocations.json', 'devices.json')

    def ident(self, st=None):
        out = {}
        for name in self.FILES:
            s = os.lstat((st or self.st).root / name)
            out[name] = (s.st_ino, s.st_mtime_ns, s.st_ctime_ns, s.st_mode)
        return out

    def host_on(self, root):
        h = serve.Host(State(root), events='jsonl', read_stdin=False); h._drop_device = AsyncMock()
        return h

    async def test_idle_rounds_leave_both_files_untouched(self):
        self.device('phone'); self.device('tablet')
        await self.apply(self.q, 2)                           # settles: first journal, allowlist in apply's own encoding
        before = self.ident(); writes = []
        real = self.st.write_private
        with patch.object(self.st, 'write_private', side_effect=lambda p, d: (writes.append(p.name), real(p, d))[1]):
            await self.apply(self.q, 100)
        self.assertEqual(self.ident(), before)
        self.assertEqual(writes, [])

    async def test_a_real_revocation_writes_the_same_bytes_in_the_same_order_as_always_writing(self):
        a, pa, fa = self.device('a'); self.device('kept')
        await self.apply(self.q, 2)
        twin = Path(self.tmp.name) / 'twin'; shutil.copytree(self.st.root, twin)
        steps = [{**self.q, 'epoch': 1, 'fingerprints': [fa]}, {**self.q, 'epoch': 1, 'fingerprints': [fa]}, {**self.q, 'epoch': 2, 'fingerprints': [fa]}]

        async def play(h, always):
            seen = []; real = h.st.write_private
            async def run():
                for q in steps: await h.credential_revocations.apply(q)
            with patch.object(h.st, 'write_private', side_effect=lambda p, d: (seen.append((p.name, d)), real(p, d))[1]):
                if always:                                    # the implementation before this change
                    with patch.object(cr, '_put', lambda st, path, data: st.write_private(path, data)): await run()
                else: await run()
            return seen
        new = await play(self.h, False)
        old = await play(self.host_on(twin), True)
        for name in self.FILES:
            self.assertEqual((self.st.root / name).read_bytes(), (twin / name).read_bytes(), name)
        # every write the new code makes is one the old code made, in the same relative order; the old code's extra ones
        # are exactly the ones whose bytes were already on disk
        it = iter(old)
        self.assertTrue(all(w in it for w in new), (new, old))
        self.assertEqual([n for n, _ in new][:2], ['credential_revocations.json', 'devices.json'])   # journal before allowlist
        self.assertEqual(json.loads(new[-1][1])['ack_epoch'], 2)                                  # ACK commit is last
        self.assertLess(len(new), len(old))
        self.assertFalse(State(self.st.root).is_allowed(pa))

    async def test_anything_but_our_own_identical_private_file_is_written_as_before(self):
        self.device('phone')
        await self.apply(self.q, 2)
        j = self.st.root / 'credential_revocations.json'; d = self.st.devices_path
        good = {p: p.read_bytes() for p in (j, d)}
        def check():
            for p in (j, d):
                s = os.lstat(p)
                self.assertTrue(os.path.isfile(p) and not os.path.islink(p)); self.assertEqual(s.st_mode & 0o7777, 0o600, p.name)
                self.assertEqual(p.read_bytes(), good[p])
        for p in (j, d):
            with self.subTest('mode', f=p.name):
                os.chmod(p, 0o644); ino = os.lstat(p).st_ino
                await self.apply(self.q); check(); self.assertNotEqual(os.lstat(p).st_ino, ino)
            with self.subTest('unreadable', f=p.name):
                os.chmod(p, 0)
                with self.assertRaises(OSError): await self.apply(self.q)   # apply's own read fails first, as before
                os.chmod(p, 0o600)
                check()
            with self.subTest('symlink', f=p.name):
                side = p.with_name(p.name + '.elsewhere'); side.write_bytes(good[p]); os.chmod(side, 0o600)
                p.unlink(); p.symlink_to(side)
                await self.apply(self.q); check()
            with self.subTest('other bytes', f=p.name):
                p.write_bytes(good[p] + b'\n')
                await self.apply(self.q); check()
        with self.subTest('journal missing'):
            j.unlink()
            await self.apply(self.q); check()

    async def test_crash_between_journal_and_allowlist_still_fails_closed_and_replays(self):
        a, pa, fa = self.device('a')
        await self.apply(self.q, 2)
        real = self.st.write_private
        def crash(path, data):
            if path == self.st.devices_path: raise OSError('synthetic crash')
            real(path, data)
        q = {**self.q, 'epoch': 1, 'fingerprints': [fa]}
        with patch.object(self.st, 'write_private', side_effect=crash):
            with self.assertRaises(OSError): await self.apply(q)
        self.assertFalse(State(self.st.root).is_allowed(pa))
        self.assertEqual(cr.read(self.st).get('ack_epoch'), 0)
        self.assertIn(a, json.loads(self.st.devices_path.read_text()))          # raw allowlist still lists it …
        await self.apply(q)                                                     # … the replay finds the journal already on disk
        self.assertNotIn(a, json.loads(self.st.devices_path.read_text()))
        self.assertEqual(cr.read(self.st)['ack_epoch'], 1)
        self.h._drop_device.assert_awaited_once_with(a, 'credential_revoked', True)


class RevokeReviewNotes(RevokeIdleWrites):
    """Security review 12-04, N1–N3."""
    test_idle_rounds_leave_both_files_untouched = None
    test_a_real_revocation_writes_the_same_bytes_in_the_same_order_as_always_writing = None
    test_anything_but_our_own_identical_private_file_is_written_as_before = None
    test_crash_between_journal_and_allowlist_still_fails_closed_and_replays = None

    async def test_n1_a_skipped_write_still_queues_the_deferred_fsync(self):
        self.device('phone')
        await self.apply(self.q, 2)
        before = self.ident(); seen = []
        with patch.object(cr.diskq, 'settle', side_effect=lambda p: seen.append(Path(p).name)):
            await self.apply(self.q)
        self.assertEqual(seen, ['credential_revocations.json', 'devices.json', 'credential_revocations.json'])
        self.assertEqual(self.ident(), before)

    async def test_n2_a_hard_linked_or_foreign_owned_file_is_replaced_as_before(self):
        self.device('phone')
        await self.apply(self.q, 2)
        for name in self.FILES:
            p = self.st.root / name; good = p.read_bytes()
            with self.subTest('hard link', f=name):
                other = p.with_name(name + '.link'); os.link(p, other)
                await self.apply(self.q)
                self.assertEqual(os.lstat(p).st_nlink, 1); self.assertNotEqual(os.lstat(p).st_ino, os.lstat(other).st_ino)
                self.assertEqual(p.read_bytes(), good)
            with self.subTest('owner', f=name):
                ino = os.lstat(p).st_ino
                with patch.object(cr.os, 'geteuid', return_value=os.geteuid() + 1):
                    await self.apply(self.q)
                self.assertNotEqual(os.lstat(p).st_ino, ino); self.assertEqual(p.read_bytes(), good)
                ino = os.lstat(p).st_ino
                await self.apply(self.q)
                self.assertEqual(os.lstat(p).st_ino, ino)

    async def test_n3_a_cleaned_device_written_back_is_removed_again_with_one_line(self):
        a, pa, fa = self.device('a'); self.device('kept')
        await self.apply(self.q, 2)
        raw = json.loads(self.st.devices_path.read_text())
        q = {**self.q, 'epoch': 1, 'fingerprints': [fa]}
        await self.apply(q, 3)
        self.assertIn(a, cr.read(self.st)['cleaned'])
        self.lines.clear(); self.h._drop_device.reset_mock()
        self.st.devices_path.write_text(json.dumps(raw, indent=1, ensure_ascii=False)); os.chmod(self.st.devices_path, 0o600)
        self.assertFalse(State(self.st.root).is_allowed(pa))                    # the journal filter holds throughout
        await self.apply(q, 5)
        self.assertEqual([(x['epoch'], x['count']) for x in self.summary()], [(1, 1)])
        self.assertNotIn(a, json.loads(self.st.devices_path.read_text()))
        self.h._drop_device.assert_not_awaited()

    async def test_n3_a_reformatted_allowlist_is_rewritten_without_a_line(self):
        a, pa, fa = self.device('a'); self.device('kept')
        q = {**self.q, 'epoch': 1, 'fingerprints': [fa]}
        await self.apply(q, 3)
        self.lines.clear()
        compact = self.st.devices_path.read_bytes()
        self.st.devices_path.write_text(json.dumps(json.loads(compact), indent=1, ensure_ascii=False)); os.chmod(self.st.devices_path, 0o600)
        ino = os.lstat(self.st.devices_path).st_ino
        await self.apply(q, 5)
        self.assertEqual(self.st.devices_path.read_bytes(), compact); self.assertNotEqual(os.lstat(self.st.devices_path).st_ino, ino)
        self.assertEqual(self.summary(), [])


if __name__ == '__main__':
    unittest.main()
