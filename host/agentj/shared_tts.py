"""Shared playback for paired cards and owner-approved voice previews."""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import io
import json
import os
import re
import time
import wave
from copy import deepcopy

from . import custom_tts, preferences as p, service, spoken, tts_http, voice, voice_engines

PROVIDERS = ("phone", "elevenlabs", "volcengine")
CREDENTIAL_BASENAME = ".env.read-aloud"
VOLC_APP = "VOLCENGINE_TTS_APP_ID"
VOLC_KEY = "VOLCENGINE_TTS_API_KEY"
CREDENTIAL_NAMES = frozenset(("ELEVENLABS_API_KEY", VOLC_KEY, "VOLCENGINE_TTS_ACCESS_KEY", VOLC_APP))
DEFAULT_VOICES = {
    # Public Infinity replacement for George, from the ElevenLabs default voice guide.
    "elevenlabs": ("6WwXjDDEMyNmFG95zycZ", "Eldrin"),
    "volcengine": ("zh_female_vv_uranus_bigtts", "Vivi"),
}
DEFAULT_MODELS = {"elevenlabs": "eleven_flash_v2_5", "volcengine": "seed-tts-2.0"}
MAX_TEXT = spoken.MAX_IN
CACHE_FILE = re.compile(r"[0-9a-f]{64}\.wav")
CHEAP = {
    "claude": re.compile(r"(?:^|-)haiku(?:-|$)", re.I),
    "codex": re.compile(r"(?:^|-)mini(?:-|$)", re.I),
    "opencode": re.compile(r"(?:^|[-.])(?:mini|lite|flash|haiku|nano)(?:[-.]|$)", re.I),
}
SETTINGS = ("voice.tts.shared_provider", "voice.tts.shared_compress", "voice.tts.shared_model")


def _legacy(prefs, provider):
    return p.get(prefs, "voice.tts.mode") == "cloud" and p.get(prefs, "voice.tts.provider") == provider


def credential_file():
    # Existing OS fences cover this preferences root, which is not a
    # service EnvironmentFile and is never loaded into a model process.
    return p.path().parent / CREDENTIAL_BASENAME


def _credentials():
    try:
        return service.private_env(credential_file(), CREDENTIAL_NAMES)
    except (service.ServiceError, RuntimeError):
        return {}


def _provider_key_name(provider, credentials):
    if provider == "volcengine" and credentials.get(VOLC_KEY):
        return VOLC_KEY
    return voice_engines.KEY_ENV[provider]


def provider_key(prefs, provider, credentials=None):
    if credentials is None:
        credentials = _credentials()
    return credentials.get(_provider_key_name(provider, credentials))


def _app_id(credentials):
    return credentials.get(VOLC_APP, "")


def configured(prefs, credentials=None):
    if credentials is None:
        credentials = _credentials()
    return ["phone"] + [provider for provider in PROVIDERS[1:]
                        if provider_key(prefs, provider, credentials)
                        and (provider != "volcengine" or credentials.get(VOLC_KEY) or _app_id(credentials))]


def valid_voice_id(provider, value):
    if not isinstance(value, str):
        return False
    if provider == "phone":
        return 0 < len(value) <= 160 and all(ord(c) >= 32 and ord(c) != 127 for c in value)
    if provider not in DEFAULT_VOICES:
        return False
    minimum = 8 if provider == "elevenlabs" else 2
    characters = r"[A-Za-z0-9_-]" if provider == "elevenlabs" else r"[A-Za-z0-9_.-]"
    return bool(re.fullmatch(rf"{characters}{{{minimum},80}}", value))


def _voice(prefs, provider):
    if provider == "phone":
        selected = p.get(prefs, "voice.tts.phone_voice", "")
        return {"id": selected, "name": selected}
    selected = p.get(prefs, f"voice.tts.{provider}_voice", "")
    name = p.get(prefs, f"voice.tts.{provider}_voice_name", "") if selected else ""
    if not selected and _legacy(prefs, provider):
        selected = p.get(prefs, "voice.tts.voice", "")
    if not selected and (found := (_imported().get(provider) or {}).get("voice")):
        selected, name = found["id"], found["name"]
    default, default_name = DEFAULT_VOICES[provider]
    return {"id": selected or default, "name": name or (default_name if not selected or selected == default else selected)}


def _provider(prefs, available):
    preferred = p.get(prefs, SETTINGS[0], "auto")
    if preferred != "auto":
        return preferred if preferred in available else "phone"
    if len(available) == 2:
        return available[1]
    legacy = next((provider for provider in available[1:] if _legacy(prefs, provider)), None)
    # The owner's own clone, found by the key import, beats the free voice; Chinese owners get Volcengine first.
    clones = [provider for provider in available[1:] if (_imported().get(provider) or {}).get("voice")]
    if p.get(prefs, "appearance.language", "zh") == "zh":
        clones.reverse()
    return legacy or next(iter(clones), "phone")


def _imported():
    from . import tts_import
    try:
        return tts_import.current()
    except (OSError, RuntimeError, ValueError):
        return {}


def compress(prefs):
    """Reply rewrite on/off; an owner who turned the old 播报 rewrite off keeps it off."""
    try:
        own = p.get(p.read()[1], SETTINGS[1])
    except (OSError, RuntimeError, p.ConfigError):
        own = None
    if own is None and p.get(prefs, "voice.tts.spoken", "auto") == "off":
        return False
    return p.get(prefs, SETTINGS[1], True)


def model_routes(host):
    """The native bound account's discovered catalogue, filtered to supported budget models."""
    agent = getattr(host, "agent", None)
    kind = getattr(agent, "kind", None)
    # A one-off Agents Relay workspace may have a different account from
    # the owner's default native CLI, which the fenced speech runner uses.
    if kind not in CHEAP or (getattr(agent, "cfg", None) or {}).get("_agentsrelay_provider"):
        return []
    rows = (getattr(agent, "usable_models", ()) if kind == "opencode"
            else getattr(agent, "models_cache", ()))
    out = []
    for row in rows or ():
        if not isinstance(row, dict):
            continue
        model = row.get("id")
        if (row.get("disabled") or not isinstance(model, str)
                or not re.fullmatch(r"[A-Za-z0-9_.:/@\[\]-]{1,100}", model)
                or not CHEAP[kind].search(model.rsplit("/", 1)[-1])):
            continue
        if kind == "opencode" and "/" not in model:
            continue
        efforts = row.get("efforts") or ()
        effort = ("low" if "low" in efforts or kind == "claude"
                  else "minimal" if "minimal" in efforts else None)
        out.append({"id": f"{kind}:{model}", "name": row.get("name") or model,
                    "kind": kind, "model": model, "effort": effort})
    return out


def selected_route(host, routes=None):
    if not compress(host.preferences):
        return None
    if routes is None:
        routes = model_routes(host)
    model = p.get(host.preferences, SETTINGS[2], "")
    if model:
        return next((route for route in routes if route["id"] == model), None)
    return next(iter(routes), None)


def _voice_view(prefs, provider, credentials):
    selected = _voice(prefs, provider)
    # Secret-card names and values belong to the service process. Guard against an
    # owner accidentally pasting one into a host voice metadata field.
    for field, value in selected.items():
        if _credential_metadata(value, credentials):
            selected[field] = ""
    return selected


def _credential_metadata(value, credentials):
    from . import privacy, peer_guard
    if not value or not isinstance(value, str):
        return False
    values = (_app_id(credentials), *credentials.values())
    return (privacy.owner_text(value) != value or peer_guard.SecretIndex(values, fragment_size=8).hits(value)
            or any(secret and len(secret) < 8 and value == secret for secret in values))


def _private_values(tts, credentials):
    # Only use these for filtering. They must never enable built-in providers.
    return {**credentials, **{"custom:" + name: os.environ[name] for name in custom_tts.header_names(tts.get("custom", {}))
                              if os.environ.get(name)}}


def public_legacy_prefs(tts, credentials):
    credentials = _private_values(tts, credentials)
    private_fields = {"custom", "command", "voice_hints", "text_prefix", "settings", "app_id", "key_env", "shared_model", "shared_provider",
                      "shared_compress", "elevenlabs_voice", "elevenlabs_voice_name", "volcengine_voice", "volcengine_voice_name"}
    return {key: value for key, value in tts.items()
            if key not in private_fields and not _credential_metadata(value, credentials)}


def _safe_hints(host, hints, credentials):
    # Check the same host secret inventory before sharing or saving a hint as before synthesis.
    safe = {k: v for k, v in hints.items() if not _credential_metadata(v, credentials)}
    values = set(filter(None, safe.values()))
    if values:
        try:
            guard_text("\n".join(sorted(values)), host.preferences, getattr(host, "agent_cfg", None),
                       credentials=credentials)
        except voice.SpeechError:
            return {}
    return safe


def custom_active(prefs):
    return bool(p.get(prefs, custom_tts.KEY)) or voice_engines.engine_of(prefs) == "local"


def view(host, *, credentials=None):
    prefs = host.preferences
    if credentials is None:
        credentials = _credentials()
    providers = configured(prefs, credentials)
    provider = _provider(prefs, providers)
    credentials = _private_values(p.get(prefs, "voice.tts", {}), credentials)
    routes = [row for row in model_routes(host)
              if not any(_credential_metadata(row[field], credentials) for field in ("id", "name"))]
    saved = p.get(prefs, SETTINGS[2], "")
    missing = bool(saved) and not any(row["id"] == saved for row in routes)
    speech = {}
    if custom_active(prefs):
        hints = p.get(prefs, "voice.tts.voice_hints", {})
        speech = {"command": True, "voice_hints": _safe_hints(host, hints, credentials)}
    elif _legacy_reply(prefs, providers):
        speech = {"legacy_reply": True}
    return {"providers": providers, "provider": provider, "voice": _voice_view(prefs, provider, credentials),
            **speech,
            "compress": compress(prefs),
            "imported": [{"provider": k, "source": v["source"]} for k, v in sorted(_imported().items())],
            "models": [{"id": row["id"], "name": row["name"]} for row in routes],
            "model": "" if missing else saved,
            **({"model_unavailable": True} if missing else {})}


def _legacy_reply(prefs, providers):
    if len(providers) != 1 or p.get(prefs, "voice.tts.mode", "phone") == "phone":
        return False
    try:
        if credential_file().exists():
            return False
        overrides = p.read()[1]
    except (OSError, RuntimeError, p.ConfigError):
        return False
    return all(p.get(overrides, key) is None for key in SETTINGS)


def may_save(host, key, value):
    if key == "voice.tts.voice_hints":
        credentials = _credentials()
        return (custom_active(host.preferences) and p.voice_hints_ok(value)
                and _safe_hints(host, value, credentials) == value)
    if key == SETTINGS[0]:
        return value in ("auto", *configured(host.preferences))
    if key == SETTINGS[2]:
        return not value or any(row["id"] == value for row in model_routes(host))
    return True


def _synthesis_config(prefs, provider, voice_id, credentials):
    cfg = deepcopy(prefs)
    tts = cfg.setdefault("voice", {}).setdefault("tts", {})
    selected = voice_id or _voice(prefs, provider)["id"]
    if not valid_voice_id(provider, selected) or _credential_metadata(selected, credentials):
        raise voice.SpeechError("not_ready")
    key_name = _provider_key_name(provider, credentials)
    model = (p.get(prefs, "voice.tts.model") if _legacy(prefs, provider) and key_name != VOLC_KEY
             else DEFAULT_MODELS[provider])
    if provider == "volcengine" and not selected.startswith("S_") and model.startswith("seed-icl-"):
        model = model.replace("seed-icl-", "seed-tts-", 1)
    rate = tts.get("rate", 1.0)
    if provider == "elevenlabs" and not 0.7 <= rate <= 1.2:
        rate = 1.0
    tts.update(mode="cloud", provider=provider, voice=selected, model=model, rate=rate, text_prefix={},
               key_env=key_name,
               app_id=_app_id(credentials) if provider == "volcengine" else "")
    return cfg


def _audio_dir(st):
    return st.root / "voice" / "audio"


@contextlib.contextmanager
def _cache_lock(st, name):
    parent = st.root / "voice"
    parent.mkdir(mode=0o700, exist_ok=True)
    if parent.is_symlink():
        raise OSError("invalid_read_aloud_cache")
    fd = os.open(parent / name, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _read(path):
    audio = spoken.private_read(path, voice.MAX_AUDIO)
    return audio if audio and audio.startswith(b"RIFF") else None


def clear(st):
    """Serialize with generation; remove only this feature's cache entries."""
    with _cache_lock(st, "audio.lock"), _cache_lock(st, "shared-spoken.lock"):
        for directory, pattern in ((_audio_dir(st), CACHE_FILE),
                                   (st.root / "voice" / "shared-spoken", re.compile(r"[0-9a-f]{64}\.json"))):
            if directory.is_dir() and not directory.is_symlink():
                for path in directory.iterdir():
                    if pattern.fullmatch(path.name):
                        path.unlink(missing_ok=True)


def _parts(text, limit):
    while len(text) > limit:
        # Split close to, and never later than, the engine's character limit.
        boundary = max(text.rfind(separator, limit // 2, limit) for separator in "。！？.!?\n ")
        at = boundary + 1 if boundary >= 0 else limit
        yield text[:at]
        text = text[at:]
    if text.strip():
        yield text


def _synthesize(text, cfg, source, key, *, http=None, timeout=60, **context):
    def generate(part, left):
        if http:
            route, hint = http
            return tts_http.synthesize(route, part, context["card_kind"], hint, context["trigger"], left)
        return voice.synthesize(part, cfg, timeout=left, source=source, provider_key=key, **context)

    parts = list(_parts(text, 4000))
    if len(parts) == 1:
        return generate(parts[0], timeout)
    pcm = bytearray()
    rate = None
    deadline = time.monotonic() + timeout
    for part in parts:
        left = deadline - time.monotonic()
        if left <= 0:
            raise voice.SpeechError("network")
        audio = generate(part, left)
        with wave.open(io.BytesIO(audio), "rb") as wav:
            if wav.getnchannels() != 1 or wav.getsampwidth() != 2 or (rate and wav.getframerate() != rate):
                raise voice.SpeechError("engine")
            rate = wav.getframerate()
            pcm.extend(wav.readframes(wav.getnframes()))
            if len(pcm) > voice.MAX_AUDIO - 44:
                raise voice.SpeechError("too_long")
    return voice._pcm_wav(pcm, rate)


def custom_audio(st, text, prefs, source, kind, trigger):
    # Routes and keys can change outside Agent J. Never reuse the shared cloud cache.
    if not custom_active(prefs):
        raise voice.SpeechError("custom_tts")
    if not isinstance(text, str) or not text.strip():
        raise voice.SpeechError("empty")
    if len(text) > MAX_TEXT:
        raise voice.SpeechError("too_long")
    guard_text(text, prefs, source)
    route, hint = custom_tts.select(prefs, kind)
    if hint:
        guard_text(hint, prefs, source)
    http = None
    timeout = route.get("timeout", 30) if route else 60
    if route.get("type") == "http":
        http = (route, hint)
    elif route:
        prefs = deepcopy(prefs)
        prefs["voice"]["tts"].update(mode="host", provider="command", command=route["command"],
                                      command_timeout=timeout, voice_hints={kind: hint})
    t0 = time.monotonic()
    try:
        audio = _synthesize(text, prefs, source, None, card_kind=kind, trigger=trigger, http=http, timeout=timeout)
    except Exception:
        raise voice.SpeechError("custom_tts") from None
    voice_engines.record(st, seconds=time.monotonic() - t0, engine="custom" if route else "local",
                         chars=len(text), lang=spoken.lang_of(text))
    return audio


def render(st, text, prefs, *, source=None, provider=None, voice_id=None):
    """Raw text → shared provider WAV. Pay only on miss; guard hits as another disclosure."""
    credentials = _credentials()
    available = configured(prefs, credentials)
    provider = provider or _provider(prefs, available)
    if provider == "phone" or provider not in available:
        raise voice.SpeechError("missing_key" if provider in DEFAULT_VOICES else "not_ready")
    if not isinstance(text, str) or not text.strip():
        raise voice.SpeechError("empty")
    if len(text) > MAX_TEXT:
        raise voice.SpeechError("too_long")
    cfg = _synthesis_config(prefs, provider, voice_id, credentials)
    tts = cfg["voice"]["tts"]
    _, settings = voice.tts_options(cfg)
    key = hashlib.sha256(json.dumps([text, provider, tts["voice"], tts["model"], tts["rate"],
                                    settings], sort_keys=True).encode()).hexdigest()
    with _cache_lock(st, "audio.lock"):
        # Recheck credentials after waiting for another generation or clear.
        if _credentials() != credentials:
            raise voice.SpeechError("not_ready")
        guard_text(text, prefs, source, credentials=credentials)
        path = _audio_dir(st) / f"{key}.wav"
        path.parent.mkdir(mode=0o700, exist_ok=True)
        if path.parent.is_symlink():
            raise voice.SpeechError("not_ready")
        if (cached := _read(path)) is not None:
            return cached, True
        t0 = time.monotonic()
        audio = _synthesize(text, cfg, source, provider_key(prefs, provider, credentials))
        st.write_private(path, audio)
        voice_engines.record(st, seconds=time.monotonic() - t0, engine=provider, chars=len(text),
                             lang=spoken.lang_of(text))
        return audio, False


def guard_text(text, prefs, source, *, credentials=None):
    from . import peer_guard
    if credentials is None:
        credentials = _credentials()
    index = peer_guard.SecretIndex(fragment_size=8)
    for value in _private_values(p.get(prefs, "voice.tts", {}), credentials).values():
        # Even a partial value is inappropriate in the provider request or in audio.
        index.add(value)
        if len(value) < 8 and value in text:
            raise voice.SpeechError("unsafe_text")
    if not peer_guard.outbound(text, index).ok:
        raise voice.SpeechError("unsafe_text")
    return voice._outbound_speech(text, source)


def reply_script(st, text, prefs, route, *, source=None):

    """Reply-only compression via the existing tool-less fenced runner and private script cache."""
    cfg = deepcopy(prefs)
    if not route or not compress(prefs):
        return spoken.script(st, text, cfg, None)
    guard_text(text, prefs, source)
    with _cache_lock(st, "shared-spoken.lock"):
        result = spoken.script(st, text, cfg, route["kind"], selected=(route["model"], route["effort"]),
                               review=lambda value: guard_text(value, prefs, source))
    guard_text(result["text"], prefs, source)
    if result["spoken"] and not result["cached"]:
        voice_engines.record(st, seconds=0, engine="phone", chars=0, lang=result["lang"], rewrite=result)
    return result
