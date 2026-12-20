"""Manage only Agent J public keys. Peer authorization belongs to the caller."""
import base64
from contextlib import ExitStack, suppress
import fcntl
import hashlib
import os
from pathlib import Path
import pwd
import re
import secrets
import socket
import stat
import time

from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization as ser
from cryptography.hazmat.primitives.asymmetric import rsa

_AUTH = 'authorized_keys'
_LIMIT = 1024 * 1024
_SOURCE = r'[A-Za-z0-9_-]{1,64}'
_ROW = re.compile(rb'([^ ]+ [^ ]+) agentj:(' + _SOURCE.encode() + rb') (\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ)')


def _account(user):
    uid = os.getuid()
    if not uid or uid != os.geteuid():
        raise ValueError('ssh_user')
    try:
        entry = pwd.getpwuid(uid)
    except (KeyError, OSError):
        raise ValueError('ssh_user') from None
    if user is not None and entry.pw_name != user:
        raise ValueError('ssh_user')
    if not os.path.isabs(entry.pw_dir) or entry.pw_dir == '/':
        raise ValueError('ssh_home')
    from . import state_paths
    home = Path(state_paths.account_home())
    if os.getenv('AGENTJ_TEST') == '1' and home.resolve() == Path(entry.pw_dir).resolve():
        raise ValueError('ssh_home')
    if os.getenv('AGENTJ_TEST') != '1' and home != Path(entry.pw_dir):
        raise ValueError('ssh_home')
    return entry.pw_name, home


def validate(public: str) -> str:
    """Only one standard OpenSSH login key. Discard comments before sending."""
    if (not isinstance(public, str) or len(public) > 8192 or 'PRIVATE KEY' in public.upper()
            or re.search(r'[\x00-\x08\x0a-\x1f\x7f]', public)):
        raise ValueError('ssh_public')
    parts = public.split(maxsplit=2)
    if len(parts) < 2 or parts[0] not in ('ssh-ed25519', 'ssh-rsa', 'ecdsa-sha2-nistp256',
                                         'ecdsa-sha2-nistp384', 'ecdsa-sha2-nistp521'):
        raise ValueError('ssh_public')
    clean = ' '.join(parts[:2])
    try:
        key = ser.load_ssh_public_key(clean.encode())
        if isinstance(key, rsa.RSAPublicKey) and key.key_size < 2048:
            raise ValueError
        if key.public_bytes(ser.Encoding.OpenSSH, ser.PublicFormat.OpenSSH) != clean.encode():
            raise ValueError
    except (ValueError, TypeError, UnsupportedAlgorithm, OverflowError):
        raise ValueError('ssh_public') from None
    return clean


def fingerprint(public: str) -> str:
    blob = base64.b64decode(validate(public).split()[1], validate=True)
    return 'SHA256:' + base64.b64encode(hashlib.sha256(blob).digest()).decode().rstrip('=')


def _read(fd, limit):
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > limit:
            raise ValueError('ssh_file')
        with os.fdopen(fd, 'rb', closefd=False) as stream:
            data = stream.read(limit + 1)
        if len(data) > limit:
            raise ValueError('ssh_file')
        return info, data
    finally:
        os.close(fd)


def load_public(path: str | None) -> str:
    try:
        if path is None:
            base = _account(None)[1] / '.ssh'
            paths = [base / ('id_' + name + '.pub') for name in ('ed25519', 'ecdsa', 'rsa')]
        else:
            paths = [Path(path).expanduser()]
        for candidate in paths:
            try:
                fd = os.open(candidate, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            except FileNotFoundError:
                continue
            data = _read(fd, 8192)[1].decode()
            return validate(data.removesuffix('\r\n') if data.endswith('\r\n') else data.removesuffix('\n'))
    except (OSError, UnicodeError, RuntimeError):
        raise ValueError('ssh_public_file') from None
    raise ValueError('ssh_public_file')


def _owned(info):
    if info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise ValueError('ssh_unsafe')


def _replace(directory, old, data):
    if len(data) > _LIMIT:
        raise ValueError('ssh_file')
    tmp = '.agentj-' + secrets.token_hex(12)
    fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600, dir_fd=directory)
    try:
        with os.fdopen(fd, 'wb') as stream:
            os.fchmod(fd, 0o600)
            stream.write(data)
            stream.flush()
            os.fsync(fd)
        current = None
        with suppress(FileNotFoundError):
            current = os.stat(_AUTH, dir_fd=directory, follow_symlinks=False)
        if ((current is None) != (old is None) or old and
                (not os.path.samestat(current, old) or current.st_ctime_ns != old.st_ctime_ns)):
            raise ValueError('ssh_changed')
        os.replace(tmp, _AUTH, src_dir_fd=directory, dst_dir_fd=directory)
        os.fsync(directory)
    finally:
        with suppress(FileNotFoundError):
            os.unlink(tmp, dir_fd=directory)


def _edit(raw, result, source, public, remove):
    remaining = []
    blob = public.split()[1].encode() if public else None
    for line in raw.split(b'\n'):
        match = _ROW.fullmatch(line.rstrip(b'\r'))
        if match:
            try:
                fp = fingerprint(match[1].decode('ascii'))
            except ValueError:
                pass
            else:
                result['keys'].append(dict(fingerprint=fp, source=match[2].decode(), time=match[3].decode()))
                if fp == remove:
                    result['revoked'] = True
                    blob = match[1].split()[1]
                    continue
                if public and match[1] == public.encode():
                    public = None
                    blob = None
        remaining.append(line)
    out = b'\n'.join(remaining)
    # Never turn an existing restricted key into a new unrestricted authorization.
    if blob and any(blob.rstrip(b'=') in row and not row.lstrip().startswith(b'#') for row in remaining):
        if public:
            raise ValueError('ssh_key_unmanaged')
        result['remaining'] = True
    if public:
        when = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
        if out and not out.endswith(b'\n'):
            out += b'\n'
        out += f'{public} agentj:{source} {when}\n'.encode()
        result['installed'] = True
    return out


def _manage(user, source=None, public=None, remove=None):
    name, home = _account(user)
    host = socket.gethostname()
    if not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9._-]{0,252}', host):
        if public:
            raise ValueError('ssh_hostname')
        host = ''
    result = dict(ok=True, user=name, hostname=host, keys=[])
    if public:
        result.update(installed=False, fingerprint=fingerprint(public))
    elif remove:
        result.update(revoked=False, fingerprint=remove, remaining=False)
    with ExitStack() as stack:
        try:
            flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
            parent = os.open(home, flags)
            stack.callback(os.close, parent)
            _owned(os.fstat(parent))
            if public:
                with suppress(FileExistsError):
                    os.mkdir('.ssh', 0o700, dir_fd=parent)
            try:
                directory = os.open('.ssh', flags, dir_fd=parent)
            except FileNotFoundError:
                return result
            stack.callback(os.close, directory)
            _owned(os.fstat(directory))
            fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
            old, raw = None, b''
            try:
                fd = os.open(_AUTH, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            except FileNotFoundError:
                pass
            else:
                old, raw = _read(fd, _LIMIT)
                _owned(old)
            out = _edit(raw, result, source, public, remove)
            if public or result.get('revoked'):
                os.fchmod(directory, 0o700)
                if raw != out or (old and stat.S_IMODE(old.st_mode) != 0o600):
                    _replace(directory, old, out)
        except OSError:
            raise ValueError('ssh_file') from None
        finally:
            if public or remove:
                del result['keys']
    return result


def install(fid: str, public: str, user: str | None = None) -> dict:
    if not isinstance(fid, str) or not re.fullmatch(_SOURCE, fid):
        raise ValueError('ssh_source')
    return _manage(user, fid, validate(public))


def list_keys(user=None) -> dict:
    return _manage(user)


def revoke(fingerprint: str, user=None) -> dict:
    if not isinstance(fingerprint, str) or not re.fullmatch(r'SHA256:[A-Za-z0-9/+]{43}', fingerprint):
        raise ValueError('ssh_fingerprint')
    return _manage(user, remove=fingerprint)
