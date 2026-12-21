"""Credential-shape gates for messages crossing the tunnel between Agents (PROTOCOL §17.6): a credential value never
crosses. Message intent is not judged. SecretIndex holds salted credential-window hashes only."""
from __future__ import annotations

import glob
import hashlib
import json
import os
import re
import secrets
import unicodedata
from dataclasses import dataclass, field

from . import privacy

WINDOW = 16
MIN_SECRET = 12
MAX_FILE = 1024 * 1024
MAX_VALUES = 5000
SECRET_NAME = re.compile(r"(?i)(KEY|TOKEN|SECRET|PASS|CREDENTIAL|AUTH|COOKIE|PRIVATE|SESSION)")
PRIVATE_KEY = re.compile(r"-----\s*BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?\s*-----")
# privacy.py layer-1 kinds that mean "a credential" (not e-mail / phone / path / host / IP, which are ordinary in a chat)
CRED_KINDS = frozenset({"private_key", "url_credentials", "bearer_token", "jwt", "aws_access_key", "github_token",
                        "gitlab_token", "slack_token", "stripe_key", "google_api_key", "anthropic_key", "openrouter_key",
                        "openai_key", "replicate_token", "huggingface_token", "telegram_bot_token", "agentjarvis_id", "agentj_access_code",
                        "mailgun_key", "authorization_header", "credential_assignment", "labelled_hex", "high_entropy"})
# kinds that are safe to try on the space-squeezed spelling too ("sk-ant- abc…" split by a space); the label / entropy rules
# would fuse ordinary words there
VENDOR_KINDS = frozenset({"private_key", "jwt", "aws_access_key", "github_token", "gitlab_token", "slack_token", "stripe_key",
                          "google_api_key", "anthropic_key", "openrouter_key", "openai_key", "replicate_token",
                          "huggingface_token", "telegram_bot_token", "agentjarvis_id", "agentj_access_code", "mailgun_key"})
_VENDOR = [(k, p) for k, p, _ in privacy._SECRETS if k in VENDOR_KINDS]


@dataclass
class Verdict:
    ok: bool
    rule: str | None = None
    where: dict | None = field(default=None, compare=False)


_CLAUSE_BREAK = re.compile(r"[\n\r\u2028\u2029\x0b\x0c\x85]+")
_INLINE_SPACE = re.compile(r"[^\S\n]+")


def _forms(text: str) -> tuple[str, str]:
    """Two spellings: NFKC, format characters removed, line breaks → 「。」; spaced / squeezed."""
    s = unicodedata.normalize("NFKC", text or "")
    s = "".join(c for c in s if unicodedata.category(c) != "Cf")
    s = _CLAUSE_BREAK.sub("。", s)
    return _INLINE_SPACE.sub(" ", s), _INLINE_SPACE.sub("", s)


def credential_shape(text: str) -> str | None:
    """The first credential kind found in `text`, or None."""
    spaced, squeezed = _forms(text)
    raw = unicodedata.normalize("NFKC", text or "")
    for t in (raw, spaced, squeezed):
        if PRIVATE_KEY.search(t):
            return "private_key"
    for t in (raw, spaced):
        _, hits = privacy.redact_with_report(t, paths=True)
        kinds = sorted(k for k in hits if k in CRED_KINDS)
        if kinds:
            return kinds[0]
    for kind, pat in _VENDOR:
        if pat.search(squeezed):
            return kind
    return None


def inbound(text: str) -> Verdict:
    """§17.6 step 3: a credential-shaped value never crosses the tunnel. The message's intent is not judged."""
    kind = credential_shape(text)
    if kind:
        return Verdict(False, f"credential:{kind}", locate(text, kind))
    return Verdict(True)


def locate(text: str, kind: str | None = None) -> dict | None:
    """P424 #147: where in `text` the refused fragment is (privacy.where: line, column, length, a two-character hint)."""
    t = text or ""
    span = privacy.secret_at(t, {kind} if kind in CRED_KINDS else None) or privacy.secret_at(t)
    if span is None and kind == "private_key":
        m = PRIVATE_KEY.search(t)
        span = (kind, m.start(), m.end()) if m else None
    return privacy.where(t, span)


# ------------------------------------------------------------------ the host's own secrets

def _parse_env(body: str) -> list[tuple[str, str]]:
    out = []
    for line in body.splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if s.startswith("export "):
            s = s[7:].lstrip()
        k, sep, v = s.partition("=")
        if not sep:
            continue
        k, v = k.strip(), v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        elif " #" in v:
            v = v.split(" #", 1)[0].rstrip()
        out.append((k, v))
    return out


def _tokenish(v: str) -> bool:
    """A value from an env file that is worth indexing although its name does not say "secret": long, no spaces, letters and
    digits, not a plain URL or path."""
    if len(v) < WINDOW or any(c.isspace() for c in v):
        return False
    if v.startswith(("/", "~/", "./")) or (re.match(r"(?i)https?://", v) and "@" not in v):
        return False
    return bool(re.search(r"[A-Za-z]", v) and re.search(r"[0-9]", v))


class SecretIndex:
    """Hashes of windows of this host's secret values. `hits(text)` → does any window of a secret appear in text?"""

    def __init__(self, values=(), *, fragment_size=WINDOW):
        if not 8 <= fragment_size <= WINDOW:
            raise ValueError("secret fragment size")
        self._window = fragment_size
        self._minimum = min(MIN_SECRET, fragment_size)
        self._salt = secrets.token_bytes(16)
        self._set: set[bytes] = set()
        self._values: set[bytes] = set()  # salted normalized-value hashes, never plaintext
        self._lens: set[int] = set()
        self.count = 0
        self.complete = True
        self._source_proofs = []
        for v in values:
            self.add(v)

    def _h(self, s: str) -> bytes:
        return hashlib.blake2b(s.encode("utf-8", "surrogatepass"), digest_size=8, key=self._salt).digest()

    def add(self, value: str) -> None:
        if not isinstance(value, str):
            return
        v = "".join(value.split())
        if len(v) < self._minimum:
            return
        fingerprint = hashlib.blake2b(v.encode("utf-8", "surrogatepass"), digest_size=32, key=self._salt).digest()
        if fingerprint in self._values:
            return
        if self.count >= MAX_VALUES:
            self.complete = False
            return
        self._values.add(fingerprint)
        self.count += 1
        if len(v) < self._window:
            self._lens.add(len(v))
            self._set.add(self._h(v))
            return
        self._lens.add(self._window)
        for i in range(len(v) - self._window + 1):
            self._set.add(self._h(v[i:i + self._window]))

    def find(self, text: str) -> tuple[int, int] | None:
        """P424 #147: (start, end) in `text` as written of the first window of a known secret value, or None (found only in a
        squeezed / normalised spelling)."""
        if not self._set or not text:
            return None
        for i in range(len(text)):
            for n in sorted(self._lens):
                if i + n <= len(text) and self._h(text[i:i + n]) in self._set:
                    return i, i + n
        return None

    def hits(self, text: str) -> bool:
        if not self._set or not text:
            return False
        for t in {text, "".join(text.split()), unicodedata.normalize("NFKC", "".join(text.split()))}:
            for n in self._lens:
                for i in range(len(t) - n + 1):
                    if self._h(t[i:i + n]) in self._set:
                        return True
        return False

    def redact(self, text: str) -> tuple[str, int]:
        """Remove tokens containing indexed windows, retaining only salted hashes.

        If only a whitespace/Unicode-normalised spelling matches, remove the whole
        field rather than attempting an unsafe mapping back to the original bytes.
        """
        spans = []
        for token in re.finditer(r"\S+", text):
            if self.hits(token.group()):
                spans.append(token.span())
        if not spans:
            return ("<redacted>", 1) if self.hits(text) else (text, 0)
        for start, end in reversed(spans):
            text = text[:start] + "<redacted>" + text[end:]
        if self.hits(text):
            return "<redacted>", len(spans) + 1
        return text, len(spans)

    def __len__(self) -> int:
        return self.count

    def require_complete(self):
        """Outbound-only strict check; existing peer callers keep their previous semantics.

        Revalidate source bytes too: an old successful index must not conceal a
        later unreadable, replaced, created or changed source. Never expose paths.
        """
        if not self.complete:
            raise OSError('local_secret_scan_incomplete')
        for path, expected in self._source_proofs:
            try:
                os.lstat(path)
                if expected is None:
                    raise OSError('local_secret_scan_incomplete')
                with open(path, encoding='utf-8', errors='replace') as fh:
                    text = fh.read(MAX_FILE + 1)
                if len(text.encode('utf-8', 'replace')) > MAX_FILE or self._h(text) != expected:
                    raise OSError('local_secret_scan_incomplete')
            except FileNotFoundError:
                if expected is None:
                    continue
                raise OSError('local_secret_scan_incomplete') from None
            except OSError:
                raise OSError('local_secret_scan_incomplete') from None
        return self

    @classmethod
    def build(cls, environ=None, files=(), workdir: str | None = None, home: str | None = None,
              service_env: bool = True, *, fragment_size=WINDOW) -> "SecretIndex":
        """Index secret environment values and configured .env files as salted hashes; never retain raw credentials."""
        env = os.environ if environ is None else environ
        idx = cls(fragment_size=fragment_size)
        for k, v in env.items():
            if SECRET_NAME.search(k):
                idx.add(v)
        home = home or os.path.expanduser("~")
        paths = [os.path.join(home, ".env")]
        if workdir:
            paths += sorted(glob.glob(os.path.join(glob.escape(workdir), ".env*")))
        if service_env:
            try:
                from .provider_runtime import env_path
                paths.append(str(env_path()))
            except Exception:      # noqa: BLE001 — preserve peer semantics, surface incomplete state to outbound checks
                idx.complete = False
        paths += [os.path.expanduser(p) for p in files or () if isinstance(p, str)]
        seen = set()
        for p in paths:
            try:
                # lstat distinguishes a genuinely absent source from a present
                # unreadable source or a dangling link; isfile hides these errors.
                os.lstat(p)
            except FileNotFoundError:
                idx._source_proofs.append((p, None))
                continue
            except OSError:
                idx.complete = False
                continue
            try:
                rp = os.path.realpath(p)
                duplicate = rp in seen
                info = os.stat(rp)
                import stat
                if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_FILE:
                    idx.complete = False
                    continue
                seen.add(rp)
                with open(rp, encoding="utf-8", errors="replace") as fh:
                    body = fh.read(MAX_FILE + 1)
                if len(body.encode('utf-8', 'replace')) > MAX_FILE:
                    idx.complete = False
                    continue
                idx._source_proofs.append((p, idx._h(body)))
            except OSError:
                idx.complete = False
                continue
            if duplicate:
                continue  # every original alias was proved; only value indexing is deduplicated
            pairs = _parse_env(body)
            privacy.remember_env_names(k for k, _ in pairs)
            for k, v in pairs:
                if SECRET_NAME.search(k) or _tokenish(v):
                    idx.add(v)
        return idx


def _kw_norm(s: str) -> str:
    return _forms(s)[1].casefold()


def outbound(text: str, index: SecretIndex | None, never_tell_extra=()) -> Verdict:
    """§17.6 step 6. ok=False → not sent; a peer_question card tells the owner why (rule), never what matched."""
    if index is not None and index.hits(text or ""):
        at = index.find(text or "")
        return Verdict(False, "secret_fragment", privacy.where(text, ("secret_fragment", *at)) if at else None)
    kind = credential_shape(text)
    if kind:
        return Verdict(False, "private_key" if kind == "private_key" else f"credential:{kind}", locate(text, kind))
    squeezed = _kw_norm(text or "")
    for i, kw in enumerate(never_tell_extra or ()):
        if not isinstance(kw, str):
            continue
        k = _kw_norm(kw)
        if len(k) >= 2 and k in squeezed:
            return Verdict(False, f"never_tell:{i + 1}")
    return Verdict(True)


# ------------------------------------------------------------------ wrapping (§17.6 step 4)

def _escape_invisible(s: str) -> str:
    """json.dumps(ensure_ascii=False) escapes only C0 controls: also escape format characters (bidi overrides, zero-width)
    and the line / paragraph separators, so what the model reads is exactly what the JSON says."""
    def esc(c: str) -> str:
        n = ord(c)
        if n > 0xFFFF:                      # astral: a UTF-16 surrogate pair, as JSON requires
            n -= 0x10000
            return f"\\u{0xD800 + (n >> 10):04x}\\u{0xDC00 + (n & 0x3FF):04x}"
        return f"\\u{n:04x}"
    return "".join(esc(c) if unicodedata.category(c) in ("Cf", "Zl", "Zp", "Cc", "Cs", "Co") else c for c in s)


def wrap(friend_id: str, name: str, text: str) -> str:
    """The friend's message as untrusted data: one line of JSON {"from_friend":{"id","name"},"untrusted":true,"text"}."""
    body = json.dumps({"from_friend": {"id": str(friend_id), "name": str(name or "")}, "untrusted": True,
                       "text": str(text or "")}, ensure_ascii=False, separators=(",", ":"))
    return _escape_invisible(body)


