"""Local simulated SSH account. No listener, outgoing requests or persistent credentials."""
import _hermetic  # noqa: F401
import fcntl
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization as ser
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa

from agentj import owner_ssh as ssh


def public(key):
    return key.public_key().public_bytes(ser.Encoding.OpenSSH, ser.PublicFormat.OpenSSH).decode()


class SSHAccount(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.account = patch.object(ssh, '_account', return_value=('tester', self.home))
        self.account.start()
        self.addCleanup(self.account.stop)
        self.dir = self.home / '.ssh'
        self.auth = self.dir / 'authorized_keys'
        self.key = ed25519.Ed25519PrivateKey.generate()
        self.pub = public(self.key)

    def test_load_default_strip_and_reject(self):
        self.dir.mkdir()
        p = self.dir / 'id_ed25519.pub'
        p.write_text(self.pub + ' user@host\r\n')
        self.assertTrue(ssh.load_public(None) == self.pub)
        for bad in ('', self.pub + '\n' + self.pub, 'restrict ' + self.pub, self.pub + ' PRIVATE KEY',
                    'ssh-ed25519 invalid', self.pub + '\x00', 'ssh-rsa ' + self.pub.split()[1],
                    'x' * 9000, '-----BEGIN ' + 'OPENSSH PRIVATE KEY-----'):
            p.write_text(bad)
            with self.assertRaises(ValueError):
                ssh.load_public(str(p))
            with self.assertRaises(ValueError):
                ssh.install('sender', bad, None)
        with self.assertRaises(ValueError):
            ssh.install('sender\nextra', self.pub, None)
        self.assertFalse(self.auth.exists())

    def test_algorithms(self):
        for k in (ec.generate_private_key(ec.SECP256R1()), rsa.generate_private_key(65537, 2048)):
            self.assertTrue(ssh.validate(public(k)) == public(k))
        with self.assertRaises(ValueError):
            ssh.validate(public(rsa.generate_private_key(65537, 1024)))

    def test_simulated_login_and_revoke(self):
        self.assertEqual(ssh.list_keys()['keys'], [])
        self.assertFalse(self.dir.exists())
        self.dir.mkdir()
        other = ed25519.Ed25519PrivateKey.generate()
        untouched = ('# existing\n' + public(other) + ' local').encode()
        self.auth.write_bytes(untouched)
        self.auth.chmod(0o644)

        def login(key):
            nonce = os.urandom(32)
            signature = key.sign(nonce)
            for line in self.auth.read_bytes().splitlines():
                if line.startswith(b'ssh-ed25519 '):
                    try:
                        ser.load_ssh_public_key(line).verify(signature, nonce)
                        return True
                    except InvalidSignature:
                        continue
            return False

        self.assertFalse(login(self.key))
        a = ssh.install('host-a', self.pub + ' untrusted', 'tester')
        self.assertTrue(a['installed'] and a['hostname'])
        self.assertTrue(login(self.key))
        self.assertNotIn(b'untrusted', self.auth.read_bytes())
        self.assertEqual(stat.S_IMODE(self.dir.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(self.auth.stat().st_mode), 0o600)
        self.assertFalse(ssh.install('host-a', self.pub, None)['installed'])
        self.assertEqual(self.auth.read_bytes().count(self.pub.encode()), 1)
        row, = ssh.list_keys()['keys']
        self.assertEqual(row['source'], 'host-a')
        self.assertRegex(row['time'], r'^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$')
        self.assertEqual(row['fingerprint'], a['fingerprint'])
        if shutil.which('ssh-keygen'):
            result = subprocess.run(['ssh-keygen', '-l', '-f', str(self.auth)], capture_output=True,
                                    env={'HOME': str(self.home), 'PATH': os.defpath}, timeout=5)
            self.assertEqual(result.returncode, 0)
            self.assertTrue(a['fingerprint'].encode() in result.stdout)
        self.assertTrue(ssh.revoke(a['fingerprint'])['revoked'])
        self.assertFalse(login(self.key))
        self.assertTrue(login(other))
        self.assertEqual(self.auth.read_bytes(), untouched + b'\n')
        self.assertEqual(ssh.list_keys()['keys'], [])
        self.assertFalse(ssh.revoke(a['fingerprint'])['revoked'])

    def test_existing_restricted_entry_not_promoted(self):
        self.dir.mkdir()
        orig = ('command="echo safe",restrict ' + self.pub + ' manual\n').encode()
        self.auth.write_bytes(orig)
        with self.assertRaisesRegex(ValueError, 'ssh_key_unmanaged'):
            ssh.install('sender', self.pub, None)
        self.assertFalse(ssh.revoke(ssh.fingerprint(self.pub))['revoked'])
        self.assertEqual(self.auth.read_bytes(), orig)

    def test_symlink_hardlink_unsafe_mode_and_nonregular(self):
        safe = self.home / 'safe'
        safe.mkdir()
        self.dir.symlink_to(safe)
        with self.assertRaises(ValueError):
            ssh.install('sender', self.pub, None)
        self.assertFalse(list(safe.iterdir()))
        self.dir.unlink()
        self.dir.mkdir()
        path = safe / 'target'
        path.write_bytes(b'# untouched\n')
        for make in (lambda: self.auth.symlink_to(path), lambda: os.link(path, self.auth),
                     lambda: os.mkfifo(self.auth), lambda: self.auth.touch()):
            make()
            if not self.auth.is_symlink() and self.auth.stat().st_nlink == 1:
                self.auth.chmod(0o666)
            with self.assertRaises(ValueError):
                ssh.install('sender', self.pub, None)
            self.auth.unlink()
        self.assertEqual(path.read_bytes(), b'# untouched\n')

    def test_revoke_does_not_remove_independent_authorizations(self):
        fp = ssh.install('host-a', self.pub)['fingerprint']
        with self.auth.open('ab') as f:
            f.write((self.pub + ' manual\n').encode())
        result = ssh.revoke(fp)
        self.assertTrue(result['revoked'])
        self.assertTrue(result['remaining'])
        self.assertTrue(self.auth.read_bytes() == (self.pub + ' manual\n').encode())

    def test_atomic_replace_failure_retains_existing_file(self):
        self.dir.mkdir()
        self.auth.write_bytes(b'# original\n')
        with patch.object(os, 'replace', side_effect=OSError):
            with self.assertRaises(ValueError):
                ssh.install('sender', self.pub)
        self.assertEqual(self.auth.read_bytes(), b'# original\n')
        self.assertEqual(list(self.dir.iterdir()), [self.auth])

    def test_locked_directory_fails_promptly(self):
        self.dir.mkdir()
        fd = os.open(self.dir, os.O_RDONLY)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX)
        with self.assertRaises(ValueError):
            ssh.install('sender', self.pub, None)
        self.assertFalse(self.auth.exists())


class UserScope(unittest.TestCase):

    @patch('pwd.getpwuid')
    @patch('os.getuid', return_value=1001)
    @patch('os.geteuid', return_value=1001)
    def test_account_is_process_user(self, euid, uid, lookup):
        lookup.return_value.pw_name = 'tester'
        lookup.return_value.pw_dir = '/simulated/home'
        with patch('agentj.state_paths.account_home', return_value='/simulated/home'):
            with self.assertRaises(ValueError):
                ssh._account('tester')
        with tempfile.TemporaryDirectory() as home, patch('agentj.state_paths.account_home', return_value=home):
            self.assertEqual(ssh._account('tester'), ('tester', Path(home)))
        for user in ('root', 'other', '../other', '', False):
            with self.assertRaises(ValueError):
                ssh._account(user)
        euid.return_value = 0
        with self.assertRaises(ValueError):
            ssh._account(None)
        uid.return_value = 0
        with self.assertRaises(ValueError):
            ssh._account(None)
