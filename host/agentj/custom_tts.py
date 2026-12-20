"""Host-only routing for replies and learning cards. Never merge two services."""
import re

from . import tts_http
from .preference_values import ConfigError, get

KEY = "voice.tts.custom"


def _validate_service(route):
    from .privacy import credentials
    from .preferences import voice_hints_ok
    if not isinstance(route, dict):
        raise ConfigError(KEY, "expected a service object / 服务配置须为对象")
    timeout = route.get("timeout", 30)
    if type(timeout) is not int or not 1 <= timeout <= 120:
        raise ConfigError(KEY, "timeout: integer seconds 1–120 / 超时须为 1 至 120 的整数秒")
    hint = route.get("voice", "")
    if not voice_hints_ok({"reply": hint}) or credentials(hint):
        raise ConfigError(KEY, "voice: short voice ID or empty string / 请用 64 字符以内的声线 ID 或空字符串")
    if route.get("type") == "http":
        return tts_http.validate(route)
    if route.get("type") != "command":
        raise ConfigError(KEY, "type: use http or command / 请指定 http 或 command")
    if set(route) - {"type", "command", "timeout", "voice"}:
        raise ConfigError(KEY, "unknown command option / 命令配置含未知字段")
    args = route.get("command")
    if (not isinstance(args, list) or not 2 <= len(args) <= 32
            or any(not isinstance(a, str) or not a.strip() or len(a) > 1000 or not a.isprintable() for a in args)
            or "{output}" in args[0] or not any("{output}" in a for a in args[1:])):
        raise ConfigError(KEY, "command: argv with {output} argument / 命令须为参数数组，输出参数需含 {output}")
    sensitive = re.compile(r"(?i)^(?:--?)?(?:api[-_]?key|access[-_]?token|token|password|secret|authorization|bearer)(?:$|[=:\s])")
    if any(sensitive.match(arg.strip()) for arg in args[1:]) or credentials(" ".join(args)):
        raise ConfigError(KEY, "command: no inline secrets / 命令参数中禁止明文密钥")


def validate(custom):
    if not isinstance(custom, dict):
        raise ConfigError(KEY, "expected an object / 自定义朗读须为对象")
    if not custom:
        return
    default = custom.copy()
    cards = default.pop("cards", {})
    _validate_service(default)
    if not isinstance(cards, dict) or set(cards) - {"reply", "poem", "english", "learning"}:
        raise ConfigError(KEY, "cards: map reply, poem, english or learning / 请按回复、诗词、英语或通用学习卡配置")
    for kind, override in cards.items():
        try:
            if isinstance(override, dict) and set(override) == {"voice"}:
                _validate_service(dict(default, voice=override["voice"]))
            else:
                _validate_service(override)
        except ConfigError as exc:
            raise ConfigError(KEY, f"cards.{kind}: {exc.detail}") from None


def select(prefs, kind):
    default = get(prefs, KEY, {}).copy()
    override = default.pop("cards", {}).get(kind, {})
    # A full override owns all its fields, including authentication and timeout.
    route = override if "type" in override else {**default, **override}
    return route, route.get("voice", get(prefs, "voice.tts.voice_hints", {}).get(kind, ""))


def header_names(custom):
    return set().union(*(tts_http.key_names(route) for route in (custom, *custom.get("cards", {}).values())))
