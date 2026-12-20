"""Host-only JSON speech requests. No provider-controlled text reaches diagnostics."""
import base64
import http.client
import io
import ipaddress
import json
import math
import os
import re
import socket
import threading
import time
import urllib.parse
import wave

from .preference_values import ConfigError

_FIELDS = {"type", "voice", "timeout", "url", "method", "headers", "body", "audio_field"}
_DEFAULT = {name: "{" + name + "}" for name in ("text", "kind", "voice", "trigger")}
_SLOT = re.compile(r"\{(text|kind|voice|trigger)\}")
_RESERVED = {"host", "connection", "content-length", "content-type", "transfer-encoding",
             "trailer", "te", "upgrade", "expect", "cookie", "accept-encoding"}


def _invalid(detail):
    raise ConfigError("voice.tts.custom", detail) from None


def _endpoint(url):
    try:
        if not isinstance(url, str) or not re.fullmatch(r"[!-~]{1,2048}", url) or any(c in url for c in "\\?#@{}"):
            raise ValueError
        u = urllib.parse.urlsplit(url)
        if not u.hostname or u.port == 0 or u.netloc.endswith(":") or "%" in u.netloc:
            raise ValueError
        if ":" in u.hostname:
            ipaddress.IPv6Address(u.hostname)
        elif len(u.hostname) > 254 or any(
                not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                for label in u.hostname.removesuffix(".").split(".")):
            raise ValueError
        if u.scheme == "https" or (u.scheme == "http" and u.hostname in ("127.0.0.1", "::1", "localhost")):
            return u
    except ValueError:
        pass
    _invalid("url: HTTPS without credentials, query or fragment (HTTP only on loopback) / "
             "请用 HTTPS，去掉账号、查询参数和片段，仅回环地址可用 HTTP")


def _render(value, params, depth=0):
    if depth > 12:
        _invalid("body: nesting exceeds 12 levels / 请求体嵌套超过 12 层")
    if isinstance(value, dict):
        for key in value:
            if not isinstance(key, str) or key.endswith("key_env") or re.search(r"[{}]|(?:^|[_-])(key|secret|token|bearer|auth|password|authorization|api_?key)$", key, re.I):
                _invalid("body: use plain field names and keep credentials in headers / 字段名不能含占位符，密钥只能在请求头引用")
        return {k: _render(v, params, depth + 1) for k, v in value.items()}
    if isinstance(value, list):
        return [_render(v, params, depth + 1) for v in value]
    if isinstance(value, str):
        if re.search(r"[{}]", _SLOT.sub("", value)):
            _invalid("body: use {text}, {kind}, {voice}, {trigger} only / 仅支持这四个占位符")
        # One pass over the template, never over inserted owner text.
        return _SLOT.sub(lambda m: params[m[1]], value)
    if value is None or type(value) in (bool, int) or (type(value) is float and math.isfinite(value)):
        return value
    _invalid("body: expected JSON with finite numbers / 请用有效 JSON，数值必须有限")


def validate(route):
    from .privacy import credentials
    if set(route) - _FIELDS:
        _invalid("unknown HTTP option / HTTP 配置含未知字段")
    u = _endpoint(route.get("url"))
    if route.get("method", "POST") not in ("POST", "PUT"):
        _invalid("method: expected POST or PUT / 请用 POST 或 PUT")
    headers = route.get("headers", {})
    if not isinstance(headers, dict) or len(headers) > 8:
        _invalid("headers: object with up to 8 entries / 请用对象，最多 8 个请求头")
    seen = set()
    for name, ref in headers.items():
        if (not isinstance(name, str) or not re.fullmatch("[a-zA-Z][a-zA-Z0-9_-]{0,63}", name)
                or name.lower() in seen | _RESERVED or name.lower().startswith("proxy-")):
            _invalid("headers: invalid, reserved or duplicate name / 请求头名称无效、保留或重复")
        seen.add(name.lower())
        if (not isinstance(ref, dict) or set(ref) - {"key_env", "prefix"}
                or not isinstance(ref.get("key_env"), str) or not re.fullmatch("[A-Z][A-Z0-9_]{0,79}", ref["key_env"])
                or ref["key_env"].startswith(("AGENTJ_", "OPENCODE_SERVER_"))):
            _invalid("headers: use key_env with an uppercase variable name only / key_env 仅填非内部大写变量名，禁止明文密钥")
        if ref.get("prefix", "") not in ("", "Bearer ", "Basic ", "Token "):
            _invalid("headers.prefix: leave empty or use 'Bearer ', 'Basic ', 'Token ' / 留空或使用所列前缀，注意末尾空格")
    if "audio_field" in route and (not isinstance(route["audio_field"], str)
            or not re.fullmatch(r"[\w-]+(?:\.[\w-]+){0,11}", route["audio_field"])):
        _invalid("audio_field: expected a dotted path such as data.audio / 请填点分隔字段路径，如 data.audio")
    body = route.get("body", _DEFAULT)
    if not isinstance(body, dict):
        _invalid("body: expected a JSON object / 请填 JSON 对象")
    template = json.dumps(_render(body, _DEFAULT), ensure_ascii=False)
    if len(template) > 16384 or template.count("{text}") not in range(1, 9):
        _invalid("body: up to 16384 characters with 1–8 {text} slots / 最多 16384 字符，须含 1 至 8 个 {text}")
    if credentials(urllib.parse.unquote(u.path)) or credentials(template):
        _invalid("url/body: no credentials, use headers.key_env / 地址和请求体禁止明文密钥，请用请求头引用变量名")


def key_names(route):
    return {v["key_env"] for v in route.get("headers", {}).values()}


def _post(route, body, headers, timeout, limit):
    # No proxy lookup, redirects, provider retry, decompression or HTTP debug output.
    u = _endpoint(route["url"])
    cls = http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection
    host = "127.0.0.1" if u.scheme == "http" and u.hostname == "localhost" else u.hostname
    conn = cls(host, u.port, timeout=timeout)
    conn.set_debuglevel(0)
    deadline = time.monotonic() + timeout
    try:
        conn.connect()
        sock = conn.sock

        def abort():
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

        # A socket's idle timeout alone would allow a slow trickle indefinitely.
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError
        timer = threading.Timer(left, abort)
        timer.start()
        try:
            conn.request(route.get("method", "POST"), u.path or "/", body, headers)
            with conn.getresponse() as response:
                if not 200 <= response.status < 300 or (response.length or 0) > limit:
                    raise ValueError
                raw = response.read(limit + 1)
                if time.monotonic() >= deadline or len(raw) > limit or response.length:
                    raise ValueError
                return raw
        finally:
            timer.cancel()
    finally:
        conn.close()


def synthesize(route, text, kind, voice, trigger, timeout):
    from .voice import MAX_AUDIO, SpeechError
    try:
        validate(route)
        params = dict(text=text, kind=kind, voice=voice or "", trigger=trigger)
        body = json.dumps(_render(route.get("body", _DEFAULT), params), ensure_ascii=False).encode()
        headers = {"Content-Type": "application/json"}
        keys = {name: os.environ[name] for name in key_names(route)}
        for name, ref in route.get("headers", {}).items():
            key = keys[ref["key_env"]]
            if not re.fullmatch(r"[!-~]{1,8192}", key) or key.encode() in body or key in route["url"]:
                raise ValueError
            headers[name] = ref.get("prefix", "") + key
        field = route.get("audio_field")
        limit = 4 * ((MAX_AUDIO + 2) // 3) + 65536 if field else MAX_AUDIO
        raw = _post(route, body, headers, min(timeout, route.get("timeout", timeout)), limit)
        if field:
            encoded = json.loads(raw)
            for part in field.split("."):
                encoded = encoded[part]
            raw = base64.b64decode(encoded, validate=True)
        if len(raw) > MAX_AUDIO or any(key.encode() in raw for key in keys.values()):
            raise ValueError
        with wave.open(io.BytesIO(raw), "rb") as wav:
            frames = wav.getnframes()
            size = frames * wav.getnchannels() * wav.getsampwidth()
            if (not frames or wav.getcomptype() != "NONE" or wav.getsampwidth() != 2
                    or wav.getnchannels() not in (1, 2) or not 8000 <= wav.getframerate() <= 96000
                    or size > MAX_AUDIO or len(wav.readframes(frames)) != size):
                raise ValueError
        return raw
    except Exception:
        pass
    # Outside the handler so even the exception context cannot contain server data.
    raise SpeechError("custom_tts")
