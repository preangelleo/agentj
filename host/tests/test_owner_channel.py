"""Two isolated host states, real controls/assertions, synthetic files and keys only."""
import _hermetic  # noqa: F401
import argparse
import asyncio
import hashlib
import io
import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from agentj import application_ingress, media, owner_files, owner_ssh, peer_guard, peer_service, private_cipher, wire
from test_ssh_consent import ConsentHosts
from test_owner_ssh import public


class FakeRelay:
    """Only the opener is replaced. Verify GET signatures and live host authorization."""
    def __init__(self, *sides):
        self.hosts = {x.h.channel: x.h for x in sides}
        self.loop = asyncio.get_running_loop()
        self.chunks = {}
        self.seen = []
        self.corrupt = False

    def open(self, req, timeout):
        path = urlsplit(req.full_url).path
        _, _, _, seat, offer, *rest = path.split('/')
        headers = {k.lower().removeprefix('x-aj-file-'): v for k, v in req.header_items()}
        host = self.hosts[seat]
        body = req.data or b''
        self.seen.append((path, body))
        get = req.get_method() == 'GET'
        last = headers['transfer'] if get else hashlib.sha256(body).hexdigest()
        domain = 'get' if get else 'host'
        data = '\n'.join([f'agentj-file-{domain}-v1', req.get_method(), path, headers['time'], headers['nonce'], last])
        sk = wire.unb64u(headers['key'])
        Ed25519PublicKey.from_public_bytes(sk).verify(wire.unb64u(headers['signature']), data.encode())
        out = b''
        if get:
            assert self.claim == dict(transfer=last, device_pk=headers['key'])
            challenge = dict(offer=offer, transfer=last, index=int(rest[-1]), device_pk=headers['key'],
                             t='file_authorize', rid=wire.b64u(os.urandom(16)))
            async def check():
                answers = []
                async def send(value):
                    answers.append(json.loads(value))
                host.ws = SimpleNamespace(send=send)
                await host.private_files.direct.relay_message(host.ws, json.dumps(challenge))
                return answers[0]['ok']
            assert asyncio.run_coroutine_threadsafe(check(), self.loop).result(2)
            out = self.chunks[path]
            if self.corrupt:
                out = out[:-1] + bytes([out[-1] ^ 1])
        else:
            assert host.st._ed_pub(host.sk) == sk
            if rest and rest[0] == 'chunk':
                self.chunks[path] = body
            if rest == ['claim']:
                self.claim = json.loads(body)
        response = io.BytesIO(out)
        response.status = 200
        return response


class Transfers(ConsentHosts):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.relay = FakeRelay(self.A, self.B)
        for side in (self.A, self.B):
            side.work = Path(self.tmp.name, side.name + '-work')
            side.work.mkdir()
            side.h.agent_cfg = dict(dir=str(side.work))
            side.h.agent = SimpleNamespace(submit=Mock())
        self.home = Path(self.tmp.name, 'recipient')
        self.home.mkdir()
        self.auth = self.home / '.ssh' / 'authorized_keys'
        self.pub = public(Ed25519PrivateKey.generate())
        self.account = patch.object(owner_ssh, '_account', return_value=('tester', self.home))
        self.account.start()
        self.addCleanup(self.account.stop)

    async def transmit(self, src, **params):
        dst = self.other(src)
        req = dict(t='send-file' if 'path' in params else 'ssh-key', friend=dst.id, **params)
        async def send():
            with application_ingress._enter(src.h, None, req, lambda: True, 'terminal'):
                return await src.svc.owner_channel.send(req)
        with patch('urllib.request.build_opener', return_value=self.relay):
            task = asyncio.create_task(send())
            async with asyncio.timeout(6):
                while not task.done():
                    await self.pump()
                return await task

    async def test_file_round_trip(self):
        await self.activate()
        source = self.A.work / '安装包.bin'
        data = b'fixture content' + os.urandom(private_cipher.CHUNK * 2)
        source.write_bytes(data)
        for src in (self.A, self.B):
            result = await self.transmit(src, path=str(source))
            self.assertTrue(result['ok'], result)
            self.assertEqual(result['sha256'], hashlib.sha256(data).hexdigest())
            dst = self.other(src)
            source = dst.work / result['path']
            self.assertEqual(source.read_bytes(), data)
            self.assertEqual(source.stat().st_mode & 0o777, 0o600)
            self.assertTrue(result['notified'])
            notice = dst.h.agent.submit.call_args.args[0]
            self.assertIn(source.parent.name, notice.text)
            self.assertNotIn(source.name, notice.text)
            self.assertNotIn('pmsg', [obj['t'] for _, obj in src.svc.net.sent])
        self.assertEqual(len(self.relay.chunks), 6)
        for path, payload in self.relay.seen:
            self.assertNotIn(b'fixture content', payload)
            self.assertNotIn(source.name.encode(), payload)
            self.assertNotIn(source.name, path)

    async def test_corruption_and_paths(self):
        await self.activate()
        file = self.A.work / 'demo.bin'
        file.write_bytes(os.urandom(4096))
        self.relay.corrupt = True
        self.assertFalse((await self.transmit(self.A, path=str(file)))['ok'])
        self.assertFalse(any((self.B.work / 'inbox').rglob('*')))
        link = self.A.work / 'link'
        link.symlink_to(file)
        for bad in (link, self.B.work, self.A.work / '.env'):
            with self.assertRaises((ValueError, media.Gone)):
                owner_files.inspect(self.A.h, str(bad))
        for bad in ('AGENTS.md', 'Claude.md', '../key', '.ssh', '/tmp/key', 'a\ncmd', 'a\\b', 'file.pem'):
            with self.assertRaises(ValueError):
                owner_files.filename(bad)
        with file.open('wb') as f:
            f.truncate(private_cipher.MAX_BYTES+1)
        self.assertFalse((await self.transmit(self.A, path=str(file)))['ok'])
        file.write_bytes(b'-----BEGIN ' + b'OPENSSH PRIVATE KEY-----')
        self.assertFalse((await self.transmit(self.A, path=str(file)))['ok'])

    async def test_bilateral_install_and_local_revoke(self):
        self.assertFalse((await self.transmit(self.A, public=self.pub))['ok'])
        self.assertFalse((await self.transmit(self.A, path='x'))['ok'])
        await self.activate()
        self.assertFalse((await self.transmit(self.A, public=self.pub))['ok'])
        await self.toggle(self.A)
        self.assertFalse((await self.transmit(self.A, public=self.pub))['ok'])
        await self.toggle(self.B)
        self.assertFalse((await self.transmit(self.A, public='-----BEGIN ' + 'PRIVATE KEY-----'))['ok'])
        self.assertFalse(self.auth.exists())
        self.assertFalse(peer_guard.outbound(self.pub, None).ok)
        result = await self.transmit(self.A, public=self.pub, user='tester')
        self.assertTrue(result['ok'], result)
        self.assertEqual(result['fingerprint'], owner_ssh.fingerprint(self.pub))
        self.assertTrue(result['hostname'])
        self.assertIn(self.A.id, self.auth.read_text())
        self.assertFalse((await self.transmit(self.A, public=self.pub))['installed'])
        self.assertEqual(len(self.auth.read_text().splitlines()), 1)
        sent = self.A.svc.net.of('own_send')[-1][1]
        self.assertFalse(self.A.svc.outbound_allowed(self.B.id, sent))
        self.assertTrue(owner_ssh.revoke(result['fingerprint'])['revoked'])
        self.B.svc.on_app(self.A.id, sent)
        await self.pump()
        self.assertEqual(self.auth.read_bytes(), b'')
        await self.toggle(self.B)
        self.assertFalse((await self.transmit(self.A, public=self.pub))['ok'])
        self.assertFalse(any(t.get('t') == 'pmsg' for _, t in self.A.svc.net.sent))

    async def test_missing_ingress_and_cli(self):
        await self.activate()
        parser = argparse.ArgumentParser()
        peer_service.add_parser(parser.add_subparsers())
        req = peer_service._req(parser.parse_args(['friends', 'send-file', self.B.id, 'file.bin']))
        self.assertEqual((await self.A.svc.owner_channel.send(req))['why'], 'source_refused')
        path = self.A.work / 'test.pub'
        path.write_text(self.pub + ' comment')
        req = peer_service._req(parser.parse_args(['friends', 'ssh-key', 'give', self.B.id, '--pubkey', str(path)]))
        self.assertTrue(req['public'] == self.pub)
        self.assertEqual(req['friend'], self.B.id)

    async def test_protected_files_and_caller(self):
        await self.activate()
        file = self.A.work / 'data.bin'
        file.write_bytes(b'short')
        rec = owner_files.inspect(self.A.h, str(file))
        with patch('agentj.uv_list.credential_paths', return_value=[str(file)]):
            self.assertFalse(owner_files.transferable(self.A.h, rec))
            self.assertFalse((await self.transmit(self.A, path=str(file)))['ok'])
        with patch('agentj.uv_list.credential_paths', side_effect=OSError):
            self.assertFalse(owner_files.transferable(self.A.h, rec))
        with patch.object(media.taskspec, 'secret_like', return_value=True):
            self.assertFalse((await self.transmit(self.A, path=str(file)))['ok'])
        value = os.urandom(18).hex()
        file.write_bytes(b'ordinary\x00' + value.encode())
        with patch.object(peer_guard.SecretIndex, 'build', return_value=peer_guard.SecretIndex([value])):
            self.assertFalse((await self.transmit(self.A, path=str(file)))['ok'])
        req = dict(t='send-file', friend=self.B.id, path=str(file))
        for origin in ['native', 'owner_local', 'task_local']:
            with application_ingress._enter(self.A.h, None, req, lambda: True, origin):
                self.assertEqual((await self.A.svc.owner_channel.send(req))['why'], 'source_refused')
        self.assertFalse(self.A.svc.net.of('own_begin'))

    async def test_protected_during_upload_withholds_key(self):
        await self.activate()
        file = self.A.work / 'package.bin'
        file.write_bytes(b'temporary payload')
        # The credential registry changes as soon as the relay has ciphertext.
        def registered(host):
            return [str(file)] if self.relay.chunks else []
        with patch('agentj.uv_list.credential_paths', side_effect=registered):
            result = await self.transmit(self.A, path=str(file))
        self.assertFalse(result['ok'])
        self.assertTrue(self.relay.chunks)
        self.assertFalse(self.A.svc.net.of('own_send'))
        self.assertFalse(self.A.svc.owner_channel.uploads)
        self.assertFalse((self.B.work / 'inbox').exists())
