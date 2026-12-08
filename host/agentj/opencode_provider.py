"""`agentj provider add|list|remove` (P60, F25): a third-party model service — a base URL plus a key, OpenAI-compatible or
Anthropic-compatible — declared once in the owner's OpenCode configuration, so `--model <id>/<model>` works in OpenCode v1
and v2 alike (both measured with OpenRouter as a plain OpenAI-compatible base URL, 1.18.32 and 2.0.23).

What it writes: `provider.<id>` in `$XDG_CONFIG_HOME/opencode/opencode.json` (other keys untouched, the previous file kept as
`opencode.json.agentj-bak`) with `options.apiKey = "{env:<ID>_API_KEY}"` — a NAME. The key itself never passes through here
or through the Agent: the owner pastes it on the phone's secret card (`agentj secret request`, F17), which writes it into the
service's environment file; the service restart makes it visible to the OpenCode that Agent J starts.

P315 capabilities (OpenCode's own model keys): `--vision` writes `attachment: true` + `modalities.input: [text, image]`
(without them OpenCode never sends a picture), `--no-vision` the text-only pair; `--max-output N [--context N]` writes
`limit.output` / `limit.context` (OpenCode needs both; GLM-5.3's thinking alone can use up a 32k output budget). Adding
again MERGES: other models of the same provider and keys the owner added by hand stay.

P0389 (paid ticket st_Pu-w7, 2026-12-03): KNOWN names a few OpenAI-compatible services — `agentj provider add tianyi`
without --base-url takes the official address, display name and a default model from the table; --base-url / --model
still win. Any other compatible service stays `add <id> --base-url … --model …`. Pay-as-you-go keys only.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import shlex
from urllib.parse import urlparse

ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,119}$")
NPM = {"openai": "@ai-sdk/openai-compatible", "anthropic": "@ai-sdk/anthropic"}
HEADER = {"openai": "Authorization: Bearer {value}", "anthropic": "x-api-key: {value}"}
# OpenCode's own catalogue ids: a custom block with the same id would silently change the built-in provider
RESERVED = ("opencode", "openai", "anthropic", "openrouter", "deepseek", "google", "zhipuai", "moonshotai", "github-copilot", "claude-agent")


# P0389: official pages read 2026-12-03 (CTyun docs 11061839/11062312 · 11099156 · 11062357 · 11099049; TeleAI
# 快速API调用 / Chat Completions API). Both are Bearer + /chat/completions. `verify`: a read-only GET <base>/models exists
# (TokenHub documents it; TeleAI's is unverified, so its card skips the check and the first reply verifies the key).
# Tianyi's 编程 Token Plan (…/coding/v1, cp_ keys) is for AI coding tools only — not a preset here, and never a bot.
KNOWN = {
    "tianyi": {"name": "天翼云 TokenHub（天翼 AI）", "base_url": "https://ai.ctaigw.cn/v1", "model": "GLM-5",
               "verify": True, "console": "https://www.ctyun.cn/document/11061839/11062312"},
    "teleai": {"name": "天翼AI开放平台 · 星辰大模型", "base_url": "https://api-maas.teleai.com.cn/v1",
               "model": "TeleChat3-438B-A24B", "verify": False, "console": "https://console.teleai.com.cn"},
}


def known_defaults(pid, base_url=None, models=None, name=None):
    """(base_url, models, name) with a KNOWN preset's values filling only what the owner left out."""
    k = KNOWN.get(pid) if isinstance(pid, str) else None
    if not k:
        return base_url, list(models or []), name
    return base_url or k["base_url"], list(models or []) or [k["model"]], name or k["name"]


class ProviderError(Exception):
    pass


def validate_model(model, providers):
    """Offline routing check; a configured provider is not a model entitlement claim."""
    if not isinstance(model, str) or '/' not in model:
        raise ProviderError('invalid_provider_model')
    pid, mid = model.split('/', 1)
    if not ID_RE.fullmatch(pid) or not MODEL_RE.fullmatch(mid):
        raise ProviderError('invalid_provider_model')
    if pid not in providers:
        raise ProviderError('model_missing')
    return pid, mid


def model_references(cfg, pid):
    """Native model references, including auxiliary agent models; no key access."""
    refs = []
    for key in ('model', 'small_model'):
        if isinstance(cfg.get(key), str) and cfg[key].startswith(pid + '/'):
            refs.append((cfg, key))
    agents = cfg.get('agent')
    for value in agents.values() if isinstance(agents, dict) else ():
        if isinstance(value, dict) and isinstance(value.get('model'), str) and value['model'].startswith(pid + '/'):
            refs.append((value, 'model'))
    return refs


def config_file(environ=None) -> str:
    e = os.environ if environ is None else environ
    base = e.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "opencode", "opencode.json")


def key_env(pid: str) -> str:
    return re.sub(r"[^A-Z0-9]", "_", pid.upper()) + "_API_KEY"


def _check_url(url: str) -> str:
    u = urlparse(url or "")
    local = u.hostname in ("127.0.0.1", "localhost", "::1")
    if u.scheme not in ("https", "http") or not u.hostname or (u.scheme == "http" and not local) or u.username or u.password:
        raise ProviderError("base_url 必须是 https://…（本机服务可用 http://127.0.0.1），且不能带账号密码 / base_url must be https "
                            "(http only for localhost) without credentials")
    if u.query or u.fragment:
        raise ProviderError("base_url 不能带 ? 或 # / no query or fragment in base_url")
    return url.rstrip("/")


DEFAULT_CONTEXT = 128000   # P315: only when --max-output comes without --context and nothing is configured yet


def capabilities(vision: bool | None = None, max_output: int | None = None, context: int | None = None) -> dict:
    """P315: the per-model keys OpenCode reads — image input and the output / context limits ({} = say nothing)."""
    out: dict = {}
    if vision is not None:
        out["attachment"] = bool(vision)
        out["modalities"] = {"input": ["text", "image"] if vision else ["text"], "output": ["text"]}
    for label, v in (("--max-output", max_output), ("--context", context)):
        if v is not None and (not isinstance(v, int) or isinstance(v, bool) or not 1024 <= v <= 10_000_000):
            raise ProviderError(f"{label} 要是 1024 到 10000000 之间的整数（token 数） / {label}: tokens, 1024–10000000")
    if max_output is not None or context is not None:
        out["limit"] = {k: v for k, v in (("context", context), ("output", max_output)) if v is not None}
    return out


def _merge_model(previous, new: dict) -> dict:
    """`new` over `previous`, `limit` merged key by key; an output limit without a context gets DEFAULT_CONTEXT."""
    prev = previous if isinstance(previous, dict) else {}
    out = {**prev, **new}
    lim = {**(prev.get("limit") if isinstance(prev.get("limit"), dict) else {}), **new.get("limit", {})}
    if lim:
        lim.setdefault("context", DEFAULT_CONTEXT)
        out["limit"] = lim
    return out


def block(pid: str, base_url: str, models: list[str], api: str = "openai", name: str | None = None,
          env: str | None = None, caps: dict | None = None) -> dict:
    if not isinstance(pid, str) or not ID_RE.fullmatch(pid):
        raise ProviderError("服务商 id 只能用小写字母、数字、- 和 _（例如 myrelay） / provider id: lowercase letters, digits, - and _")
    if pid == "claude-agent":
        raise ProviderError("Claude Agent 用 Claude Code 本人登录：先安装 Claude Code，运行 `claude auth login`，再在 OpenCode 的 "
                            "`/connect` 选 Claude Agent；与 `agentj agent claude` 是两个入口 / Install Claude Code, run "
                            "`claude auth login` yourself, then select Claude Agent in OpenCode `/connect`; this is "
                            "separate from `agentj agent claude`")
    if pid in RESERVED:
        raise ProviderError(f"「{pid}」是 OpenCode 自带的服务商：它的 key 用 `opencode auth login {pid}` 存，不需要这条命令 / "
                            f"{pid} is built into OpenCode: store its key with `opencode auth login {pid}`")
    if api not in NPM:
        raise ProviderError("--api 只能是 openai 或 anthropic")
    if not models or any(not isinstance(m, str) or not MODEL_RE.fullmatch(m) for m in models):
        raise ProviderError("至少给一个模型 id（--model），只能是字母数字和 . _ : / @ + - / give at least one valid --model")
    env = env or key_env(pid)
    if not re.match(r"^[A-Z][A-Z0-9_]{1,63}$", env):
        raise ProviderError("--key-env 要像 MYRELAY_API_KEY 这样的变量名")
    return {"npm": NPM[api], "name": (name or pid)[:60],
            "options": {"baseURL": _check_url(base_url), "apiKey": "{env:" + env + "}"},
            "models": {m: _merge_model({"name": m}, caps or {}) for m in models}}


def _load(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            raw = f.read()
    except FileNotFoundError:
        return {"$schema": "https://opencode.ai/config.json"}
    try:
        cfg = json.loads(raw) if raw.strip() else {}
    except ValueError:
        raise ProviderError(f"{path} 不是合法 JSON（可能带注释）：没有改它。请先修好或删掉注释 / not plain JSON, left untouched") from None
    if not isinstance(cfg, dict):
        raise ProviderError(f"{path} 不是 JSON 对象：没有改它")
    return cfg


def _write(path: str, cfg: dict) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if os.path.exists(path):
        with open(path, "rb") as src, open(path + ".agentj-bak", "wb") as dst:
            dst.write(src.read())
    tmp = path + ".agentj-tmp"
    mode = os.stat(path).st_mode & 0o777 if os.path.exists(path) else 0o600
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def add(pid: str, base_url: str, models: list[str], api: str = "openai", name: str | None = None, env: str | None = None,
        dry_run: bool = False, environ=None, vision: bool | None = None, max_output: int | None = None,
        context: int | None = None) -> dict:
    path = config_file(environ)
    cfg = _load(path)
    prov = cfg.get("provider")
    if prov is not None and not isinstance(prov, dict):
        raise ProviderError(f"{path} 里的 provider 不是对象：没有改它")
    old = (prov or {}).get(pid)
    if api == "openai" and not base_url and isinstance(old, dict) and isinstance(old.get("options"), dict) \
            and isinstance(old["options"].get("baseURL"), str):
        base_url = old["options"]["baseURL"]   # P0389: a preset never silently replaces the owner's own address
    if api == "openai":
        base_url, models, name = known_defaults(pid, base_url, models, name)
    b = block(pid, base_url, models, api, name, env, capabilities(vision, max_output, context))
    if isinstance(old, dict):   # P315: merge — the owner's other models and hand-added keys stay
        om = old.get("models") if isinstance(old.get("models"), dict) else {}
        oo = old.get("options") if isinstance(old.get("options"), dict) else {}
        caps = capabilities(vision, max_output, context)
        b = {**old, **b, "options": {**oo, **b["options"]},
             "models": {**om, **{m: _merge_model({"name": m, **(om[m] if isinstance(om.get(m), dict) else {})}, caps)
                                for m in models}}}
    cfg["provider"] = {**(prov or {}), pid: b}
    if not dry_run:
        _write(path, cfg)
    var = b["options"]["apiKey"][5:-1]
    return {"file": path, "provider": pid, "models": [f"{pid}/{m}" for m in models], "key_env": var,
            "written": not dry_run, "vision": [f"{pid}/{m}" for m in models if b["models"][m].get("attachment") is True], "next": next_steps(pid, var, b["options"]["baseURL"], api, models[0])}


def secret_dest(path: str, var: str) -> str:
    dest = f"env:{path}#{var}"
    return dest if re.fullmatch(r"[A-Za-z0-9_./:#-]+", dest) else shlex.quote(dest)


def next_steps(pid: str, var: str, base_url: str, api: str, model: str) -> list[str]:
    from . import service
    env_file = service.env_file(service.name())
    k = KNOWN.get(pid) if api == "openai" and base_url == (KNOWN.get(pid) or {}).get("base_url") else None
    purpose = f"{k['name']} 的按量 API key（OpenCode 用），在 {k['console']} 创建" if k else f"{pid} 模型服务的 key（OpenCode 用）"
    check = (f" --verify-url {shlex.quote(base_url + '/models')} --verify-header {shlex.quote(HEADER[api])}"
             if not k or k["verify"] else "")
    return [
        f"agentj secret request --name {shlex.quote(var)} "
        f"--purpose {shlex.quote(purpose)} --dest {secret_dest(env_file, var)}{check}",
        f"agentj agent opencode --dir <工作目录> --model {shlex.quote(f'{pid}/{model}')}",
        "agentj service restart",
    ]


def remove(pid: str, environ=None) -> dict:
    if not isinstance(pid, str) or not ID_RE.fullmatch(pid):
        raise ProviderError('invalid_provider_id')
    path = config_file(environ)
    cfg = _load(path)
    prov = cfg.get("provider") if isinstance(cfg.get("provider"), dict) else {}
    existed = pid in prov
    # Clear offline Host references with the existing CAS writer. A live Host
    # needs an owner stop first; a deferred restart is not proof of quiescence.
    from .state import State
    state = State()
    with state.config_lock():
        selected = state.agent_config() or {}
        host_unset = False
        if selected.get('kind') == 'opencode' and isinstance(selected.get('model'), str) and selected['model'].startswith(pid + '/'):
            from .names import ctl_call, ServeBusy
            try:
                live = ctl_call(state, {'cmd': 'provider_model', 'kind': 'opencode', 'write': False}, 10)
            except ServeBusy:
                raise ProviderError('provider_in_use: Host status unknown; stop the Host safely and retry; no provider was removed') from None
            if live is not None:
                raise ProviderError('provider_in_use: stop the Host and shared OpenCode safely, then retry removal; no provider was removed')
            if not state.set_agent_model(None, expected=selected, locked=True):
                raise ProviderError('agent_model_changed: retry removal')
            host_unset = True
        refs = model_references(cfg, pid)
        if not existed and not refs and not host_unset:
            return {'file': path, 'provider': pid, 'removed': False}
        for owner, key in refs:
            owner.pop(key)
        prov = {k: v for k, v in prov.items() if k != pid}
        cfg["provider"] = prov
        try:
            _write(path, cfg)
        except OSError:
            if selected.get('kind') == 'opencode' and isinstance(selected.get('model'), str) and selected['model'].startswith(pid + '/'):
                state.set_agent_model(selected['model'], expected={**selected, 'model': None}, locked=True)
            raise
        return {"file": path, "provider": pid, "removed": existed, "models_unset": len(refs), "host_model_unset": host_unset,
                "selection": cfg.get('model'), "selection_status": 'unchanged' if cfg.get('model') else 'unset'}


def listing(environ=None) -> list[dict]:
    """Names only: id, base URL, the key's variable name and whether it is set in THIS environment, models."""
    cfg = _load(config_file(environ))
    e = os.environ if environ is None else environ
    out = []
    for pid, b in (cfg.get("provider") or {}).items():
        if not isinstance(b, dict):
            continue
        opts = b.get("options") if isinstance(b.get("options"), dict) else {}
        ref = opts.get("apiKey") if isinstance(opts.get("apiKey"), str) else ""
        m = re.fullmatch(r"\{env:([A-Za-z_][A-Za-z0-9_]*)\}", ref)
        out.append({"provider": pid, "base_url": opts.get("baseURL"), "key_env": m.group(1) if m else None,
                    "key_set_here": bool(m and e.get(m.group(1))), "inline_key": bool(ref and not m),
                    "models": sorted(b.get("models") or {})})
    return out


def open_key_card(result: dict, dry_run: bool = False) -> None:
    """Execute the generated secret request through the existing local card channel, never a shell."""
    if dry_run:
        return
    import shlex
    from . import elevate
    from .state import State
    command = next((c for c in result.get("next", []) if c.startswith("agentj secret request ")), None)
    if not command:
        return
    parser = argparse.ArgumentParser()
    elevate.add_parser(parser.add_subparsers(dest="command"))
    args = parser.parse_args(shlex.split(command)[1:])
    names = args.name if isinstance(args.name, list) else [args.name] if args.name else []
    args.name = names[-1] if names else None   # --name is append-only since 2c55911bfa; same flattening as cmd_secret
    if result.get("kept") and result.get("provider"):
        from .provider_runtime import key_name
        if key_name(result["provider"]) != args.name:
            result["key_card"] = {"result": "custom_config"}
            result["key_card_message"] = ("保留了你的自定义配置；请先核对其中的密钥变量，再用 agentj secret request 发卡。"
                                          " / Your custom configuration was kept; check its key variable before requesting a key card.")
            return
    response = elevate.client_request(State(), {"t": "secret", "name": args.name, "purpose": args.purpose,
        "dest": args.dest, "verify_url": args.verify_url or "", "verify_header": args.verify_header or "",
        "verify_cmd": args.verify_cmd or "", "cwd": os.getcwd(), "wait": 1, "replace": False}, timeout=8)
    result["key_card"] = {k: response[k] for k in ("result", "id") if k in response}
    if response.get("result") == "pending":
        message = "密钥卡已发到手机，请只在卡片里填写；填好后再切换模型。/ Key card sent to the phone; fill it there, then switch models."
    elif response.get("result") in ("saved", "already_saved"):
        message = "密钥已保存，无需重复填写。/ Key already saved; no need to fill it again."
    else:
        message = (f"密钥卡状态未确认。先运行 agentj secret status {args.name}；确认没有待填卡片后，检查服务和已配对手机，再重试。"
                   f" / Key card status unconfirmed. Run agentj secret status {args.name}; if none is pending, check the service and paired phone, then retry.")
    result["key_card_message"] = message


def cmd(a) -> int:
    if a.action == "ark":                     # P315: the Volcano Ark Coding Plan preset (ark.py)
        from . import ark
        return ark.cmd(a)
    if a.action == "bailian":                 # P310: the Bailian plan preset (bailian.py)
        from . import bailian
        if a.id and not a.plan:
            a.plan = a.id
        return bailian.cmd(a)
    try:
        if a.action == "add":
            if not a.id or not (a.base_url or (a.id in KNOWN and a.api == "openai")):
                raise ProviderError("用法：agentj provider add <id> --base-url https://… --model <模型> [--api openai|anthropic]"
                                    f"（预置：{' / '.join(KNOWN)} 可省略 --base-url）")
            r = add(a.id, a.base_url, a.model or [], a.api, a.name, a.key_env, a.dry_run,
                    vision=a.vision, max_output=a.max_output, context=a.context)
        elif a.action == "remove":
            if not a.id:
                raise ProviderError("用法：agentj provider remove <id>")
            r = remove(a.id)
        else:
            r = {"providers": listing()}
    except ProviderError as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False) if a.json else f"没有改：{e}", file=sys.stderr if not a.json else sys.stdout)
        return 2
    if a.action == "add":
        open_key_card(r, a.dry_run)
    if a.json:
        print(json.dumps({"ok": True, **r}, ensure_ascii=False))
        return 0
    if a.action == "add":
        print(("已写入" if r["written"] else "（预演，未写入）") + f" {r['file']}：服务商 {r['provider']}，模型 {', '.join(r['models'])}；"
              f"key 从环境变量 {r['key_env']} 读（这里不存 key）。" +
              (f"能看图：{', '.join(r['vision'])}。" if r["vision"] else ""))
        print("接下来：\n  1. " + r.get("key_card_message", r["next"][0]) + "\n     （手机上弹出密钥卡，主人贴 key；Agent 看不到值）\n  2. " + r["next"][1] +
              "\n  3. " + r["next"][2])
    elif a.action == "remove":
        print(("已删除" if r["removed"] else "没有这个服务商：") + f" {r['provider']}（{r['file']}）")
        if r.get('models_unset'):
            print(f"已取消 {r['models_unset']} 处模型引用 / model references unset: {r['models_unset']}")
        if r.get('selection_status') == 'unset':
            print('主模型未设置，请在「模型和 API Key」选择已配置的模型。 / Main model is unset; choose a configured model in Models & API keys.')
    else:
        for p in r["providers"]:
            print(f"{p['provider']}  {p['base_url']}  key={p['key_env'] or ('写在文件里' if p['inline_key'] else '—')}"
                  f"{'（本环境已设置）' if p['key_set_here'] else ''}  模型：{', '.join(p['models'])}")
        if not r["providers"]:
            print("OpenCode 配置里还没有自定义服务商。")
    return 0


def add_parser(sub) -> None:
    sp = sub.add_parser("provider", help="OpenCode 的第三方模型服务（base_url + key）：add / list / remove；ark = 火山方舟 Agent Plan "
                                         "预设（中国大陆首推；--plan coding 仍可接 Coding Plan）；bailian = 阿里百炼 Token Plan 预设 · a "
                                         "third-party model service for OpenCode (base URL + key); ark = the Volcano Ark Agent Plan preset "
                                         "(first choice in mainland China; --plan coding for the Coding Plan); bailian = the Alibaba Cloud "
                                         "Bailian Token Plan preset",
                        description="Declares an OpenAI- or Anthropic-compatible service in OpenCode's config; the key is "
                                    "only referenced by name ({env:<ID>_API_KEY}) and is pasted on the phone's secret card.")
    sp.add_argument("action", choices=["add", "list", "remove", "bailian", "ark"])
    sp.add_argument("id", nargs="?", help="服务商 id，例如 myrelay（模型写成 myrelay/<模型>）；tianyi = 天翼云 TokenHub、teleai = "
                                         "天翼AI开放平台（星辰），这两个可省略 --base-url / tianyi, teleai: presets, --base-url optional")
    sp.add_argument("--base-url", dest="base_url", help="例如 https://api.example.com/v1")
    sp.add_argument("--model", action="append", help="模型 id，可重复")
    sp.add_argument("--api", choices=sorted(NPM), default="openai", help="openai（默认，OpenAI 兼容）或 anthropic（Anthropic 兼容）")
    sp.add_argument("--name", help="显示名")
    sp.add_argument("--key-env", dest="key_env", help="key 的环境变量名（默认 <ID>_API_KEY）")
    sp.add_argument("--vision", action=argparse.BooleanOptionalAction, default=None,
                    help="add：这些模型能看图（--no-vision = 纯文本）/ the models read images (--no-vision: text only)")
    sp.add_argument("--max-output", dest="max_output", type=int, help="add：输出上限 token / output limit in tokens")
    sp.add_argument("--context", type=int, help="add：上下文长度 token（配 --max-output，默认 128000）/ context window")
    sp.add_argument("--plan", choices=["token-plan", "coding-plan", "agent", "coding", "payg"],
                    help="bailian：token-plan（默认，个人版，含 Qwen 3.8 Max）或 coding-plan；ark：agent = Agent Plan（默认，…/api/plan/v3）· "
                         "coding = Coding Plan · payg = 按量付费 …/api/v3 / which Bailian plan; ark: agent = the Agent Plan (default), "
                         "coding = the Coding Plan, payg = pay-as-you-go /api/v3")
    sp.add_argument("--harness", choices=["opencode", "claude"],
                    help="ark：opencode（默认）或 claude（打印 Claude Code 的 profile 三步）/ ark: which harness")
    sp.add_argument("--lang", choices=["zh", "en"], help="bailian / ark：说明文字的语言 / text language")
    sp.add_argument("--dry-run", dest="dry_run", action="store_true")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(fn=lambda a: sys.exit(cmd(a)))
