"""Bilateral SSH consent over the real Friends control and authenticated FakeNet peers."""
import _hermetic  # noqa: F401
import copy
import hashlib

from test_0304_any_signer import TwoHosts


class ConsentHosts(TwoHosts):
    def info(self, side):
        return side.svc.same_owner.info(self.other(side).id)

    def scope(self, side):
        return side.svc.same_owner.ssh_scope(self.other(side).id)

    def consent_target(self, side):
        view = self.info(side)
        text = '\n'.join(('agentj-ssh-consent-v1', self.other(side).id, view['ssh_relationship'],
                          str(view['ssh_epoch']), 'off' if view['ssh_local'] else 'on'))
        return self.target(side, value=hashlib.sha256(text.encode()).hexdigest()[:32])

    async def toggle(self, side, name=None):
        name = name or ('air' if side is self.A else 'mac')
        target = self.consent_target(side)
        res = await self.write(side, name, self.signed(side, name, target))
        self.assertTrue(res['ok'], res)
        await self.pump()
        return target


class SSHConsent(ConsentHosts):
    async def test_signed_edits_both_sides_and_replay(self):
        self.assertIsNone(self.scope(self.A))
        self.assertNotIn('ssh_epoch', self.info(self.A))
        await self.activate()
        for side in [self.A, self.B]:
            self.assertFalse(self.info(side)['ssh_local'])
            self.assertFalse(self.info(side)['ssh_remote'])
            self.assertIsNone(self.scope(side))
        original = await self.toggle(self.A)
        first = self.A.svc.net.of('ssh_consent')[-1][1]
        self.assertTrue(self.info(self.B)['ssh_remote'])
        self.assertIsNone(self.scope(self.A))
        self.assertIsNone(self.scope(self.B))
        await self.toggle(self.B)
        scope = self.scope(self.A)
        self.assertTrue(scope)
        self.assertEqual(scope, self.scope(self.B))
        await self.toggle(self.A)
        self.B.svc.on_app(self.A.id, first)
        self.assertFalse(self.info(self.B)['ssh_remote'])
        self.assertIsNone(self.scope(self.A))
        self.assertIsNone(self.scope(self.B))
        # Even a newly signed stale UI action cannot be replayed.
        self.assertFalse((await self.write(self.A, 'air', self.signed(self.A, 'air', original)))['ok'])
        await self.toggle(self.A)
        self.assertTrue(self.scope(self.A))
        self.assertNotEqual(self.scope(self.B), scope)
        self.assertEqual(self.scope(self.A), self.scope(self.B))

    async def test_pairing_signature_unbound_or_missing_uv_cannot_enable(self):
        await self.activate()
        target = self.consent_target(self.A)
        for name, obj in [('air', self.signed(self.A, 'air', target, uv=False)),
                          ('air', self.signed(self.A, 'air', self.target(self.A))),
                          ('safari', self.signed(self.A, 'safari', target)),
                          ('keyonly', self.signed(self.A, 'keyonly', target, uv=False))]:
            self.assertFalse((await self.write(self.A, name, obj))['ok'])
        self.assertFalse(self.info(self.A)['ssh_local'])
        self.assertFalse(self.A.svc.net.of('ssh_consent'))

    async def test_tampered_peer_and_old_generation(self):
        await self.activate()
        target = self.consent_target(self.A)
        self.assertTrue((await self.write(self.A, 'air', self.signed(self.A, 'air', target)))['ok'])
        packet = self.A.svc.net.of('ssh_consent')[-1][1]
        for field in ['sig', 'fa']:
            forged = copy.deepcopy(packet)
            forged['proof'][field] = ''
            self.B.svc.on_app(self.A.id, forged)
            self.assertFalse(self.info(self.B)['ssh_remote'])
        self.B.svc.on_app(self.A.id, {**packet, 'epoch': 10})
        self.assertFalse(self.info(self.B)['ssh_remote'])
        await self.pump()
        await self.toggle(self.B)
        self.assertTrue(self.scope(self.A))
        self.A.svc.same_owner.consent(self.B.id, False)
        await self.pump()
        self.assertIsNone(self.scope(self.B))
        await self.activate()
        self.B.svc.on_app(self.A.id, packet)
        self.assertFalse(self.info(self.B)['ssh_remote'])
        self.assertFalse(self.info(self.B)['ssh_local'])
        self.assertFalse((await self.write(self.A, 'air', self.signed(self.A, 'air', target)))['ok'])

    async def test_revoked_signer_and_stop(self):
        await self.activate()
        await self.toggle(self.A)
        await self.toggle(self.B)
        self.A.h.estop['on'] = True
        self.assertIsNone(self.scope(self.A))
        self.A.h.estop['on'] = False
        self.assertTrue(self.scope(self.A))
        ph, _ = self.A.phones['air']
        removed, _ = await self.A.h.revoke(ph.did)
        self.assertTrue(removed)
        self.assertIsNone(self.scope(self.A))
        await self.pump()
        self.assertIsNone(self.scope(self.B))

    async def test_retry_lost_opt_in_and_ack(self):
        await self.activate()
        a, b = self.A, self.B
        owner = a.svc.same_owner
        target = self.consent_target(a)
        self.assertTrue((await self.write(a, 'air', self.signed(a, 'air', target)))['ok'])
        await self.pump(drop=lambda src, obj: obj.get('t') == 'ssh_consent')
        self.assertFalse(self.info(b)['ssh_remote'])
        for lost in ('ssh_consent_ack', None, None):
            owner.ssh_sent.clear()
            owner.retry_at = 0
            await owner.retry()
            await self.pump(drop=lambda src, obj: obj.get('t') == lost)
            self.assertTrue(self.info(b)['ssh_remote'])
        # Initial consent, retry for lost consent, retry for lost ack. Then quiet.
        self.assertEqual(len(a.svc.net.of('ssh_consent')), 3)
