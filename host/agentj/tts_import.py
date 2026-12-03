"""0.30.88: read-aloud keys the owner already has → Agent J's read-aloud key file, so nobody types a key twice.

Order: the read-aloud file itself (a provider already there is left alone) → the old 播报 setting (voice.tts cloud and
its key name in this service's environment) → this service's environment → the work folder's .env, the .env of the default work
folder (coding in the home folder), ~/.env, environment.d, the systemd user manager, the owner's extra key files (keys_found's no-follow walk).
One-time migration: the first scan after the upgrade records which values exist; later scans only retry those, so a
key that appears afterwards (an Agent can write a .env) is never copied without the owner's key card.
A candidate is copied only after a check that costs nothing (ElevenLabs voice list, Volcengine empty request) or, to
pick the account that owns a cloned voice, one character. Values reach only the provider and the 0600 file; the audit
holds source paths, variable names and times. The owner's own clone already used by a workflow becomes the default.
"""
from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import os
import re
import secrets
import time
import urllib.error
import urllib.request
import uuid

from . import diskq, keys_found, preferences as p, shared_tts, spoken, voice, voice_engines
from .service import tilde

EL_KEYS = ("ELEVENLABS_API_KEY", "ELEVEN_API_KEY", "XI_API_KEY")
# (key, App ID) → stored as VOLCENGINE_TTS_ACCESS_KEY + VOLCENGINE_TTS_APP_ID; no App ID = a speech-console API key.
VOLC_PAIRS = (("VOLCENGINE_TTS_API_KEY", None), ("VOLCENGINE_TTS_ACCESS_KEY", "VOLCENGINE_TTS_APP_ID"),
              ("VOLCENGINE_TTS_ACCESS_KEY", "VOLCENGINE_TTS_APPID"), ("VOLCENGINE_ACCESS_KEY", "VOLCENGINE_APPID"),
              ("VOLCENGINE_ACCESS_TOKEN", "VOLCENGINE_APPID"), ("VOLCENGINE_ACCESS_KEY", "VOLCENGINE_APP_ID"),
              ("VOLCENGINE_VOICE_CLONE_ACCESS_KEY", "VOLCENGINE_VOICE_CLONE_APPID"), ("VOLCENGINE_SPEECH_API_KEY", None))
VOICE_NAME = {"elevenlabs": re.compile(r"(?:^|_)ELEVEN(?:LABS)?_(?:\w+_)?VOICE_ID(?:_[A-Z]{2})?$"),
              "volcengine": re.compile(r"^VOLC(?:ENGINE)?_(?:\w+_)?(?:SPEAKER(?:_ID)?|VOICE_ID|VOICE_TYPE)$")}
PRIMARY = {"elevenlabs": "ELEVENLABS_VOICE_ID", "volcengine": "VOLCENGINE_SPEAKER_ID"}
VOLC_ID, VOLC_APP = "VOLCENGINE_TTS_ACCESS_KEY", "VOLCENGINE_TTS_APP_ID"
RESCAN = 600
MAX_CHECKS = 8
MAX_HINTS = 4
BUDGET = 25                     # seconds of provider checks per scan
KEY_RE = re.compile(r"[\x21-\x7e]{8,256}")
APP_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")


class Unreadable(Exception):
    pass


def meta_file():
    return shared_tts.credential_file().with_name(".read-aloud-import.json")


def load(strict=False):
    """The audit. A file that exists but cannot be read is not an empty audit: strict callers stop (fail closed)."""
    path = meta_file()
    if not os.path.lexists(path):
        return {}
    raw = spoken.private_read(path, 256 * 1024)
    try:
        data = json.loads(raw) if raw is not None else None
    except ValueError:
        data = None
    if not isinstance(data, dict):
        if strict:
            raise Unreadable
        return {}
    return data


def _save(data):
    path = meta_file()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_name(path.name + "." + secrets.token_hex(4))
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, ensure_ascii=False, sort_keys=True)
            f.flush()
            diskq.fsync(f.fileno())
        os.replace(tmp, path)
        diskq.settle(path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def _fp(data, value):
    salt = data.setdefault("salt", secrets.token_hex(16))
    return hmac.new(salt.encode(), value.encode(), hashlib.sha256).hexdigest()[:24]


def sources(host):
    """[(label, kind, {NAME: value})] in lookup order. The values stay inside this module."""
    out, seen = [], set()
    tts = p.get(host.preferences, "voice.tts") or {}
    if tts.get("mode") == "cloud" and tts.get("provider") in shared_tts.DEFAULT_VOICES:
        name, provider = tts.get("key_env") or "", tts["provider"]
        canonical = ("ELEVENLABS_API_KEY" if provider == "elevenlabs" else
                     "VOLCENGINE_TTS_API_KEY" if name == "VOLCENGINE_TTS_API_KEY" else VOLC_ID)
        values = {canonical: os.environ[name]} if os.environ.get(name) else {}
        if tts.get("app_id"):
            values[VOLC_APP] = tts["app_id"]
        if tts.get("voice"):
            values[PRIMARY[provider]] = tts["voice"]
        out.append(("播报设置 / read-aloud setting", "legacy", values))
    out.append(("环境变量 / environment", "env", dict(os.environ)))
    work = (getattr(host, "agent_cfg", None) or {}).get("dir") or ""
    home = os.path.expanduser("~")
    root = os.path.realpath(str(host.st.root)) + os.sep

    def files(paths):
        for path in paths:
            path = os.path.normpath(path) if path else ""
            if not path or path in seen or path.startswith(root) or os.path.basename(path) == shared_tts.CREDENTIAL_BASENAME:
                continue
            seen.add(path)
            with contextlib.suppress(keys_found.Unsafe, OSError, UnicodeError):
                out.append((tilde(path), "file", keys_found.parse(keys_found.read_file(path))))

    files([os.path.join(work, ".env") if work else "", os.path.join(home, "coding", ".env"), os.path.join(home, ".env")])
    # The keys page's own sources: environment.d, the systemd user manager, the owner's extra key files.
    for src in keys_found.sources(host, str(shared_tts.credential_file())):
        if src.get("values") and src.get("path", "") not in seen:
            seen.add(src.get("path", ""))
            out.append((src["label"], src["kind"], src["values"]))
    return out


def voice_hints(srcs, provider):
    """Voice IDs a workflow already uses for this provider, the conventional variable first."""
    hits = []
    for _, _, values in srcs:
        for name, value in values.items():
            if VOICE_NAME[provider].search(name) and shared_tts.valid_voice_id(provider, value):
                hits.append((name != PRIMARY[provider], value))
    return list(dict.fromkeys(v for _, v in sorted(hits, key=lambda h: h[0])))[:MAX_HINTS]


def candidates(srcs, provider):
    out = []
    for label, kind, values in srcs:
        if provider == "elevenlabs":
            out += [(label, kind, {"ELEVENLABS_API_KEY": values[n]}, (n,)) for n in EL_KEYS
                    if KEY_RE.fullmatch(values.get(n) or "")]
            continue
        for key, app in VOLC_PAIRS:
            if KEY_RE.fullmatch(values.get(key) or "") and (app is None or APP_RE.fullmatch(values.get(app) or "")):
                stored = ({"VOLCENGINE_TTS_API_KEY": values[key]} if app is None
                          else {VOLC_ID: values[key], VOLC_APP: values[app]})
                out.append((label, kind, stored, tuple(n for n in (key, app) if n)))
    return out


# The Volcengine speech model and its voice-clone twin of the same generation (shared_tts maps the other way).
_TTS_MODEL = "seed-tts-2.0"
_CLONE_MODEL = _TTS_MODEL.replace("seed-tts-", "seed-icl-", 1)

def _volc(stored, speaker, text, timeout=8):
    """→ provider code; 45002001 = signed in, nothing to read (free); 0 = this account may use the speaker."""
    modern = "VOLCENGINE_TTS_API_KEY" in stored
    headers = {"X-Api-Resource-Id": _CLONE_MODEL if speaker.startswith("S_") else _TTS_MODEL,
               "X-Api-Request-Id": str(uuid.uuid4()), "Content-Type": "application/json"}
    if modern:
        headers["X-Api-Key"] = stored["VOLCENGINE_TTS_API_KEY"]
    else:
        headers.update({"X-Api-App-Key": stored[VOLC_APP], "X-Api-Access-Key": stored[VOLC_ID]})
    body = json.dumps({"user": {"uid": "agentj"}, "req_params": {
        "text": text, "speaker": speaker, "audio_params": {"format": "pcm", "sample_rate": 24000}}}).encode()
    req = urllib.request.Request(voice.TTS_VOLC_URL, data=body, headers=headers, method="POST")
    try:
        with urllib.request.build_opener(_NoRedirect).open(req, timeout=timeout) as r:
            first = r.read(4096).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return "invalid" if e.code in (401, 403) else "error"
    except OSError:
        return "network"
    m = re.search(r'"code"\s*:\s*(\d+)', first)
    return int(m[1]) if m else "error"


SIGNED_IN, SPOKE = 45002001, (0, 3000)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def check(provider, stored, hints):
    """→ ("ok", voices, owned_hint) | ("invalid"|"network", ...). Voices: [{id,name,own_clone}] owner clones first."""
    if provider == "elevenlabs":
        r = voice_engines.list_elevenlabs(stored["ELEVENLABS_API_KEY"])
        if not r.get("ok"):
            return ("invalid" if r.get("error") == "key_invalid" else "network"), [], None
        rows = r["voices"]
        own = [h for h in hints if any(v["id"] == h and v["own_clone"] for v in rows)]
        order = {h: i for i, h in enumerate(own)}
        rows.sort(key=lambda v: (v["id"] not in order, order.get(v["id"], 0), not v["own_clone"]))
        return "ok", rows[:100], (own or [None])[0]
    code = _volc(stored, shared_tts.DEFAULT_VOICES["volcengine"][0], "")
    if code != SIGNED_IN:
        # Only the documented "signed in, nothing to read" answer proves the key; anything else is not copied.
        return ("network" if code in ("network", "error") else "invalid"), [], None
    owned = next((h for h in hints if h.startswith("S_") and _volc(stored, h, "嗯") in SPOKE), None)
    return "ok", ([{"id": owned, "name": "我的克隆声 / My clone", "own_clone": True}] if owned else []), owned


def _write(stored):
    """All names in one replace of the read-aloud file (no half-written Volcengine pair)."""
    from .elevate import _secret_bytes, write_secret
    path = shared_tts.credential_file()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        text = path.read_text("utf-8") if not path.is_symlink() else None
    except FileNotFoundError:
        text = ""
    if text is None:
        raise OSError("read-aloud key file is a symlink")
    for name, value in stored.items():
        text = _secret_bytes({"mode": "env", "key": name}, value.encode(), lambda: text).decode()
    write_secret({"mode": "file", "path": str(path)}, bytearray(text.encode()))


def run(host, *, force=False):
    """Import every provider not yet in the read-aloud file. → {provider: entry} imported this time."""
    with shared_tts._cache_lock(host.st, "import.lock"):
        try:
            data = load(strict=True)
        except Unreadable:
            host.st.log("tts_import", result="meta_unreadable")
            return {}
        now = time.time()
        if not force and now - data.get("scanned", 0) < RESCAN:
            return {}
        data["scanned"] = now
        credentials = shared_tts._credentials()
        have = shared_tts.configured(host.preferences, credentials)
        wanted = [pv for pv in shared_tts.PROVIDERS[1:]
                  if pv not in have and pv not in data.get("removed", {})]
        done, checks, deadline = {}, 0, time.monotonic() + BUDGET
        srcs = sources(host) if wanted else []
        rejected = set(data.get("rejected", []))
        key = lambda stored: _fp(data, "\0".join(f"{k}={v}" for k, v in sorted(stored.items())))
        if "snapshot" not in data:
            # First scan after the upgrade: these are the keys the owner already had.
            data["snapshot"] = {"at": int(now), "fps": sorted({key(c[2]) for pv in shared_tts.PROVIDERS[1:]
                                                               for c in candidates(srcs, pv)})}
        allowed = set(data["snapshot"].get("fps") or ())
        for provider in wanted:
            hints = voice_hints(srcs, provider)
            tried = set()
            # Volcengine: an account that owns the workflow's clone beats the first one that signs in.
            best = None
            for label, kind, stored, names in candidates(srcs, provider):
                fp = key(stored)
                if (fp not in allowed or fp in rejected or fp in tried or checks >= MAX_CHECKS
                        or time.monotonic() > deadline or any(credentials.get(n) for n in stored)):
                    continue
                tried.add(fp)
                checks += 1
                status, voices, owned = check(provider, stored, hints)
                if status == "invalid":
                    rejected.add(fp)
                if status != "ok":
                    continue
                if best is None or (owned and not best[5]):
                    best = (label, kind, stored, names, voices, owned)
                if owned or provider == "elevenlabs" or not hints:
                    break
            if best is None:
                continue
            label, kind, stored, names, voices, owned = best
            _write(stored)
            default = next((v for v in voices if v["id"] == owned), None)
            entry = {"source": label, "kind": kind, "names": list(names), "stored": sorted(stored),
                     "at": int(now), "fp": {k: _fp(data, v) for k, v in stored.items()},
                     "voice": {"id": default["id"], "name": default["name"] or default["id"]} if default else None,
                     "clones": [{"id": v["id"], "name": v["name"]} for v in voices if v["own_clone"]][:8]}
            data.setdefault("providers", {})[provider] = done[provider] = entry
            host.st.log("tts_import", engine=provider, kind=kind, keys=",".join(names), result="ok")
        data["rejected"] = sorted(rejected)[-64:]
        _save(data)
        return done


def current(prefs=None, credentials=None):
    """Imported entries whose values are still the ones in the read-aloud file."""
    data = load()
    if credentials is None:
        credentials = shared_tts._credentials()
    out = {}
    providers = data.get("providers")
    for provider, entry in (providers.items() if isinstance(providers, dict) else ()):
        if provider not in shared_tts.DEFAULT_VOICES or not _valid(entry):
            continue
        fps = entry["fp"]
        if all(credentials.get(k) and hmac.compare_digest(_fp(data, credentials[k]), f) for k, f in fps.items()):
            out[provider] = entry
    return out


def _valid(entry):
    def voice(v):
        return isinstance(v, dict) and all(isinstance(v.get(k), str) for k in ("id", "name"))
    return (isinstance(entry, dict) and isinstance(entry.get("source"), str)
            and isinstance(entry.get("fp"), dict) and entry["fp"]
            and all(isinstance(k, str) and isinstance(v, str) for k, v in entry["fp"].items())
            and isinstance(entry.get("stored"), list) and all(isinstance(n, str) for n in entry["stored"])
            and (entry.get("voice") is None or voice(entry["voice"]))
            and isinstance(entry.get("clones", []), list) and all(voice(c) for c in entry.get("clones", [])))


def remove(host, provider):
    """The owner's one-tap removal: drop the copied names and never import this provider again by itself."""
    from . import keys
    with shared_tts._cache_lock(host.st, "import.lock"):
        try:
            data = load(strict=True)
        except Unreadable:
            # Still record the owner's choice, with an empty snapshot: a rewrite must not re-open the first scan.
            data = {"snapshot": {"at": int(time.time()), "fps": []}}
        entry = current().get(provider)
        if entry:
            for name in entry["stored"]:
                keys.delete_name(name, str(shared_tts.credential_file()))
        (data.get("providers") or {}).pop(provider, None)
        data.setdefault("removed", {})[provider] = int(time.time())
        _save(data)
        return bool(entry)
