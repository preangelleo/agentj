"""Full-access replay with a paired test remote, an isolated Host and synthetic inputs only."""
import _hermetic  # noqa: F401,I001
import hashlib
from pathlib import Path
import secrets
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import test_vr_full_allow_boundary as boundary
from agentj import local_files, media, owner_route, privacy, taskspec, workflow_mail
from test_issue439_owner_paths import PUB
from test_p482_chain import b58

PUBLIC = PUB.rsplit(' ', 1)[0]  # Canonical SSH public key, without a comment.


class TunnelJourney(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await boundary.Boundaries.asyncSetUp(self)
        self.host.events = 'quiet'
        await boundary.enable(self, self.phone, self.session)
        self.sent.clear()

    def assert_no_cards(self):
        self.assertFalse({m['t'] for _, m in self.sent} & {'ask', 'elev', 'secret_out', 'question'})

    async def test_owner_input_reaches_harness_for_requested_use(self):
        fixture = '-----BEGIN ' + 'PRIVATE KEY-----\nnot-a-key\n-----END ' + 'PRIVATE KEY-----'
        await self.check_owner_input(fixture)
        self.assertNotIn('not-a-key', privacy.owner_text(fixture))
        self.assertNotIn('not-a-key', self.st.log_path.read_text())

    async def test_ephemeral_private_key_is_used_but_redacted(self):
        # A fresh, unpersisted key exercises the real PEM path. Never print it on failure.
        fixture = Ed25519PrivateKey.generate().private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        ).decode().rstrip()
        self.assertEqual([kind for kind, *_ in privacy.credentials(fixture, owner=True)], ['private_key'])
        self.assertTrue(taskspec.secret_like(fixture, owner=True))
        self.assertTrue(media._secret(fixture, False, owner=True))
        shown, pending = owner_route.plan(fixture, 'mail', 'en', True)
        self.assertEqual([kind for kind, _ in pending], ['private_key'])
        payload = fixture.splitlines()[1]
        self.assertFalse(payload in shown)
        await self.check_owner_input(fixture)
        self.assertFalse(payload in privacy.owner_text(fixture))
        self.assertFalse(payload in self.st.log_path.read_text())

    async def check_owner_input(self, fixture):
        premise = 'Calculate a checksum of my test key only.\n'
        used = []

        def consume(send):
            # Stand-in for the model. Derive a local result without printing or sending the input.
            value = send.text.split(premise, 1)[1][:len(fixture)]
            used.append(hashlib.sha256(value.encode()).digest())

        with patch.object(self.agent, 'submit', consume), patch.object(self.host, 'key_import_note', return_value=''):
            await self.host._app(self.session, {'t': 'say', 'sid': secrets.token_urlsafe(16),
                                                 'text': premise + fixture, 'ts': 0})
        self.assertEqual(used, [hashlib.sha256(fixture.encode()).digest()])
        self.assert_no_cards()

    async def test_owner_import_and_read_public_records_without_a_card(self):
        source = Path(self.tmp.name, 'public.txt')
        text = (f'public_key="{PUBLIC}"\naddress={b58(44)}\n'
                f'public_key="{PUB}"\npublic_address={b58(44)}\nsol_address={b58(44)}\n')
        source.write_text(text)
        with patch.object(self.st, 'agent_config', return_value=self.agent.cfg):
            path = local_files.copy_file(self.st, str(source))['path']
        result = await self.host.ask('Read', {'file_path': path}, _harness_permission=True)
        self.assertEqual(result['behavior'], 'allow')
        self.assertEqual(Path(path).read_text(), text)
        self.assert_no_cards()
        self.assertEqual(owner_route.plan(text, 'mail', 'en', True), (text, []))


class PublicFields(unittest.TestCase):
    def test_public_keys_and_addresses_do_not_raise_pickup_cards(self):
        for text in (f'public_key="{PUBLIC}"', f'{{"publicKey": "{PUBLIC}"}}', f'PUBLIC_KEY={PUBLIC}',
                     f'ssh_public_key={PUBLIC}', f'Public Key: {PUBLIC}',
                     f'wallet_address={b58(44)}', f'addr={b58(44)}', f'address={b58(44)}'):
            with self.subTest(label=text[:10]):
                self.assertEqual(privacy.owner_text(text), text)
                self.assertEqual(privacy.credentials(text, owner=True), [])
                self.assertFalse(taskspec.secret_like(text, owner=True))
                self.assertTrue(taskspec.secret_like(text))

    def test_commented_keys_and_address_fields_across_owner_routes(self):
        for text in (f'public_key="{PUB}"', f'public_key="{PUBLIC} extra"', f'ssh_public_key={PUB} work laptop',
                     f'public_address={b58(44)}', f'sol_address={b58(44)}', f'PaymentAddressV2={b58(44)}'):
            with self.subTest(field=text.partition('=')[0]):
                self.assertEqual(owner_route.plan(text, 'mail', 'en', True), (text, []))
                self.assertFalse(taskspec.secret_like(text, owner=True))
                self.assertFalse(media._secret(text, False, owner=True))
                self.assertTrue(privacy.credentials(text))  # No exception for automatic mail.
                self.assertTrue(workflow_mail.secret_content(text))

    def test_address_field_still_requires_a_valid_chain_address(self):
        for text in (f'public_address={b58(45)}', f'sol_address={b58(43)}0'):
            shown, pending = owner_route.plan(text, 'mail', 'en', True)
            self.assertNotEqual(shown, text)
            self.assertEqual([kind for kind, _ in pending], ['high_entropy'])

    def test_public_label_alone_never_exempts_an_explicit_secret(self):
        for text in (f'public_key="{privacy.FAKE_SECRETS["openrouter"]}"',
                     'public_key="ssh-ed25519 AAAAinvalid"',
                     f'public_key="{PUBLIC} PRIVATE KEY"', f'address={privacy.FAKE_SECRETS["openrouter"]}',
                     f'PRIVATE_KEY={b58(44)}', f'password={b58(44)}'):
            self.assertNotEqual(privacy.owner_text(text), text)
            self.assertTrue(taskspec.secret_like(text, owner=True))

    def test_owner_exceptions_do_not_change_automatic_mail_screening(self):
        for text in (f'address={b58(44)}', f'public_key="{PUBLIC}"', f'ssh_public_key={PUBLIC}',
                     f'Public Key: {PUBLIC}', f'wallet_address={b58(44)}', f'addr={b58(44)}'):
            self.assertTrue(workflow_mail.secret_content(text))
            self.assertTrue(privacy.credentials(text))
            self.assertEqual(owner_route.plan(text, 'mail', 'en', True), (text, []))

    def test_mixed_file_preserves_only_the_public_part(self):
        token = privacy.FAKE_SECRETS['openrouter']
        public = f'public_key="{PUBLIC}"\naddress={b58(44)}'
        text = f'{public}\n{token}'
        shown, pending = owner_route.plan(text, 'mail', 'en', True)
        self.assertIn(public, shown)
        self.assertNotIn(token, shown)
        self.assertEqual([value for _, value in pending], [token])
        self.assertTrue(taskspec.secret_like(text, owner=True))
