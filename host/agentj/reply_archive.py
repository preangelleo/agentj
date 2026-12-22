"""Explicit owner reply directories -> bounded, screened ZIP snapshots in the private media store."""
import codecs
import contextlib
import hashlib
import os
import re
import stat
import secrets
import unicodedata
import zipfile

from . import danger, media, private_cipher, taskspec

MAX_ENTRIES = 4096
MAX_DEPTH = 24
_SOURCE = frozenset(('.css .scss .sass .less .jsx .tsx .mts .cjs .vue .svelte .go .rs .c .cpp .h .hpp .java .swift '
                     '.kt .cs .php .srt .vtt .lrc .ini .conf .jsonc .rst .tex .graphql .glsl .frag .vert').split())
_PRIVATE = re.compile(r'credential|secret|password|passwd|token|cookie|api[-_ ]?key|private[-_ ]?key|service[-_ ]?account|'
                      r'密钥|秘钥|凭据|私钥|口令|密码|(?:^|[. _-])(?:auth|keys?|vault|env|pem|pfx|p12|rsa|ed25519)(?:$|[. _-])')


def allowed(name):
    """A single path component. Check before opening even a folder."""
    low = unicodedata.normalize('NFKC', name).casefold()
    return (low not in ('node_modules', '__pycache__', 'venv', 'keyrings') and
            not low.startswith('.') and not low.endswith('.') and media.clean_name(low) == low and
            not any(c in low for c in '/\\:') and not media._denied([low]) and not danger.cred_path(low)
            and not _PRIVATE.search(low) and not taskspec.secret_like(name))


def _kind(name):
    ext = os.path.splitext(name)[1].lower()
    kind, mime = media.KINDS.get(ext, (None, None))
    if mime in media.TEXTY or kind in ('image', 'audio', 'video', 'pdf'):
        return mime
    if ext in _SOURCE or name.lower() in ('readme', 'license', 'makefile', 'dockerfile'):
        return 'text/plain'
    return None  # no opaque archives, databases or unknown binary containers


def _version(s):
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns


def _blocks(fd, size):
    offset = 0
    while offset < size:
        data = os.pread(fd, min(media.SCAN_SLICE, size - offset), offset)
        if not data:
            raise media.Gone('changed')
        yield data
        offset += len(data)


def _add(z, name, fd, info, mime):
    if not media._sniff(mime, os.path.splitext(name)[1].lower(), os.pread(fd, 8192, 0)):
        return
    # Scan before writing. Rehash the bytes actually compressed and check identity again.
    decode = codecs.getincrementaldecoder('utf8')() if mime in media.TEXTY else None
    expected = hashlib.sha256()
    tail = '' if decode else b''
    try:
        for data in _blocks(fd, info.st_size):
            expected.update(data)
            if decode:
                piece = tail + decode.decode(data)
                if '\x00' in piece or taskspec.secret_like(piece):
                    return
                tail = piece[-media.SCAN_OVERLAP:]
            else:
                # Apply the same policy to embedded printable metadata, without treating compressed data as text.
                block = tail + data
                strings = b'\n'.join(re.findall(rb'[\t\x20-\x7e]{12,}', block))
                if strings and taskspec.secret_like(strings.decode('ascii')):
                    return
                tail = block[-media.SCAN_OVERLAP:]
        if decode:
            decode.decode(b'', final=True)
    except UnicodeDecodeError:
        return
    digest = hashlib.sha256()
    with z.open(name, 'w') as member:
        for data in _blocks(fd, info.st_size):
            digest.update(data)
            member.write(data)
    if digest.digest() != expected.digest() or _version(os.fstat(fd)) != _version(info):
        raise media.Gone('changed')


class _Overflow(Exception):
    pass


def _write(z, folder, limit):
    count = total = 0

    def walk(parent, prefix, depth):
        nonlocal count, total
        if depth > MAX_DEPTH:
            raise _Overflow('too_many')
        names = []
        with os.scandir(parent) as entries:
            for entry in entries:
                count += 1
                if count > MAX_ENTRIES:
                    raise _Overflow('too_many')
                if allowed(entry.name):
                    names.append(entry.name)
        for name in sorted(names):
            s = os.stat(name, dir_fd=parent, follow_symlinks=False)
            if s.st_uid != os.getuid() or s.st_dev != os.fstat(parent).st_dev:
                continue
            directory = stat.S_ISDIR(s.st_mode)
            if not directory:
                if not stat.S_ISREG(s.st_mode) or s.st_nlink != 1 or not (mime := _kind(name)):
                    continue
                total += s.st_size
                if total > limit:
                    raise _Overflow(total)
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            fd = os.open(name, flags | (os.O_DIRECTORY if directory else 0), dir_fd=parent)
            try:
                if _version(os.fstat(fd)) != _version(s):
                    raise media.Gone('changed')
                if directory:
                    walk(fd, prefix + name + '/', depth + 1)
                else:
                    _add(z, prefix + name, fd, s, mime)
            finally:
                os.close(fd)

    walk(folder, '', 0)


@contextlib.contextmanager
def _scratch(scanner):
    """Pin the private directory for the write, atomic publication and cleanup."""
    state = media.open_rel(str(scanner.st.root), ['.'])
    try:
        with contextlib.suppress(FileExistsError):
            os.mkdir(media.STORE_DIR, mode=0o700, dir_fd=state)
        store = os.open(media.STORE_DIR, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY, dir_fd=state)
    finally:
        os.close(state)
    try:
        s = os.fstat(store)
        if s.st_uid != os.getuid() or s.st_mode & 0o077:
            raise media.Gone('store')
        name = '.tmp-' + secrets.token_hex(12)
        fd = os.open(name, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=store)
        try:
            with os.fdopen(fd, 'w+b') as stream:
                yield store, name, stream
        finally:
            os.unlink(name, dir_fd=store)
    finally:
        os.close(store)


def _snapshot(scanner, ref, name, limit, write):
    store = str(scanner.store)
    with _scratch(scanner) as (directory, tmp, f):
        with zipfile.ZipFile(f, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=1) as z:
            write(z, f)
            if not z.namelist():
                return None, 'type'
        size = f.tell()
        if size > limit:
            raise _Overflow(size)
        f.seek(0)
        sha = hashlib.file_digest(f, 'sha256').hexdigest()
        # Reusing a blob must not touch timestamps. Existing private claims pin both mtime and ctime.
        try:
            os.link(tmp, sha, src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False)
        except FileExistsError:
            pass
    fd = media.open_rel(store, [sha])
    try:
        s = os.fstat(fd)
        if (not stat.S_ISREG(s.st_mode) or s.st_uid != os.getuid() or s.st_nlink != 1 or
                s.st_size != size or s.st_mode & 0o077 or media._hash_and_scan(fd, size, False, False)[0] != sha):
            raise media.Gone('store')
    finally:
        os.close(fd)
    return {'archive': True, 'generated': True, 'name': name, 'ref': ref.text, 'kind': 'file',
            'mime': 'application/zip', 'bytes': size, 'sha256': sha, 'blob': sha, 'store': store,
            'root': store, 'parts': [sha], 'dev': s.st_dev, 'ino': s.st_ino,
            'mtime': s.st_mtime_ns, 'ctime': s.st_ctime_ns}, None


def pack(scanner, ref, *, limit=private_cipher.MAX_BYTES):
    """Blocking. Only a verified owner reply may call this. Never widen the configured workspace."""
    if not ref.explicit or not scanner.workdir:
        return None, None
    if not ref.path or '..' in ref.path.split('/') or '\x00' in ref.path:
        return None, 'outside'
    root = os.path.abspath(scanner.workdir)
    raw = os.path.expanduser(ref.path) if ref.path.startswith('~/') else ref.path
    cwd = scanner.current()
    if cwd and not os.path.isabs(raw) and os.path.lexists(os.path.join(cwd, raw)):
        raw = os.path.join(cwd, raw)
    path = os.path.abspath(os.path.join(root, raw))
    if (path == root or not media._inside(path, root) or os.path.realpath(path) != path or
            media._inside(os.path.realpath(os.path.expanduser('~')), root)):
        return None, 'outside'
    parts = os.path.relpath(path, root).split('/')
    if (any(media._inside(path, d) or media._inside(d, path)
            for d in (media.PACKAGE, os.path.realpath(scanner.st.root))) or
            danger.cred_path(path) or not all(allowed(p) for p in parts)):
        return None, 'private'
    name = media.bounded_name(parts[-1] + '.zip')
    try:
        if not stat.S_ISDIR(os.lstat(path).st_mode):
            return None, None
        folder = media.open_rel(root, parts)
        try:
            s = os.fstat(folder)
            if not stat.S_ISDIR(s.st_mode) or s.st_uid != os.getuid():
                return None, 'outside'
            return _snapshot(scanner, ref, name, limit, lambda z, _stream: _write(z, folder, limit))
        finally:
            os.close(folder)
    except _Overflow as e:
        size = e.args[0]
        if size == 'too_many':
            return None, 'too_many'
        return {'name': name, 'bytes': size, 'max_bytes': limit}, 'too_big'
    except (media.Gone, OSError, ValueError):
        return None, 'gone'


def pack_file(scanner, rec, ref, *, limit=private_cipher.MAX_BYTES):
    """Blocking. One file that media.check already accepted → a stored ZIP record, or None once the output passes limit."""
    def write(z, stream):
        fd = media.open_rel(rec['root'], list(rec['parts']))
        try:
            info = os.fstat(fd)
            if _version(info) != (rec['dev'], rec['ino'], rec['bytes'], rec['mtime'], rec['ctime']):
                raise media.Gone('changed')
            digest = hashlib.sha256()
            with z.open(rec['name'], 'w', force_zip64=True) as member:
                for data in _blocks(fd, info.st_size):
                    digest.update(data)
                    member.write(data)
                    if stream.tell() > limit:
                        raise _Overflow(stream.tell())
            if digest.hexdigest() != rec['sha256'] or _version(os.fstat(fd)) != _version(info):
                raise media.Gone('changed')
        finally:
            os.close(fd)

    try:
        return _snapshot(scanner, ref, media.bounded_name(rec['name'] + '.zip'), limit, write)[0]
    except _Overflow:
        return None
