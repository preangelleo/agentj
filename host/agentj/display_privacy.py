"""Phone reply/history display copies only; signed control and pickup frames stay exact.

Known values are salted window/prefix hashes, never plaintext caches. File I/O is
called in a worker thread. Revalidate all source bytes and the file inventory on
every display send; rebuild if changed. A failed scan masks display prose.
"""
from __future__ import annotations
import collections
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import unicodedata
import urllib.parse
from . import peer_guard, privacy, silent

DISPLAY_MESSAGES = silent.DISPLAY_MESSAGES | frozenset(('call_event', 'tts_script_res'))
# 0.30.0 (2026-11-09, chairman/Jarvis): outbound display masking is OFF — project() passes every
# frame through unchanged, the 0.28.6 display behaviour. The 09:17 install masked every bubble as
# <redacted> (incomplete scan → fail-closed). Code and tests stay; tests turn it on explicitly.
# 0.30.1 replaces this with "mask only real secrets + one scan reveals the whole message".
ENABLED = False
TEXT_FIELDS = frozenset(('text', 'pre', 'snip', 'summary', 'stdout', 'stderr', 'output', 'content', 'body', 'label', 'title', 'name'))

# 0.30.88 t310 (chairman via Jarvis, 2026-12-02): the read-aloud check refuses only text that contains a COMPLETE
# indexed value or a SPEECH_FRAGMENT-character fragment of one. The 8-character display windows made every reply
# with `https://` or a path under a home folder "unsafe" (13 of the newest 60 replies). Now:
# - a plain value gives its complete value and every 12-character window, whatever its characters;
# - a real URL is public only in its scheme and host: the user:password, path, query and fragment are plain
#   material (every window), and the value also matches without its scheme / trailing slash or as path-after-host;
# - a file path from a real root (a key file under a macOS or Linux home folder) and a list of public hosts / e-mail
#   addresses are not secrets in themselves: complete value + windows of random-looking names / local parts;
# - a value that is only a public opening (scheme, home folder) is never a hit, and no window lies inside one
#   or inside a host name.
# Security review t310 r1+r2: single-class / symbol passwords, passwords inside DATABASE_URL, base64 keys that
# start with `/`, dotted password lists — all keep 12-character fragment protection.
# r4 N2-N4: a random-looking label / local part / path segment counts at >= 12 characters and >= 3 bits per character
# whether it mixes classes or not (`_secretish`).
SPEECH_FRAGMENT = peer_guard.MIN_SECRET
_PUBLIC_OPENING = re.compile(r"^(?:[A-Za-z][A-Za-z0-9+.\-]*://|~/|/(?:home|Users)/[^/]+/|/root/)")
_SCHEME = re.compile(r"([A-Za-z][A-Za-z0-9+.\-]*)://")
_URL_SCHEMES = frozenset(('http', 'https', 'ws', 'wss', 'ftp', 'ftps', 'sftp', 'ssh', 'git', 's3', 'smtp', 'smtps',
                          'imap', 'imaps', 'postgres', 'postgresql', 'mysql', 'mariadb', 'redis', 'rediss', 'mongodb',
                          'mongodb+srv', 'amqp', 'amqps', 'mqtt', 'mqtts', 'nats', 'ldap', 'ldaps', 'mssql', 'sqlserver'))
_FILE_ROOT = re.compile(r"^(?:~|\.{1,2}|/(?:home|Users|root|var|etc|opt|tmp|usr|srv|mnt|data|private|Volumes|Library))(?:/|$)")
_HOST_SPAN = re.compile(r"(?:(?<=@)|(?<=://))(?:[A-Za-z0-9](?:[A-Za-z0-9\-]{0,61}[A-Za-z0-9])?\.){1,8}"
                        r"([A-Za-z]{2,24})(?::[0-9]{1,5})?(?=$|[/:,;?#])")
_PATH_SHAPE = re.compile(r"^(?:~|\.{1,2})?(?:/[\w.\-]+)+/?$")
_HOST_ITEM = re.compile(r"(?:[A-Za-z0-9._%+\-]{1,64}@)?(?:[A-Za-z0-9](?:[A-Za-z0-9\-]{0,61}[A-Za-z0-9])?\.){1,8}"
                        r"([A-Za-z]{2,24})(?::[0-9]{1,5})?")
_PUBLIC_TLDS = frozenset("""com net org edu gov mil int io ai app dev co me info biz xyz tech cloud site online store
    link live news email page top jp cn uk de fr us ru in au ca nl kr tw hk sg ch se no fi dk es it pl br mx tv cc ly
    sh so gg to la ws local localhost internal""".split())
_CREDENTIAL_KEY = re.compile(r"(?i)key|token|secret|sig|auth|pass|pwd|code|credential")


def _secretish(run):
    """A random-looking token: at least one of lower/upper/digit and >= 3 bits per character over the whole token.
    Security review t310 r4 N2-N4: a single-class run (all lowercase, all digits) in a sub-domain label, an e-mail
    local part or a path segment is a secret too; it needs the same 12 characters and 3 bits as a mixed one.
    Counter keeps it linear on a 1 MB segment of distinct characters."""
    if len(run) < SPEECH_FRAGMENT or not any(f(c) for c in run for f in (str.islower, str.isupper, str.isdigit)):
        return False
    return -sum(k / len(run) * math.log2(k / len(run)) for k in collections.Counter(run).values()) >= 3.0


def _url(v):
    """urlsplit parts of a real URL (known scheme, or a dotted host), else None — `abcd://efgh` is a password."""
    scheme = _SCHEME.match(v)
    if not scheme:
        return None
    try:
        parts = urllib.parse.urlsplit(v)
        host = parts.hostname
        parts.port
    except ValueError:
        return None
    if not host or (scheme[1].lower() not in _URL_SCHEMES and '.' not in host):
        return None
    return parts


def _file_path(v):
    """A file path from a real root (`~`, `.`, `/home`, `/Users`, `/var` …): a base64 key that starts with `/` is not."""
    return bool(_PATH_SHAPE.match(v) and _FILE_ROOT.match(v))


def _public_opening(v):
    """A public opening: a known scheme (`https://`, `postgres://` …), `~/`, a Linux or macOS home folder, `/root/`.
    `k3Xq…://` is the start of a password, not an opening (security review r3 F2)."""
    m = _PUBLIC_OPENING.match(v)
    if m and m[0].endswith('://') and m[0][:-3].lower() not in _URL_SCHEMES:
        return None
    return m


def _public_spans(v):
    """Spans no window may lie entirely inside: a public opening, and a real host after `://` or `@` — dotted, with
    a public TLD, ending the value or at / : , ; ? # (security review r3 F1: `x@<16 random>` is a password)."""
    opening = _public_opening(v)
    spans = [(0, opening.end())] if opening else []
    return spans + [m.span() for m in _HOST_SPAN.finditer(v) if m[1].lower() in _PUBLIC_TLDS]


def _host_list(v):
    """Two or more public host names / e-mail addresses (allowed origins, an owner list): no user:password items."""
    items = [i for i in re.split(r"[,;]", v) if i]
    if len(items) < 2 or any(len(i) > 320 for i in items):
        return False
    for item in items:
        m = _HOST_ITEM.fullmatch(item)
        if not m or m[1].lower() not in _PUBLIC_TLDS:
            return False
    return True


def _credential_url(key, value):
    """A URL that is itself a credential whatever its variable is called: webhook, user:password, or a key in its
    query / fragment (`ZAPIER_WEBHOOK_URL` matches no SECRET_NAME word). Linear time on any input."""
    parts = _url(value) if isinstance(value, str) else None
    if parts is None:
        return False
    if 'hook' in key.lower() or 'hook' in value.lower() or parts.password:
        return True
    return any(_CREDENTIAL_KEY.search(k[:128]) for q in (parts.query, parts.fragment)
               for k, _ in urllib.parse.parse_qsl(q, keep_blank_values=True))


class DisplayIndex(peer_guard.SecretIndex):
    def __init__(self, *args, **kwargs):
        self.prefixes = set()
        self.short_values = set()
        self._seen = set()          # salted hashes of values already added, never plaintext
        self._speech_full = {}      # salted hash of a value's first 8 chars → {(length, salted hash of the whole value)}
        self._speech_fragments = set()  # salted hashes of high-entropy SPEECH_FRAGMENT-character windows
        super().__init__(*args, **kwargs)

    @property
    def added(self):
        return len(self._seen)

    def add(self, value):
        # 0.30.88 t309: the cap counts distinct values. `.env` backups repeat the same values
        # (one owner work root: 47 files, 13,339 adds, 376 values); counting repeats overflowed the cap,
        # and every read-aloud failed closed as not_ready.
        if isinstance(value, str):
            # 32-byte keyed fingerprint (as SecretIndex dedupes): a collision must not skip a distinct secret.
            seen = hashlib.blake2b(value.encode('utf-8', 'surrogatepass'), digest_size=32, key=self._salt).digest()
            if seen in self._seen:
                return
            if len(self._seen) >= peer_guard.MAX_VALUES:
                self.complete = False
                return
            self._seen.add(seen)
            self._speech_add(''.join(value.split()))
        super().add(value)
        if isinstance(value, str) and 0 < len(value) < 8:
            self.short_values.add(self._h(value))
        if isinstance(value, str) and len(value) >= 2:
            # A streamed suffix matching a known value's first bytes must not
            # leak before a later snapshot contains a complete indexed window.
            v = ''.join(value.split())
            self.prefixes.update((n, self._h(v[:n])) for n in range(1, min(8, len(v))))

    def _speech_whole(self, v):
        if len(v) >= self._minimum:
            self._speech_full.setdefault(self._h(v[:8]), set()).add((len(v), self._h(v)))

    def _speech_windows(self, v, start=0):
        for i in range(start, len(v) - SPEECH_FRAGMENT + 1):
            self._speech_fragments.add(self._h(v[i:i + SPEECH_FRAGMENT]))

    def _speech_add(self, v):
        if len(v) < self._minimum:
            return
        opening = _public_opening(v)
        if opening and not v[opening.end():].strip('/'):
            return                                  # only a public opening (`https://`, a home folder): never a hit
        self._speech_whole(v)                       # security review r3 F2: the complete value, always
        parts = _url(v)
        if parts is not None:
            after_scheme = v.index('://') + 3
            self._speech_whole(v[after_scheme:].rstrip('/'))     # also without scheme / trailing slash
            tail = v[after_scheme + len(parts.netloc):]
            if len(tail.strip('/?#')) >= self._minimum:
                self._speech_whole(tail.rstrip('/'))             # the path, query and fragment after the host
            self._speech_windows(tail)
            self._speech_windows(parts.netloc.rpartition('@')[0])  # user:password
            host = parts.netloc.rpartition('@')[2].rsplit(':', 1)[0] if ']' not in parts.netloc else ''
            for label in host.split('.'):
                if _secretish(label) or ('.' not in host and len(host) >= SPEECH_FRAGMENT):
                    self._speech_windows(label)   # r3 F3: a capability sub-domain / a password parsed as host
            # the password and query values as written AND decoded (`%2F` → `/`): either spelling may be spoken
            for value in (parts.password and urllib.parse.unquote(parts.password),
                          *(x for q in (parts.query, parts.fragment)
                            for _, x in urllib.parse.parse_qsl(q, keep_blank_values=True))):
                value = ''.join((value or '').split())      # decoding may bring back spaces; the check squeezes text
                if value:
                    self._speech_whole(value)
                    self._speech_windows(value)
            return
        if _host_list(v):
            for piece in re.split(r"[,;@.]", v):    # r3 F4: an inbound-hash address or proxy token is not public
                if _secretish(piece):
                    self._speech_windows(piece)
            return
        if _file_path(v):
            for seg in re.findall(r"[^/]+", v):     # a folder or file name is not a secret; a random token in one is
                if _secretish(seg):
                    self._speech_windows(seg)
            return
        spans, k, reach = sorted(_public_spans(v)), 0, 0
        for i in range(len(v) - SPEECH_FRAGMENT + 1):       # linear: furthest public end among spans started by i
            while k < len(spans) and spans[k][0] <= i:
                reach = max(reach, spans[k][1]); k += 1
            if reach < i + SPEECH_FRAGMENT:
                self._speech_fragments.add(self._h(v[i:i + SPEECH_FRAGMENT]))

    def speech_add(self, value):
        """Index a value for the read-aloud check only (complete value + high-entropy fragments)."""
        if isinstance(value, str):
            self._speech_add(''.join(value.split()))

    def speech_hits(self, text):
        """Read-aloud check: does `text` contain a complete indexed value or a high-entropy fragment of one?"""
        if not text:
            return False
        squeezed = ''.join(text.split())
        for t in {squeezed, unicodedata.normalize('NFKC', squeezed)}:
            for i in range(len(t) - 7):
                for n, whole in self._speech_full.get(self._h(t[i:i + 8]), ()):
                    if i + n <= len(t) and self._h(t[i:i + n]) == whole:
                        return True
            for i in range(len(t) - SPEECH_FRAGMENT + 1):
                if self._h(t[i:i + SPEECH_FRAGMENT]) in self._speech_fragments:
                    return True
        return False

    def display(self, text):
        text, _ = self.redact(text)
        text = re.sub(r"[^\s\"'`:：=,;{}()\[\]<>]+", lambda m: privacy.R if self._h(m[0]) in self.short_values else m[0], text)
        tail = re.search(r"[^\s\"'`:：=,;{}()\[\]<>]+$", text)
        if tail and (len(tail[0]), self._h(tail[0])) in self.prefixes:
            text = text[:tail.start()] + privacy.R
        return privacy.owner_text(text)


def sources(host):
    home = Path(os.path.expanduser('~'))
    cwd = Path((getattr(host, 'agent_cfg', None) or {}).get('dir') or home).resolve()
    dirs = [cwd]
    if home == cwd or home in cwd.parents:
        dirs += [p for p in cwd.parents if p == home or home in p.parents]
    envs = tuple(sorted({str(Path(e.path)) for d in dirs for e in os.scandir(d) if e.name.startswith('.env')}))
    auth = Path(os.environ.get('CODEX_HOME') or home/'.codex')/'auth.json'
    try:
        keys = tuple(sorted(e.path for e in os.scandir(home/'.ssh') if e.name.startswith('id_') and not e.name.endswith('.pub')))
    except FileNotFoundError:
        keys = ()
    return str(home), str(cwd), envs, str(auth), keys


def _file(idx, path):
    try:
        os.lstat(path)
    except FileNotFoundError:
        idx._source_proofs.append((path, None)); return None
    info = os.stat(path)
    if not stat.S_ISREG(info.st_mode) or info.st_size > peer_guard.MAX_FILE:
        raise OSError('local_secret_scan_incomplete')
    with open(path, encoding='utf-8', errors='replace') as fh:
        body = fh.read(peer_guard.MAX_FILE + 1)
    if len(body.encode('utf-8', 'replace')) > peer_guard.MAX_FILE:
        raise OSError('local_secret_scan_incomplete')
    idx._source_proofs.append((path, idx._h(body)))
    return body


def index(host):
    inventory = sources(host)
    old = host.__dict__.get('_display_secret_index')
    if old and old[0] == inventory:
        try:
            return old[1].require_complete()
        except OSError:
            pass
    home, cwd, envs, auth, keys = inventory
    idx = DisplayIndex.build(files=envs, workdir=cwd, home=home, fragment_size=8)
    body = _file(idx, auth)
    if body is not None:
        def tokens(value):
            if isinstance(value, dict):
                for key, child in value.items():
                    if isinstance(child, str) and peer_guard.SECRET_NAME.search(key):idx.add(child)
                    elif isinstance(child, (dict, list)):tokens(child)
            elif isinstance(value, list):
                for child in value:tokens(child)
        tokens(json.loads(body))
    def credential_url(key, value):
        if _credential_url(key, value):
            idx.speech_add(value)
    for key, value in os.environ.items():
        credential_url(key, value)
    try:
        from .provider_runtime import env_path
        service = (str(env_path()),)
    except Exception:            # noqa: BLE001 — build() already marked the index incomplete
        service = ()
    for path in dict.fromkeys((*envs, str(Path(home) / '.env'), *service)):
        # Same files SecretIndex.build proved; a change since then fails require_complete below.
        for key, value in peer_guard._parse_env(_file(idx, path) or ''):
            credential_url(key, value)
    for path in keys:
        body = _file(idx, path)
        if body and peer_guard.PRIVATE_KEY.search(body):
            idx.add(body)
            for line in body.splitlines():
                if not line.startswith('-----'):idx.add(line)
    idx.require_complete()
    host.__dict__['_display_secret_index'] = (inventory, idx)
    return idx


def project(host, message):
    if not ENABLED:
        return message
    if not isinstance(message, dict) or message.get('t') not in DISPLAY_MESSAGES:
        return message
    try:
        current = index(host)
    except (OSError, ValueError):
        current = None
    def visit(value, text=False):
        if isinstance(value, str):
            return (current.display(value) if current is not None else privacy.R) if text and value else value
        if isinstance(value, list):return [visit(v, text) for v in value]
        if not isinstance(value, dict):return value
        return {k: v if k in (silent.OPAQUE_FIELDS - {'value'}) else visit(v, text or k in TEXT_FIELDS) for k,v in value.items()}
    return visit(message)


def text(host, value):
    return project(host, {"t": "msg", "text": value})["text"]
