"""Owner voice selection and short previews over the existing local elevate socket."""
from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import os
import unicodedata
from pathlib import Path

from . import application_ingress, display_privacy, elevate, peer_guard, preferences, provenance, shared_tts, voice, voice_engines
from .state import State

PROVIDERS = shared_tts.PROVIDERS
MAX_TEXT = 120
MAX_AUDIO = 2 * 1024 * 1024
PHONE_HINT = "在遥控器点喇叭试听这台设备的系统音色 / Tap the speaker on the remote to hear a voice from that device."


def add_parser(sub):
    tts = sub.add_parser("tts", help="朗读音色的查询、试听和设置 / list, preview and choose read-aloud voices")
    noun = tts.add_subparsers(required=True).add_parser("voice")
    actions = noun.add_subparsers(dest="voice_action", required=True)
    listing = actions.add_parser("list", help="查询已配置服务商的可选音色 / list voices from configured providers")
    listing.add_argument("--provider", choices=PROVIDERS)
    change = actions.add_parser("set", help="保存主人选中的音色 / save the owner's chosen voice")
    change.add_argument("--provider", choices=PROVIDERS, required=True)
    change.add_argument("--voice", required=True, help="声音 ID（系统音色填名称或 URI，留空恢复默认）/ voice ID, system voice name or URI")
    change.add_argument("--name", help="显示名称 / display name")
    preview = actions.add_parser("preview", help="用指定音色读一句短句 / synthesize one short sample with a voice")
    preview.add_argument("--provider", choices=PROVIDERS[1:], required=True)
    preview.add_argument("--voice", required=True)
    preview.add_argument("--say", required=True, help="试听文字，最多 120 字符 / up to 120 characters")
    preview.add_argument("--out", required=True, help="一个尚未存在的 WAV 路径 / a new WAV file")
    preview.add_argument("--confirm", action="store_true", help="主人已同意发给该服务商并可能付费 / owner agreed to provider use and possible charges")
    for action in (listing, change, preview):
        action.set_defaults(fn=command)


def failure(code):
    return {"ok": False, "error": code}


def execute(args):
    action = args.voice_action
    req = {"t": "tts_voice", "action": action, "provider": args.provider}
    if action == "set":
        req.update(voice=args.voice, name=args.name)
    elif action == "preview":
        if not args.confirm:
            return failure("confirm_required")
        target = Path(args.out).expanduser().absolute()
        if target.suffix.lower() != ".wav" or os.path.lexists(target) or not target.parent.is_dir():
            return failure("new_wav_required")
        req.update(voice=args.voice, say=args.say, confirm=True)
    result = elevate.client_request(State(), req, timeout=90 if action == "preview" else 30)
    if not isinstance(result, dict) or result.get("result") == "unavailable":
        return failure("host_unavailable")
    if not result.get("ok") or action != "preview":
        return result
    try:
        encoded = result.get("audio_b64")
        if not isinstance(encoded, str) or len(encoded) > 4 * ((MAX_AUDIO + 2) // 3):
            return failure("invalid_audio")
        audio = base64.b64decode(encoded, validate=True)
        if not wav(audio):
            return failure("invalid_audio")
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(audio)
        except OSError:
            target.unlink(missing_ok=True)
            raise
    except ValueError:
        return failure("invalid_audio")
    except OSError:
        return failure("cannot_write")
    return {"ok": True, "audio": str(target), "cached": result.get("cached") is True}


def command(args):
    result = execute(args)
    print(json.dumps(result, ensure_ascii=False))
    raise SystemExit(0 if result.get("ok") else 1)


def wav(audio):
    return (isinstance(audio, bytes) and 12 < len(audio) <= MAX_AUDIO
            and audio[:4] == b"RIFF" and audio[8:12] == b"WAVE")


def owner(host):
    actor = application_ingress.actor(host)
    if actor == "terminal":
        return True
    agent = host.agent
    if actor == "task_local":           # the owner's request from their other paired device
        return provenance.same_owner_turn(agent)
    return (actor == "native" and not getattr(getattr(agent, "cur_send", None), "hook_notice", None)
            and provenance.owner_turn_contract(agent) in ("direct_owner_turn", "verified_owner_channel"))


def metadata(value, limit):
    return (isinstance(value, str) and len(value) <= limit and value == value.strip()
            and not any(unicodedata.category(char) in ("Cc", "Cf", "Cs", "Zl", "Zp") for char in value))


def catalog(host, provider):
    if provider == "phone":
        return {"ok": True, "provider": provider, "voices": [], "hint": PHONE_HINT}
    keys = scoped_keys(host.preferences)
    if provider == "elevenlabs":
        result = voice_engines.list_elevenlabs(keys[0], include_labels=True)
    else:
        result = voice_engines.voices(host.st, provider)
    if not result.get("ok"):
        why = result.get("error")
        return failure(why if why in ("missing_key", "key_invalid", "network") else "provider_error")
    public = public_check(host, keys)

    clones = (shared_tts._imported().get(provider) or {}).get("clones") or []
    if provider == "volcengine":
        # Volcengine has no voice listing; the owner's clone found by the key import goes on top.
        result["voices"] = [{**c, "own_clone": True} for c in clones] + result["voices"]
    first = [c["id"] for c in clones]
    result["voices"].sort(key=lambda r: first.index(r.get("id")) if r.get("id") in first else len(first))
    voices = []
    for row in result["voices"]:
        vid, name = row.get("id"), row.get("name") or row.get("id")
        if (shared_tts.valid_voice_id(provider, vid) and metadata(name, 60)
                and public(vid) and public(name)):
            item = {"id": vid, "name": name, "own_clone": row.get("own_clone") is True}
            for label in ("language", "gender", "accent", "description", "use_case"):
                value = (row.get("labels") or {}).get(label)
                if metadata(value, 60) and public(value):
                    item[label] = value
            voices.append(item)
    out = {"ok": True, "provider": provider, "voices": voices}
    if provider == "volcengine":
        out["hint"] = "已有的克隆音色可在豆包语音控制台查看 / Find an existing clone's Voice ID in the Volcengine speech console."
    return out


def public_check(host, keys=None):
    index = display_privacy.index(host).require_complete()
    scoped = peer_guard.SecretIndex(keys or scoped_keys(host.preferences), fragment_size=8)
    return lambda value: not scoped.hits(value) and peer_guard.outbound(value, index).ok


def summary(host):
    """The default provider and voice for `voice list` without a provider; voice metadata passes the catalog checks."""
    view = shared_tts.view(host)
    public = public_check(host)
    voice_row = {k: v for k, v in view["voice"].items() if isinstance(v, str) and metadata(v, 80) and public(v)}
    return {"ok": True, "providers": view["providers"], "provider": view["provider"], "voice": voice_row,
            "imported": view["imported"]}


def scoped_keys(prefs):
    return tuple(shared_tts.provider_key(prefs, provider) for provider in PROVIDERS[1:])


def check_metadata(host, values):
    for value in values:
        if value:
            shared_tts.guard_text(value, host.preferences, host.agent_cfg)


async def set_voice(host, provider, vid, name):
    if provider == "phone":
        changes = {"voice.tts.shared_provider": provider, "voice.tts.phone_voice": vid}
        name = vid
    else:
        name = name or vid
        changes = {"voice.tts.shared_provider": provider, f"voice.tts.{provider}_voice": vid,
                   f"voice.tts.{provider}_voice_name": name}

    async def build():
        if not owner(host):
            return failure("owner_required")
        if provider not in shared_tts.configured(host.preferences):
            return failure("provider_not_configured")
        raw, _ = preferences.read()
        for key, value in changes.items():
            raw = preferences.edit(raw, key, value)
        candidate = preferences.validate(preferences.parse(raw))
        # Only these fields may land. An unrelated unreviewed edit may be on disk.
        before = dict(preferences.flatten(host.preferences))
        after = dict(preferences.flatten(candidate))
        if any(before.get(k) != after.get(k) for k in (before.keys() | after.keys()) - changes.keys()):
            return failure("preferences_changed")
        return raw

    result = await host.apply_preferences(build=build)
    if not result.get("ok"):
        why = result.get("error")
        return failure(why if why in ("owner_required", "provider_not_configured", "preferences_changed") else "settings_rejected")
    return {"ok": True, "provider": provider, "voice": {"id": vid, "name": name}}


async def handle(host, req):
    if not owner(host):
        return failure("owner_required")
    action, provider = req.get("action"), req.get("provider")
    if action == "list":
        from . import tts_import
        with contextlib.suppress(Exception):  # A failed import never blocks the listing.
            await asyncio.to_thread(tts_import.run, host)
    configured = shared_tts.configured(host.preferences)
    if action == "list" and provider is None:
        try:
            return await application_ingress.run(host, summary, host)
        except application_ingress.Expired:
            return failure("owner_required")
    if action not in ("list", "set", "preview") or provider not in PROVIDERS:
        return failure("invalid_request")
    if provider not in configured:
        return failure("provider_not_configured")
    try:
        if action == "list":
            return await application_ingress.run(host, catalog, host, provider)
        vid, name = req.get("voice"), req.get("name")
        if provider == "phone":
            valid_id = metadata(vid, 160)
        else:
            valid_id = isinstance(vid, str) and shared_tts.valid_voice_id(provider, vid)
        if not valid_id or (name is not None and not metadata(name, 80)):
            return failure("invalid_voice")
        await application_ingress.run(host, check_metadata, host, (vid, name))
        if action == "set":
            return await set_voice(host, provider, vid, name)
        if provider == "phone":
            return failure("phone_only")
        if req.get("confirm") is not True:
            return failure("confirm_required")
        say = req.get("say")
        if not isinstance(say, str) or not say.strip() or len(say) > MAX_TEXT:
            return failure("invalid_preview_text")
        if getattr(host, "_tts_voice_preview", False):
            return failure("busy")
        host._tts_voice_preview = True
        try:
            audio, cached = await application_ingress.run(host, shared_tts.render, host.st, say, host.preferences,
                                                         source=host.agent_cfg, provider=provider, voice_id=vid)
        finally:
            host._tts_voice_preview = False
        if not owner(host):
            return failure("owner_required")
        if not wav(audio):
            return failure("invalid_audio")
        return {"ok": True, "audio_b64": base64.b64encode(audio).decode("ascii"), "cached": cached}
    except application_ingress.Expired:
        return failure("owner_required")
    except Exception as exc:  # Provider bodies, configuration input and text stay in the host.
        return failure(voice.speech_error(exc).why)
