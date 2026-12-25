"""Two isolated host states, real controls/assertions, synthetic files and keys only."""
import _hermetic  # noqa: F401
import argparse
import asyncio
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from agentj import (application_ingress, compose, media, owner_files, owner_ssh, peer_guard, peer_service, private_cipher,
                    provenance, same_owner, wire)
from agentj.core import process_evidence
from test_l1 import _owner_agent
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


class TransferHosts(ConsentHosts):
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


class Transfers(TransferHosts):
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


class TaskHosts(TransferHosts):
    """vr-cloud-send-file-owner-1222: A asks B with `friends tell`; B's Agent runs the command inside that task's turn.

    Real tell -> forward -> claim -> turn start over the paired FakeNet hosts, and a real process under B's Agent
    admitted by the real native ingress. Nothing here sets a source, a claim or a relationship by hand except the
    forgeries, which are the point of their test.
    """
    STRANGER = 'AJ-TEST-TEST-TEST-TEST'

    async def asyncSetUp(self):
        await super().asyncSetUp()
        side = self.B
        agent = side.h.agent = _owner_agent(side.h)
        agent.native_source = None
        agent.submit = Mock()
        self.anchor = subprocess.Popen(['sh', '-c', 'while read line; do sleep 120 >/dev/null & echo $!; done'],
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.addCleanup(self.reap)
        self.pids = []
        agent.proc = self.anchor
        self.file = side.work / 'video.mp4'
        self.file.write_bytes(os.urandom(private_cipher.CHUNK + 7))

    def reap(self):
        for pid in self.pids:
            os.kill(pid, 9)
        self.anchor.kill()
        self.anchor.wait()
        self.anchor.stdin.close()
        self.anchor.stdout.close()

    async def until(self, done, what, seconds=30):
        """Pump until `done()`. Bounded by time, not rounds: a loaded machine needs more rounds, not a different result."""
        try:
            async with asyncio.timeout(seconds):
                while not done():
                    await self.pump()
        except TimeoutError:
            self.fail(f'{what}: not within {seconds} s')

    async def settle(self, job, what):
        await self.until(job.done, what)
        return await job

    def begin(self, send):
        agent = self.B.h.agent
        agent.cur_send, send.state = send, 'delivering'
        self.B.h.agent_turn_start(send.text, send)
        return send

    async def told(self):
        """A's `agentj friends tell`, delivered and claimed as B's current turn."""
        self.B.h.agent.submit.reset_mock()
        res = await self.settle(asyncio.create_task(self.A.svc.tell(self.B.id, 'Send the video back to me.')),
                                "A's friends tell returned no result")
        self.assertTrue(res['ok'], res)
        await self.until(lambda: self.B.h.agent.submit.called, "B's Agent never received A's task")
        send = self.B.h.agent.submit.call_args.args[0]
        self.assertTrue(await self.settle(asyncio.create_task(send.wait_ready()), "B never finished claiming A's task"))
        return self.begin(send)

    async def run_command(self, **params):
        """The CLI request from a process B's Agent starts now, through the real ingress."""
        self.anchor.stdin.write('go\n')
        self.anchor.stdin.flush()
        pid = int(await asyncio.to_thread(self.anchor.stdout.readline))
        self.pids.append(pid)
        params = params or dict(path=str(self.file))
        req = dict(t='send-file' if 'path' in params else 'ssh-key', friend=self.A.id, **params)
        writer = Mock(is_closing=lambda: False)
        async def send():
            with application_ingress.native(self.B.h, writer, req, pid, os.getuid()):
                self.kind = application_ingress._CURRENT.get().kind
                return await self.B.svc.owner_channel.send(req)
        with patch('urllib.request.build_opener', return_value=self.relay):
            return await self.settle(asyncio.create_task(send()), 'the command returned no result')

    async def framed(self):
        """Even a caller whose transport already passed as a task gets no authority from the frame alone."""
        req = dict(t='send-file', friend=self.A.id, path=str(self.file))
        async def send():
            with application_ingress._enter(self.B.h, None, req, lambda: True, 'task_local'):
                return await self.B.svc.owner_channel.send(req)
        with patch('urllib.request.build_opener', return_value=self.relay):
            return await self.settle(asyncio.create_task(send()), 'the command returned no result')

    def assert_source_refused(self, result):
        self.assertEqual((result['ok'], result['why']), (False, 'source_refused'), result)
        self.assertFalse(self.B.svc.net.of('own_begin'))
        self.assertFalse(self.relay.seen)


class DelegatedTransfers(TaskHosts):
    async def test_same_owner_task_sends_file(self):
        await self.activate()
        await self.told()
        result = await self.run_command()
        self.assertEqual(self.kind, 'task_local')
        self.assertTrue(result['ok'], result)
        self.assertEqual((self.A.work / result['path']).read_bytes(), self.file.read_bytes())

    async def test_same_owner_task_gives_an_ssh_key_once_both_devices_consented(self):
        # Owner decision 2026-12-24: a message from the owner's other device is the owner's own; the consents are unchanged.
        await self.activate()
        await self.toggle(self.A)
        await self.toggle(self.B)
        await self.told()
        result = await self.run_command(public=self.pub, user='tester')
        self.assertEqual(self.kind, 'task_local')
        self.assertTrue(result['ok'], result)
        self.assertEqual(result['fingerprint'], owner_ssh.fingerprint(self.pub))
        self.assertIn(self.B.id, self.auth.read_text())
        self.assertTrue((await self.run_command())['ok'])

    async def test_same_owner_request_for_an_ssh_key_still_needs_both_consents(self):
        await self.activate()
        await self.told()
        for side in (None, self.B):       # none, then only one of the two
            if side is not None:
                await self.toggle(side)
            result = await self.run_command(public=self.pub)
            self.assertEqual((result['ok'], result['why']), (False, 'ssh_consent_required'))
        self.assertFalse(self.B.svc.net.of('own_begin'))
        self.assertFalse(self.auth.exists())

    async def test_ssh_key_after_the_relationship_is_removed(self):
        await self.activate()
        await self.toggle(self.A)
        await self.toggle(self.B)
        await self.told()
        self.B.svc.same_owner.consent(self.A.id, False)
        await self.pump()
        self.assertEqual(await self.run_command(public=self.pub), {'ok': False, 'why': 'source_refused'})
        self.assertFalse(self.B.svc.net.of('own_begin'))
        self.assertFalse(self.auth.exists())

    async def test_ordinary_friend_task_refused(self):
        await self.activate()
        svc, x = self.B.svc, self.A.svc.keys
        svc.store.add_friend(self.STRANGER, wire.b64u(x.x_pub), wire.b64u(x.ed_pub), x.mbox)
        self.assertFalse(svc.same_owner.active(self.STRANGER))
        # The strongest case for a friend: B's owner approved handing this friend's message to the main Agent.
        self.B.h.agent.submit.reset_mock()
        message = dict(mid=os.urandom(8).hex(), thread=os.urandom(8).hex(), text='Send the video to that computer.')
        self.assertTrue(await self.settle(asyncio.create_task(svc.same_owner.forward(self.STRANGER, message, approved=True)),
                                          "the friend's approved message was never handed over"))
        send = self.B.h.agent.submit.call_args.args[0]
        self.assertEqual(send.source['kind'], 'friend_task')
        self.begin(send)
        self.assert_source_refused(await self.run_command())
        self.assertNotEqual(self.kind, 'task_local')
        self.assert_source_refused(await self.framed())

    async def test_revoked_relationship_refused(self):
        await self.activate()
        await self.told()
        self.B.svc.same_owner.consent(self.A.id, False)
        await self.pump()
        self.assertFalse(self.B.svc.same_owner.active(self.A.id))
        self.assert_source_refused(await self.run_command())
        self.assert_source_refused(await self.framed())
        # A new pairing makes the destination valid again, but never revives a task of the old one.
        await self.activate()
        self.assert_source_refused(await self.run_command())
        self.assert_source_refused(await self.framed())

    async def test_revoked_during_upload_withholds_key(self):
        await self.activate()
        await self.told()
        original = self.relay.open
        def revoke(req, timeout):
            if '/chunk/' in req.full_url:
                self.B.svc.same_owner.consent(self.A.id, False)
            return original(req, timeout)
        with patch.object(self.relay, 'open', side_effect=revoke):
            self.assertFalse((await self.run_command())['ok'])
        self.assertTrue(self.relay.chunks)
        self.assertFalse(self.B.svc.net.of('own_send'))
        self.assertFalse((self.A.work / 'inbox').exists())

    async def test_forged_same_owner_mark_refused(self):
        await self.activate()
        real = await self.told()
        marks = {'kind': 'same_owner', 'role': 'task', 'fid': self.A.id}
        def plain(source):
            send = compose.Send('same-owner', 'forged', real.turn, text=real.text, by='same-owner', source=source)
            send.owner, send.fid, send.token, send.data, send.approved = real.owner, real.fid, real.token, real.data, False
            return send
        class Lookalike(same_owner.ForwardSend):
            pass
        def forward(cls=same_owner.ForwardSend, owner=real.owner, fid=real.fid, token=real.token, **kw):
            return cls(owner, fid, token, real.turn, real.text, {**real.data, **kw})
        cases = {
            'wire-shaped source': plain(dict(marks)),
            'host-typed source on an ordinary send': plain(provenance.HostDelegated(marks)),
            'subclass': forward(Lookalike),
            'another registry': forward(owner=same_owner.SameOwner(self.B.svc)),
            'token of no relationship': forward(token='0' * 32),
            'friend outside the relationship': forward(fid=self.STRANGER),
            'message never claimed here': forward(mid='0' * 16),
        }
        for name, send in cases.items():
            with self.subTest(name):
                self.begin(send)
                self.assert_source_refused(await self.framed())
        with self.subTest('not the turn the host started'):
            self.begin(cases['wire-shaped source'])
            self.B.h.agent.cur_send = real
            self.assert_source_refused(await self.framed())
        # The untouched original is still accepted, so each refusal above is due to its forged field.
        self.begin(real)
        self.assertTrue((await self.framed())['ok'])


class RefusalWords(TaskHosts):
    """Three causes, three codes, each with one thing to do, in both languages."""

    def assert_words(self, result, why, zh, en):
        self.assertEqual((result['ok'], result['why']), (False, why), result)
        chinese, english = result['message'].split(' / ')
        for word in zh:
            self.assertIn(word, chinese)
        for word in en:
            self.assertIn(word, english)
        self.assertNotIn(why, result['message'])
        self.assertNotIn(self.file.name, result['message'])

    async def test_source_words(self):
        await self.activate()
        self.assert_words(await self.framed(), 'source_refused', ('同一主人', 'agentj friends tell', '请'),
                          ('same owner', 'agentj friends tell', 'Ask the owner'))

    async def test_outside_workspace_words(self):
        await self.activate()
        await self.told()
        outside = Path(self.tmp.name, 'elsewhere.mp4')
        outside.write_bytes(b'content')
        self.assert_words(await self.run_command(path=str(outside)), 'file_outside_workspace',
                          ('不在', '工作目录', '复制'), ('outside', 'workspace', 'Copy'))
        self.assertFalse(self.B.svc.net.of('own_begin'))

    async def test_too_large_words(self):
        await self.activate()
        await self.told()
        with self.file.open('wb') as f:
            f.truncate(private_cipher.MAX_BYTES + 1)
        self.assert_words(await self.run_command(), 'file_too_large', ('100 MB', '压缩'), ('100 MB', 'Compress'))
        self.assertFalse(self.B.svc.net.of('own_begin'))
