"""Same-owner client for the existing private-file relay. No peer-supplied URLs."""
import asyncio
import contextlib
import hashlib
import math
import os
import re
import secrets
import stat
import time
import urllib.error
import urllib.request

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from . import media, peer_guard, private_cipher as cipher, private_http, uv_list, wire


def workspace(host):
    root = (host.agent_cfg or {}).get('dir')
    if not root or not os.path.isabs(root) or os.path.realpath(root) != os.path.normpath(root):
        raise ValueError('workspace')
    return os.path.normpath(root)


def filename(name):
    if (not isinstance(name, str) or not re.fullmatch(r'[\w-][\w. ()-]{0,127}', name)
            or len(name.encode()) > 200 or media._denied([name])
            or name.casefold() in {'agents.md', 'claude.md', 'claude.local.md', 'gemini.md'}):
        raise ValueError('name')
    return name


def transferable(host, rec):
    path = os.path.join(rec['root'], *rec['parts'])
    try:
        for protected in uv_list.credential_paths(host):
            if os.path.realpath(protected) == path:
                return False
            try:
                st = os.stat(protected)
            except FileNotFoundError:
                continue
            if (st.st_dev, st.st_ino) == (rec['dev'], rec['ino']):
                return False
    except Exception:
        return False
    return True


def _private(host, path, below):
    return (any(p.startswith('.') for p in below) or media._denied(below)
            or media._inside(path, os.path.realpath(host.st.root)) or media._inside(path, media.PACKAGE))


def _below(path, root):
    return [p for p in os.path.relpath(path, root).split(os.sep) if p != os.pardir]


def inspect(host, path):
    root = workspace(host)
    if not isinstance(path, str) or not os.path.isabs(path) or path != os.path.normpath(path):
        raise ValueError('path')
    parts = os.path.relpath(path, root).split(os.sep)
    below = _below(path, root)
    if _private(host, path, below):
        raise ValueError('private')
    if below != parts:
        raise ValueError('outside')      # after 'private': never advise copying a protected file into the workspace
    name = filename(parts[-1])
    try:
        fd = media.open_rel(root, parts)
    except media.Gone:                   # a link is never followed; only say why when its file is outside, by the same rules
        real = os.path.realpath(path)
        if media._inside(real, root) or not os.path.isfile(real):
            raise
        raise ValueError('private' if _private(host, real, _below(real, root)) else 'link_outside') from None
    try:
        s = os.fstat(fd)
        if (not stat.S_ISREG(s.st_mode) or s.st_nlink != 1 or s.st_uid != os.getuid()
                or s.st_size <= 0):
            raise ValueError('size_or_type')
        if s.st_size > cipher.MAX_BYTES:
            raise ValueError('too_large')
        rec = dict(root=root, parts=parts, name=name, dev=s.st_dev, ino=s.st_ino, mtime=s.st_mtime_ns,
                   ctime=s.st_ctime_ns, bytes=s.st_size)
        from .private_direct import unchanged
        if not transferable(host, rec):
            raise ValueError('use_secret')
        index = peer_guard.SecretIndex.build(workdir=root, fragment_size=8)
        index.require_complete()
        extra = host.peers.store.never_tell_extra
        digest = hashlib.sha256()
        tail = b''
        for offset in range(0, s.st_size, media.SCAN_SLICE):
            chunk = os.pread(fd, min(media.SCAN_SLICE, s.st_size-offset), offset)
            digest.update(chunk)
            piece = tail + chunk
            if re.search(rb'-----BEGIN [^-\r\n]*PRIVATE KEY-----', piece):
                raise ValueError('use_secret')
            # Scan text even in a NUL-delimited record. Do not apply text entropy
            # heuristics to compressed binary packages.
            try:
                text = piece.decode('utf8')
            except UnicodeDecodeError:
                text = piece.decode('utf8', 'replace') if b'\0' not in piece else ''
            if text and (media.taskspec.secret_like(text) or not peer_guard.outbound(text, index, extra).ok):
                raise ValueError('use_secret')
            tail = piece[-media.SCAN_OVERLAP:]
        if not unchanged(rec, fd):
            raise ValueError('changed')
        return dict(rec, sha256=digest.hexdigest())
    finally:
        os.close(fd)


def read_chunk(relay, signer, path, transfer, length):
    for attempt in range(3):
        stamp, nonce = str(int(time.time())), wire.b64u(secrets.token_bytes(16))
        message = f'agentj-file-get-v1\nGET\n{path}\n{stamp}\n{nonce}\n{transfer}'
        headers = {'X-AJ-File-Key': wire.b64u(signer.public_key().public_bytes_raw()),
                   'X-AJ-File-Signature': wire.b64u(signer.sign(message.encode())),
                   'X-AJ-File-Time': stamp, 'X-AJ-File-Nonce': nonce, 'X-AJ-File-Transfer': transfer}
        try:
            req = urllib.request.Request(relay.origin + path, headers=headers)
            with relay.opener.open(req, timeout=15) as response:
                data = response.read(length+1)
                if response.status != 200 or len(data) != length:
                    raise ValueError('chunk')
                return data
        except urllib.error.HTTPError as e:
            e.close()
            if e.code == 429:
                return None
            if e.code not in (500, 502, 503, 504):
                raise ValueError('refused') from None
        except OSError:
            pass
        time.sleep(.15 * (attempt+1))
    raise ValueError('unavailable')


@contextlib.contextmanager
def destination(root, name):
    # Pin each directory, never follow a link or replace an existing file.
    with contextlib.ExitStack() as stack:
        def directory(path, parent=None):
            fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
            stack.callback(os.close, fd)
            s = os.fstat(fd)
            if s.st_uid != os.getuid() or s.st_mode & 0o022:
                raise ValueError('unsafe_directory')
            return fd
        work = directory(root)
        with contextlib.suppress(FileExistsError):
            os.mkdir('inbox', 0o700, dir_fd=work)
        inbox = directory('inbox', work)
        tag = secrets.token_hex(12)
        os.mkdir(tag, 0o700, dir_fd=inbox)
        try:
            out = directory(tag, inbox)
            fd = os.open('.part', os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=out)
            try:
                with os.fdopen(fd, 'wb') as stream:
                    yield stream, tag
                    stream.flush()
                    os.fsync(fd)
                os.link('.part', name, src_dir_fd=out, dst_dir_fd=out, follow_symlinks=False)
            finally:
                os.unlink('.part', dir_fd=out)
        except BaseException:
            with contextlib.suppress(OSError):
                os.rmdir(tag, dir_fd=inbox)
            raise


async def receive(host, signer, msg, material, live):
    root = workspace(host)
    seat, offer, transfer, size = msg['seat'], msg['offer'], msg['transfer'], msg['size']
    if (not wire.is_id22(seat) or type(size) is not int or not 0 < size <= cipher.MAX_BYTES
            or len(material) != 40):
        raise ValueError('shape')
    relay = private_http.RelayFiles(host)
    decryptor, prefix = AESGCM(bytes(material[:32])), bytes(material[32:])
    digest = hashlib.sha256()
    with destination(root, filename(msg['name'])) as (stream, tag):
        for i in range(math.ceil(size / cipher.CHUNK)):
            path = f'/v1/file/{seat}/{offer}/chunk/{i}'
            expected = min(cipher.CHUNK, size-i*cipher.CHUNK) + 16
            while live():
                data = await asyncio.to_thread(read_chunk, relay, signer, path, transfer, expected)
                if data is not None:
                    break
                await asyncio.sleep(1)
            else:
                raise ValueError('expired')
            plain = decryptor.decrypt(cipher.nonce(prefix, i), data, cipher.aad(seat, offer, transfer, i, size))
            digest.update(plain)
            stream.write(plain)
        if digest.hexdigest() != msg['sha256'] or not live() or workspace(host) != root:
            raise ValueError('changed')
    return tag
