"""Programs the owner installed, as serve may use them (vr-mac-herdr-lookup-1222).

serve's own PATH is system folders only (SECURITY-1205), so on a Mac `shutil.which("herdr")` found nothing in ~/.local/bin or
Homebrew. This looks in the usual install folders and keeps the rule that serve runs nothing a fenced Agent can rewrite:

1. a root-owned program (fence.trusted);
2. with isolation off — Agents then run with the owner's own rights, as serve already starts ~/.local/bin/claude — one of
   TOOLS, when nobody but the owner and root can write it or a folder above it. This stops mistakes and other accounts, not
   the owner's own Agent;
3. Herdr otherwise: only serve's private copy (in the state folder the fence hides) of a file whose sha256 is an official
   Herdr release. `herdr_pins.json` works offline; an unknown one is looked up in the same official list, on GitHub.
   Refresh the file from its `source` (stable releases, GitHub's own `digest` per asset); `revoked` wins over everything.

No login shell, no `--version` of an unknown file, never a fallback to an unchecked one."""
from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import stat
import sys
import tempfile
import threading
import time
from pathlib import Path

from . import fence

TOOLS = ("herdr", "ffmpeg", "ffprobe", "voxtype", "espeak-ng")
BREW = ("/opt/homebrew", "/usr/local", "/home/linuxbrew/.linuxbrew")
CA_FILES = ("/etc/ssl/cert.pem", "/etc/ssl/certs/ca-certificates.crt", "/etc/pki/tls/certs/ca-bundle.crt")
FOLDER, KNOWN = "owner-tools", "herdr-official.json"
MAX_TOOL, MAX_LIST, LIST_WAIT, LIST_GAP = 128_000_000, 8_000_000, 20, 600
BAD_FOR, SEEN_FOR, KNOWN_FOR = 21600, 86400, 30 * 86400
_LOCK = threading.Lock()
_SEEN: dict = {}            # seed → (its identity, the copy, the copy's identity, isolation generation, when)
_FOUND: set = set()         # owner's files find() gave out (a link may lead to a file of another name)
_SUMS: dict = {}            # seed → (its identity, sha256): a refused file is not read again on every poll
_BAD: dict = {}             # sha256 → when the official list last said it is not in it
_LIST = [float("-inf"), {}]           # when the official list was last asked, {sha256: release tag}


# ------------------------------------------------------------------ where, and whose
def _home() -> str:
    import pwd
    return pwd.getpwuid(os.getuid()).pw_dir            # not $HOME: serve's environment does not choose the folder


def candidates(name: str) -> list[str]:
    """Executables called `name` in the usual install folders, first one first."""
    found = [os.path.join(d, name) for d in (_home() + "/.local/bin", *(b + "/bin" for b in BREW))]
    return [p for p in found if os.path.isfile(p) and os.access(p, os.X_OK)]


def installed(name: str) -> bool:
    """Presence only: nothing is run on the strength of this."""
    return bool(shutil.which(name) or shutil.which(name, path=fence.owner_path()) or candidates(name))


def _private_group(path: str, gid: int) -> bool:
    """A group whose only member (besides root) is this user: its own primary group, or `admin` in Homebrew's folders."""
    import grp
    import pwd
    try:
        me, group = pwd.getpwuid(os.getuid()), grp.getgrgid(gid)
        brew = sys.platform == "darwin" and gid == 80 and any(path == b or path.startswith(b + "/") for b in BREW)
        if not brew and not (gid == me.pw_gid and group.gr_name == me.pw_name):
            return False
        if {*group.gr_mem, *(u.pw_name for u in pwd.getpwall() if u.pw_gid == gid)} - {"root", me.pw_name}:
            return False
    except KeyError:
        return False
    try:                                    # with an ACL the group bits are a mask: someone else may be allowed as well
        return not getattr(os, "getxattr", lambda *_: b"")(path, "system.posix_acl_access")
    except OSError:
        return True


def _own(path: str) -> bool:
    s = os.lstat(path)
    if s.st_uid not in (0, os.getuid()):
        return False
    return stat.S_ISLNK(s.st_mode) or not s.st_mode & 0o002 and (not s.st_mode & 0o020 or _private_group(path, s.st_gid))


def held(path: str) -> bool:
    """The file, what it links to and every folder above both belong to the owner or root, and nobody else can write them."""
    try:
        for q in (os.path.abspath(path), os.path.realpath(path)):
            while _own(q) and q != "/":
                q = os.path.dirname(q)
            if q != "/" or not _own(q):
                return False
        mode = os.stat(path).st_mode
        return stat.S_ISREG(mode) and not mode & (stat.S_ISUID | stat.S_ISGID)
    except OSError:
        return False


def find(name: str, serve: bool = False, ask: bool = True) -> tuple[str | None, str | None]:
    """(path, None) or (None, why): missing · refused · unofficial · unchecked (the last two: Herdr's own check).
    `serve`: answer as the service would (doctor), whoever asks. `ask=False`: no question to GitHub."""
    if not serve and not fence.gated():    # the owner's own terminal, or inside the fence: programs as they are
        p = shutil.which(name)
        return p, None if p else "missing"
    try:
        return fence.exe(name), None
    except fence.Untrusted:
        pass
    seen = candidates(name)
    for c in seen:
        if fence.trusted(c):
            return os.path.realpath(c), None
    if name in TOOLS and fence.isolation_off():
        for c in seen:
            if held(c):
                _FOUND.add(os.path.realpath(c))
                return os.path.realpath(c), None
    if seen and name == "herdr":
        return _herdr(seen, ask)
    return None, "refused" if seen or installed(name) else "missing"


def which(name: str) -> str | None:
    return find(name)[0]


def command(word: str) -> str | None:
    """The owner's own speech command (its first word). A path stays the owner's choice, as before; with isolation off a bare
    name is also looked for in the usual install folders."""
    word = os.path.expanduser(word)
    p = shutil.which(word)
    if p or os.sep in word or not fence.gated() or not fence.isolation_off():
        return p
    return next((os.path.realpath(c) for c in candidates(word) if held(c)), None)


def usable(path) -> bool:
    """Asked again right before every run: the isolation switch or the file may have changed since find() answered."""
    if not fence.gated():
        return True
    try:
        if any(s[1] == path and _identity(os.lstat(path)) == s[2] and s[3] == _generation() for s in list(_SEEN.values())):
            return True
    except OSError:
        return False
    return fence.trusted(path) or path in _FOUND and fence.isolation_off() and held(path)


KEEP = ("HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR", "XDG_RUNTIME_DIR", "XDG_CONFIG_HOME", "XDG_STATE_HOME",
        "XDG_DATA_HOME", "XDG_CACHE_HOME", "HERDR_SOCKET_PATH", "HERDR_SESSION", "HERDR_CONFIG_PATH")


def env(path) -> dict | None:
    """The environment for one run of `path`: none of serve's own (keys, AGENTJ_*). PermissionError = not usable any more."""
    if not fence.gated():
        return None
    if not usable(path):
        raise PermissionError("untrusted_program")
    return {**{k: os.environ[k] for k in KEEP if k in os.environ}, "PATH": fence.sys_path()}


def run(argv: list, timeout: float):
    """One Herdr command. OSError = refused or could not start."""
    import subprocess
    clean = env(argv[0])
    return subprocess.run(argv, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL,
                          **({"cwd": "/", "env": clean} if clean is not None else {}))


# ------------------------------------------------------------------ Herdr: serve's own verified copy
def _asset() -> str:
    arch = {"arm64": "aarch64", "AMD64": "x86_64"}.get(platform.machine(), platform.machine())
    return f"herdr-{'macos' if sys.platform == 'darwin' else 'linux'}-{arch}"


def _identity(s) -> tuple:
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns


def _state():
    from .state import State
    host = fence.LIVE[0] and fence.LIVE[0]()
    return host.st if host is not None else State()


def _generation() -> str:
    from . import isolation
    return (isolation.choice(_state()) or {}).get("generation", "")


def _folder() -> Path:
    from . import auto_update
    from .upgrade_wheels import private_dir
    root = Path(_state().root)
    os.close(auto_update._store_fd(root))
    folder = root / auto_update.ARTIFACTS / FOLDER
    folder.mkdir(mode=0o700, exist_ok=True)
    private_dir(folder)
    return folder


def _book() -> dict:
    return json.loads(Path(__file__).with_name("herdr_pins.json").read_text())


def _tls():
    """Root-owned CA files only: one an Agent can write (named by the environment, or a Homebrew Python's own) does not count."""
    import ssl
    p, ctx = ssl.get_default_verify_paths(), ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    for some in ((os.environ.get("SSL_CERT_FILE"), os.environ.get("SSL_CERT_DIR")), (p.openssl_cafile, p.openssl_capath), CA_FILES):
        good = [v for v in some if v and os.path.exists(v) and fence.trusted(v)]
        for v in good:
            ctx.load_verify_locations(**{"capath" if os.path.isdir(v) else "cafile": v})
        if any(os.path.isfile(v) for v in good):                # a folder alone may lack its hash links
            break
    return ctx                              # nothing loaded: every connection fails, "could not check"


def official_list(asset: str) -> dict | None:
    """{sha256: tag} of every stable official release file for this computer, from GitHub; None = could not ask."""
    import urllib.request
    from . import update
    if not update.auto_enabled(_state()):           # the owner switched update checks off: nothing is asked
        return None

    class Stay(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *_a):            # the numeric repository id never moves
            return None
    req = urllib.request.Request(_book()["source"] + "?per_page=100", headers={"User-Agent": "agentj", "Accept": "application/json"})
    end, body = time.monotonic() + LIST_WAIT, b""
    try:
        with urllib.request.build_opener(Stay(), urllib.request.HTTPSHandler(context=_tls())).open(req, timeout=8) as r:
            while chunk := r.read1(1 << 16):
                body += chunk
                if len(body) > MAX_LIST or time.monotonic() > end:
                    return None
        return {a["digest"][7:]: rel["tag_name"] for rel in json.loads(body)
                if rel.get("draft") is False and rel.get("prerelease") is False and rel.get("immutable") is True
                for a in rel["assets"] if a.get("name") == asset and re.fullmatch(r"sha256:[0-9a-f]{64}", str(a.get("digest")))}
    except Exception:  # noqa: BLE001 — offline, TLS, rate limit, another shape: all mean "could not check"
        return None


def _ask() -> bool:
    """Ask GitHub, outside _LOCK and never on the event loop; the whole answer serves everyone for LIST_GAP seconds."""
    from . import diskq
    if diskq.on_loop() or time.monotonic() - _LIST[0] < LIST_GAP:
        return False
    _LIST[:] = time.monotonic(), {}
    _LIST[1] = official_list(_asset()) or {}
    return bool(_LIST[1])


def _official(digest: str, folder: Path) -> str | None:
    """None = official; else unofficial | unchecked (ask, then look again). Nothing is fetched here."""
    from . import __version__
    from .state import _write_private
    book, file, now = _book(), folder / KNOWN, time.time()
    try:
        known = json.loads(file.read_text())
        mine = known.get(digest)
    except (OSError, ValueError, AttributeError):
        known, mine = {}, None
    if digest in book["revoked"]:
        verdict = "unofficial"
    elif digest in book["sha256"].get(_asset(), {}).values():
        return None
    elif time.monotonic() - _LIST[0] < LIST_GAP and _LIST[1]:
        tag = _LIST[1].get(digest)
        if tag:
            _write_private(file, json.dumps({**known, digest: [tag, __version__, _generation(), now]}).encode())
            return None
        _BAD[digest] = time.monotonic()
        verdict = "unofficial"
    elif time.monotonic() - _BAD.get(digest, float("-inf")) < BAD_FOR:
        return "unofficial"
    elif isinstance(mine, list) and len(mine) == 4 and isinstance(mine[3], (int, float)) and mine[1:3] == [__version__, _generation()] and 0 <= now - mine[3] < KNOWN_FOR:
        return None
    else:
        return "unchecked"
    if mine is not None:                    # withdrawn: forget it and the copy
        _write_private(file, json.dumps({k: v for k, v in known.items() if k != digest}).encode())
    (folder / f"herdr-{digest}").unlink(missing_ok=True)
    return verdict


def _read(seed: str, out=None) -> tuple[tuple, str] | None:
    """(identity, sha256) of a seed, copied to `out` when given. Bounded: a file that keeps growing is refused."""
    fd = os.open(os.path.realpath(seed), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        info = os.fstat(f.fileno())
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_TOOL:
            return None
        h, left = hashlib.sha256(), info.st_size
        while left > 0 and (chunk := f.read(min(left, 1 << 20))):
            h.update(chunk)
            left -= len(chunk)
            if out is not None:
                out.write(chunk)
        return None if left or f.read(1) else (_identity(info), h.hexdigest())


def _copy(seed: str, digest: str, folder: Path) -> str | None:
    from .upgrade_uv import verified_file
    dest = folder / f"herdr-{digest}"
    try:
        info = dest.lstat()
        if (stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o500
                and verified_file(dest, digest)):
            return str(dest)
        dest.unlink()                               # not what we wrote: made again below
    except FileNotFoundError:
        pass
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        part = Path(tmp) / "herdr"
        with part.open("wb") as out:
            _read(seed, out)
        if not verified_file(part, digest):         # the bytes that will run, not the ones read before
            return None
        part.chmod(0o500)
        os.replace(part, dest)
    for old in folder.glob("herdr-" + "[0-9a-f]" * 64):
        if old != dest:
            old.unlink(missing_ok=True)
    return str(dest)


def _look(seeds: list[str]) -> tuple[str | None, str | None]:
    why, gen = "refused", _generation()
    with _LOCK:
        for seed in seeds:
            try:
                now, was = _identity(os.stat(seed)), _SEEN.get(seed)
                if (was and was[0] == now and was[3] == gen and time.monotonic() - was[4] < SEEN_FOR
                        and _identity(os.lstat(was[1])) == was[2]):
                    return was[1], None
                got = _SUMS.get(seed)
                if not got or got[0] != now:
                    if (got := _read(seed)) is None:
                        continue
                    _SUMS[seed] = got
                folder = _folder()
                bad = _official(got[1], folder)
                if bad:
                    why = bad if why != "unchecked" else why
                    continue
                path = _copy(seed, got[1], folder)
                if path:
                    _SEEN[seed] = (got[0], path, _identity(os.lstat(path)), gen, time.monotonic())
                    return path, None
            except (OSError, ValueError, TypeError):
                continue
    return None, why


def _herdr(seeds: list[str], ask: bool = True) -> tuple[str | None, str | None]:
    got = _look(seeds)
    return _look(seeds) if got[1] == "unchecked" and ask and _ask() else got
