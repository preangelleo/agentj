'Developer reference: documentation/notes/OLARES-20261101-HOST-REFERENCE.md.'
from __future__ import annotations

import json
import os
import pathlib
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

DATA = pathlib.Path(__file__).with_name("ai_route.json")
CACHE = "ai_route.json"                      # <state>/setup/ai_route.json: codes + the resolved link, never a key
SLOT = "ai-coding"
TIMEOUT = 5.0
ROUTES = ("official", "kimi", "offline", "unsure")
RESTRICTED = ("CN", "HK", "MO")               # Claude Code and Codex are not offered there (Anthropic / OpenAI region lists)
ZONES = {"Asia/Hong_Kong": "HK", "Hongkong": "HK", "Asia/Macau": "MO", "Asia/Macao": "MO", "Asia/Shanghai": "CN",
         "Asia/Chongqing": "CN", "Asia/Chungking": "CN", "Asia/Harbin": "CN", "Asia/Urumqi": "CN", "Asia/Kashgar": "CN",
         "PRC": "CN"}
LOCALES = {"zh_HK": "HK", "en_HK": "HK", "zh_MO": "MO", "zh_CN": "CN"}
REGION_WORDS = ("request not allowed", "unsupported_country", "country, region, or territory", "not available in your",
                "region is not supported", "location is not supported")
PROBES = {"anthropic": "https://api.anthropic.com/v1/models", "kimi": None}   # openai: chatgpt_reach.URL

DISCLOSURE = {"zh": "这是 Agent J 官方的邀请链接，您和我们各得一次抽奖",
              "en": "This is Agent J's official invite link: you and we each get one prize draw"}


# ------------------------------------------------------------------ the one configurable place
def data() -> dict:
    return json.loads(DATA.read_text(encoding="utf-8"))["kimi"]


def _on_hosts(url, hosts) -> str | None:
    if not isinstance(url, str) or len(url) > 300 or any(c.isspace() for c in url) or not url.isprintable():
        return None
    try:
        u = urllib.parse.urlsplit(url)
        u.port  # noqa: B018 — raises on a bad port
    except ValueError:
        return None
    if u.scheme != "https" or u.username or u.password or u.port or (u.hostname or "") not in hosts:
        return None
    return url


def _platform(st, call=None) -> dict | None:
    """The platform's Kimi entry in slot ai-coding (bound hosts only), or None. Never raises."""
    try:
        from . import cloud, market
        if st is None or not cloud.read_cloud(st):
            return None
        obj = call(st) if call else market._call(st, "partners", {"slot": SLOT})
        for p in market.parse_partners(obj.get("partners")):
            if p["slot"] == SLOT and p["name"].lower() == "kimi":
                return p
    except Exception:   # noqa: BLE001 — the platform is optional here; the bundled default always works
        return None
    return None


def invite(st=None, call=None, use_platform: bool = True) -> dict:
    """{link, official, invite: bool, source}. `invite` = the link is a referral → print DISCLOSURE next to it."""
    d = data()
    hosts = tuple(d["hosts"])
    p = _platform(st, call) if use_platform else None
    if p:
        link = _on_hosts(p.get("link"), hosts)
        if link:
            return {"link": link, "official": _on_hosts(p.get("url"), hosts) or d["official_url"],
                    "invite": bool(p.get("referral")), "source": "platform"}
    link = _on_hosts(d.get("invite_url"), hosts)
    return {"link": link or d["official_url"], "official": d["official_url"], "invite": bool(link), "source": "bundled"}


# ------------------------------------------------------------------ signals
def _get(url: str, environ: dict | None, timeout: float) -> str:
    """ok (the service answered: 2xx / 401 / 403-auth / 404 / 429) · region · unreachable · unknown."""
    from .chatgpt_reach import _opener
    req = urllib.request.Request(url, method="GET", headers={"User-Agent": "agentj-route-probe"})
    try:
        with _opener(environ).open(req, timeout=timeout) as r:
            return "ok" if r.status < 500 else "unknown"
    except urllib.error.HTTPError as e:
        try:
            body = e.read(4000).decode("utf-8", "replace").lower()
        except Exception:  # noqa: BLE001
            body = ""
        finally:
            e.close()
        if e.code == 451 or (e.code == 403 and any(w in body for w in REGION_WORDS)):
            return "region"
        if e.code in (401, 403, 404, 429):
            return "ok"
        return "unknown"
    except (urllib.error.URLError, OSError, ValueError):
        return "unreachable"


def reach(environ: dict | None = None, timeout: float = TIMEOUT) -> dict:
    """{anthropic, openai, kimi}: each ok / region / unreachable / unknown, or skipped (tests: AGENTJ_REACH_PROBE=off)."""
    if os.environ.get("AGENTJ_REACH_PROBE") == "off":
        return {"anthropic": "skipped", "openai": "skipped", "kimi": "skipped"}
    from . import chatgpt_reach
    jobs = {"anthropic": lambda: _get(PROBES["anthropic"], environ, timeout),
            "openai": lambda: chatgpt_reach.probe(environ, timeout),
            "kimi": lambda: _get(data()["verify_url"], environ, timeout)}
    with ThreadPoolExecutor(max_workers=3) as ex:
        fut = {k: ex.submit(f) for k, f in jobs.items()}
        return {k: f.result() for k, f in fut.items()}


def _zone(environ: dict) -> str | None:
    tz = (environ.get("TZ") or "").lstrip(":")
    if tz:
        return tz
    try:
        target = os.readlink("/etc/localtime")
        m = re.search(r"zoneinfo/(.+)$", target)
        if m:
            return m.group(1)
    except OSError:
        pass
    try:
        return pathlib.Path("/etc/timezone").read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


def _locale(environ: dict) -> str | None:
    for k in ("LC_ALL", "LC_MESSAGES", "LANG"):
        v = environ.get(k)
        if v and v not in ("C", "POSIX") and not v.startswith("C."):
            return v.split(".")[0]
    return None


def hint(environ: dict | None = None, zone=None, locale=None) -> dict:
    """Local only: {zone, locale, region} — from the time zone; the locale only when no zone can be read."""
    e = os.environ if environ is None else environ
    z = zone if zone is not None else _zone(e)
    loc = locale if locale is not None else _locale(e)
    region = ZONES.get(z) if z else LOCALES.get(loc or "")     # a known zone outweighs a language setting
    return {"zone": z, "locale": loc, "region": region}


# ------------------------------------------------------------------ the decision (pure; the test matrix)
def decide(anthropic: str, openai: str, kimi: str = "unknown", region: str | None = None) -> dict:
    official = [n for n, r in (("claude", anthropic), ("codex", openai)) if r == "ok"]
    blocked = [r for r in (anthropic, openai) if r in ("region", "unreachable")]
    restricted = region in RESTRICTED
    if official:
        return {"route": "official", "confidence": "measured", "available": official}
    if len(blocked) == 2:
        if blocked == ["unreachable", "unreachable"] and kimi == "unreachable":
            return {"route": "offline", "confidence": "measured", "available": []}
        return {"route": "kimi", "confidence": "measured", "available": []}
    if len(blocked) == 1 and ("region" in blocked or restricted):
        return {"route": "kimi", "confidence": "partial", "available": []}
    if not blocked and restricted:
        return {"route": "kimi", "confidence": "hint", "available": []}
    return {"route": "unsure", "confidence": "partial" if blocked else "none", "available": []}


# ------------------------------------------------------------------ text
def alternatives(region: str | None) -> list[dict]:
    """Existing routes (install.md Step 3a, plaza packages), mainland-first when the zone is mainland China."""
    cn = [{"zh": "千问 Qwen 按量付费（阿里云百炼，中国大陆站，需实名；客服 bot 用这条）",
           "en": "Qwen pay as you go (Alibaba Cloud Bailian, mainland China site; for support bots)",
           "how": "agentj plaza show qwen-in-opencode-cn", "url": "https://bailian.console.aliyun.com/"},
          {"zh": "智谱 GLM-5.3 / DeepSeek（install.md 第 3a 步）", "en": "Zhipu GLM-5.3 / DeepSeek (install.md Step 3a)",
           "how": "agentj agent switch opencode --model zhipuai/glm-5.3", "url": "https://open.bigmodel.cn/"}]
    intl = [{"zh": "OpenRouter（国际信用卡，按量付费）", "en": "OpenRouter (card, pay as you go)",
             "how": "agentj agent switch opencode --model openrouter/<model>", "env": "OPENROUTER_API_KEY", "url": "https://openrouter.ai/"},
            {"zh": "Kimi 开放平台按量付费（不是会员）", "en": "Kimi open platform, pay as you go (not the membership)",
             "how": "agentj agent switch opencode --model moonshotai/kimi-k3", "env": "MOONSHOT_API_KEY", "url": "https://platform.kimi.ai/"}]
    return cn + intl if region == "CN" else intl + cn


PRIMARY = {"CN": "ark", "HK": "kimi", "MO": "kimi"}


def primary(region: str | None) -> str | None:
    return PRIMARY.get(region or "")


def ark_info() -> dict:
    """P395: Ark sells the Agent Plan now — the recommendation (the Coding Plan stays as `--plan coding`)."""
    from . import ark
    d = ark.plan_data("agent")
    return {"provider": d["provider"], "model": f"{d['provider']}/{d['model']}", "key_env": d["key_env"], "plan": "agent",
            "signup_url": d["signup_url"], "console_url": d["console_url"], "start_tier": d["start_tier"],
            "tiers": [{"name": n, "cny_month": c} for n, c in d["tiers"]], "prices_checked": d["prices_checked"],
            "harness_options": ["opencode", "claude"], "terms": ark.TERMS_AGENT, "key_hint": ark.KEY_HINT}


def ark_steps(lang: str) -> list[str]:
    from . import ark
    a = ark_info()
    tiers = " · ".join(f"{t['name']} ¥{t['cny_month']}/" + ("月" if lang == "zh" else "month") for t in a["tiers"])
    if lang == "zh":
        return [f"方舟 Agent Plan 价格（{a['prices_checked']} 火山引擎官网价，以下单页为准）：{tiers}。先买 **{a['start_tier']}**："
                "可用模型以当前套餐为准，不够再升级。",
                f"主人在方舟控制台 {a['console_url']} 用手机号注册火山引擎、完成实名，订阅 Agent Plan；key 在 {a['key_hint']['zh']}"
                "（不要发到聊天里）。",
                f"完成手机配对后运行 `agentj agent switch opencode --preset ark --plan agent --model {a['model'].split('/',1)[1]}`。"
                "掌枢使用北京 Agent Plan 自定义提供商，实测所选模型。密钥缺失或无效时，主人在手机密钥卡填写专属 key，保存后自动重试。"
                "内置 Volcengine Ark、Coding Plan 和 BytePlus 国际站不支持 Agent Plan 专属密钥。",
                "Claude Code 使用 `agentj provider ark --harness claude`。已有 Coding Plan 可选 --plan coding。",
                "⚠ " + ark.TERMS_AGENT["zh"]]
    return [f"Ark Agent Plan prices (Volcano Engine's page on {a['prices_checked']}; the order page is authoritative): {tiers}. "
            f"Start with **{a['start_tier']}**: your plan decides which models you have; upgrade if it runs short.",
            f"The owner signs up to Volcano Engine in the Ark console {a['console_url']} with a phone number, verifies their identity "
            f"and subscribes to the Agent Plan; the key is under {a['key_hint']['en']} (never paste it into chat).",
            f"After pairing the phone, run `agentj agent switch opencode --preset ark --plan agent --model {a['model'].split('/',1)[1]}`. "
            "Agent J tests the selected model on the Beijing Agent Plan provider. A missing or invalid dedicated key opens a phone key card and saving retries the selection. "
            "The built-in Volcengine Ark, Coding Plan and BytePlus international integrations reject this dedicated key.",
            "For Claude Code use `agentj provider ark --harness claude`. Existing Coding Plan users can select --plan coding.",
            "⚠ " + ark.TERMS_AGENT["en"]]


def steps(lang: str, env_file: str) -> list[str]:
    d = data()
    k, v = d["key_env"], d["verify_url"]
    card = f"agentj secret request --name {k} --purpose 'Kimi Code' --dest 'env:{env_file}#{k}' --verify-url {v}"   # Bearer = default
    if lang == "zh":
        return [f"主人打开上面的链接，订阅 **Plus 或更高档**（Go 档没有编程额度；邀请抽奖要求 24 小时内付费订阅）。",
                f"主人在 Kimi Code 控制台 {d['console_url']} 新建一把 key（只显示一次；不要发到聊天里）。",
                f"你运行：`{card}` —— 主人只把 key 粘贴进手机密钥卡。",
                "`agentj service restart`，然后 `agentj agent switch --scan` 确认 OpenCode 能用。",
                f"只在账号和 OpenCode 列出的可用模型包含 K3.1 Pro 时运行 `agentj agent switch opencode --model {d['model']}`（轻任务可用 {d['model_light']}）；保持思考开启，否则保留原模型。"]
    return [f"The owner opens the link above and subscribes to **Plus or higher** (Go has no coding quota; the invite draw "
            f"needs a paid subscription within 24 hours).",
            f"The owner creates a key in the Kimi Code console {d['console_url']} (shown once; never paste it into chat).",
            f"You run: `{card}` — the owner pastes the key only into the phone's key card.",
            "`agentj service restart`, then `agentj agent switch --scan` to confirm OpenCode is usable.",
            f"Only when K3.1 Pro is available in both the account and OpenCode model list, run `agentj agent switch opencode --model {d['model']}` (light tasks: {d['model_light']}); keep thinking enabled, otherwise keep the existing model."]


def bailian_info() -> dict:
    from . import bailian
    p = bailian.plan("token-plan")
    return {"plan": "token-plan", "provider": p["provider"], "model": f"{p['provider']}/{p['model']}",
            "model_light": f"{p['provider']}/{p['model_light']}", "key_env": p["key_env"], "buy_url": p["buy_url"],
            "tiers": [{"name": n, "cny_month": c, "credits": cr} for n, c, cr in p["tiers"]],
            "harness_options": ["opencode", "qwen"], "terms": bailian.TERMS}


def domestic_routes():
    """Bundled registry facts only; no platform lookup, probe, key read or write."""
    a, b, k = ark_info(), bailian_info(), data()
    return [
        {'id': 'ark', 'name': 'Volcano Ark Agent Plan', 'name_zh': '火山方舟 Agent Plan',
         'harnesses': a['harness_options'], 'model': a['model'], 'setup': 'agentj agent switch opencode --preset ark --plan agent'},
        {'id': 'bailian', 'name': 'Alibaba Bailian Token Plan', 'name_zh': '阿里百炼 Token Plan',
         'harnesses': b['harness_options'], 'model': b['model'], 'setup': 'agentj provider bailian'},
        {'id': 'kimi', 'name': 'Kimi Code', 'name_zh': 'Kimi Code', 'harnesses': ['kimi'], 'model': k['model'],
         'setup': 'agentj agent switch kimi'},
    ]


GUIDE = (("注册建议（按推荐顺序；以实测连通为准，时区只作参考）：", "价格以官网为准", "即将支持，先注册和安装"),
         ("Where to sign up, in order (measured reach first, time zone second):", "check the official site for current prices",
          "coming soon: sign up and install now"))


def _tiers(ts):
    t = " · ".join(f"{t['name']} ¥{t['cny_month']}" for t in ts)
    return {"zh": t + "/月", "en": t + "/month"}


def guide(res: dict, now=None) -> dict:
    """R17 (DESIGN-default-agent-1211 §5.2): {items, main = first switchable}. decide() wins; the zone only orders."""
    g = json.loads(DATA.read_text(encoding="utf-8"))["guide"]
    region, route = res["hint"]["region"], res["route"]
    ids = res["available"] + ["antigravity"] * (region != "CN") if route == "official" else \
        g["order"][region if region in RESTRICTED else "CN" if route == "kimi" else "*"]
    dom, a, b = {d.pop("id"): d for d in domestic_routes()}, ark_info(), bailian_info()
    extra = {"ark": {"url": a["signup_url"], "checked": a["prices_checked"], "price": _tiers(a["tiers"])},
             "bailian": {"url": b["buy_url"], "price": _tiers(b["tiers"])},
             "kimi": {"url": res["link"]["link"], "invite": res["link"]["invite"], "hosts": data()["hosts"]}}
    out = []
    for i in ids:
        if res["signals"].get({"claude": "anthropic", "codex": "openai"}.get(i)) == "region":
            continue
        it = {**dom.get(i, {}), **g["items"][i], **extra.get(i, {})}
        it.pop("model", None)
        try:
            stale = (now or time.time()) - time.mktime(time.strptime(it["checked"], "%Y-%m-%d")) > g["stale_days"] * 86400
        except (KeyError, TypeError, ValueError):
            stale = True
        if stale:
            it["price"] = {"zh": f"{it['price']['zh']}（{GUIDE[0][1]}）", "en": f"{it['price']['en']} ({GUIDE[1][1]})"}
        if _on_hosts(it["url"], tuple(it["hosts"])):
            out.append({**it, "id": i, "rank": len(out) + 1, "stale": stale, "soon": bool(it.get("soon")),
                        "cmd": it.get("cmd") or it["setup"]})
    return {"items": out, "main": next((it["id"] for it in out if not it["soon"]), None)}


def guide_lines(res: dict, lang: str) -> list[str]:
    i, z = (0, "zh") if lang == "zh" else (1, "en")
    return [GUIDE[i][0]] + [f"  {it['rank']}. {it.get('name_zh' if i == 0 else 'name', it['name'])}"
                            + (f" [{GUIDE[i][2]}]" if it["soon"] else "") + f" — {it['fit'][z]}; {it['price'][z]}; "
                            + link_line({"link": it["url"], "invite": it.get("invite")}, lang) + f" · `{it['cmd']}`"
                            + (f" {it['login'][z]}" if "login" in it else "") for it in res["guide"]["items"]]


def bailian_steps(lang: str) -> list[str]:
    from . import bailian
    b = bailian_info()
    if lang == "zh":
        return [f"价格（个人版，按 Credits 计量）：{bailian.tiers_text('token-plan', 'zh')}。Standard 起可同时跑 3–4 个 Agent。",
                f"主人在 {b['buy_url']} 订阅 Token Plan 个人版，在控制台「套餐专属 API Key」新建 key（不要发到聊天里）。",
                "你运行 `agentj provider bailian`：把百炼写进 OpenCode 配置（已有的配置不动），并直接打开手机密钥卡；"
                f"主人只把 key 粘贴进手机密钥卡（{b['key_env']}）。",
                f"`agentj service restart`，然后 `agentj agent switch opencode --model {b['model']}`"
                f"（能看图，截图、浏览器自动化都用得上；省额度用 {b['model_light']}）。"
                "也可以用阿里自己的 Qwen Code：`agentj agent switch qwen`（同一把 key）。",
                "⚠ " + bailian.TERMS["zh"]]
    return [f"Prices (personal, metered in Credits): {bailian.tiers_text('token-plan', 'en')}. Standard and up run 3–4 Agents at once.",
            f"The owner subscribes to Token Plan (personal) at {b['buy_url']} and creates the plan's own API key in the console "
            "(never paste it into chat).",
            "You run `agentj provider bailian`: it adds Bailian to OpenCode's config (existing settings untouched) and opens the phone "
            f"key card; the owner pastes the key only into the phone's key card ({b['key_env']}).",
            f"`agentj service restart`, then `agentj agent switch opencode --model {b['model']}` (reads images — screenshots and "
            f"browser work; lighter: {b['model_light']}). Alibaba's own Qwen Code works too: `agentj agent switch qwen` (same key).",
            "⚠ " + bailian.TERMS["en"]]


HARNESS_OPTIONS = ("opencode", "kimi")


def kimi_cli_steps(lang: str) -> list[str]:
    if lang == "zh":
        return ["装 Kimi Code CLI（官方，2.2.0 或更新）：`curl -fsSL https://code.kimi.com/kimi-code/install.sh | bash`"
                "（不用 Node.js；也可以 `npm install -g @moonshot-ai/kimi-code`）。",
                "登录（二选一）：手机 设置 → 紧急修复 →「AI 登录救援」→ Kimi Code 设备码登录；或主人在Agent J 主机终端运行 `kimi login --region mainland-cn`"
                "（海外站 kimi.ai 的会员用 `--region global`）。也可以用上面第 3 步的手机密钥卡存 KIMI_API_KEY。",
                "`agentj agent switch kimi`（kimi.ai 的会员加 `--region global`）：先无头测试，能用才切，失败自动切回。"]
    return ["Install Kimi Code CLI (official, 2.2.0 or newer): `curl -fsSL https://code.kimi.com/kimi-code/install.sh | bash` "
            "(no Node.js needed; or `npm install -g @moonshot-ai/kimi-code`).",
            "Sign in (either): phone Settings → Emergency repair → AI login rescue → Kimi Code device code; or the owner runs `kimi login --region mainland-cn` "
            "in a terminal (`--region global` for a kimi.ai membership). The key card of step 3 (KIMI_API_KEY) works too.",
            "`agentj agent switch kimi` (add `--region global` for kimi.ai): tested headless first, switched only if it works, "
            "switched back on failure."]


def link_line(inv: dict, lang: str) -> str:
    """The link and its disclosure TOGETHER — never one without the other."""
    if not inv["invite"]:
        return inv["link"]
    return f"{inv['link']}（{DISCLOSURE['zh']}）" if lang == "zh" else f"{inv['link']} ({DISCLOSURE['en']})"


HEAD = {
    "official": ("Claude Code / Codex 在这台Agent J 主机上能连通：按 install.md 的规则选（只有一个能用就用它，多个就问主人）。",
                 "Claude Code / Codex can be reached from the Agent J host: follow the install.md rule (one usable → that one; "
                 "several → ask the owner)."),
    "kimi": ("这台Agent J 主机所在地区用不了 Claude Code 和 Codex。按下面选，让主人拍板：",
             "Claude Code and Codex are not available where the Agent J host is. Pick by the rule below and let the owner decide:"),
    "offline": ("Claude Code、Codex、Kimi 都连不上：先检查这台Agent J 主机的网络，再运行一次 `agentj agent route`。",
                "Neither Claude Code, Codex nor Kimi can be reached: check the Agent J host's network first, then run "
                "`agentj agent route` again."),
    "unsure": ("没能确认 Claude Code / Codex 在这里能不能用：先按 install.md 的规则试；第一条消息就失败（地区不支持）时，按下面选：",
               "Could not confirm whether Claude Code / Codex work here: try them first (install.md rule); if the first "
               "message fails (region not supported), pick by the rule below:"),
}
HINT_NOTE = ("（只按本机时区判断，没有实测成功；装好后用 `agentj agent switch --scan` 确认。）",
             "(Judged from the Agent J host's time zone only, not measured; confirm with `agentj agent switch --scan` later.)")
PICK = (("  · 中国大陆、从零开始：首推 **火山方舟 Agent Plan**，先买 **Medium**（含 Kimi K3.1 Pro）。",
         "  · 香港 / 海外：**Kimi 会员** Plus 或更高档（海外访问按美元收费）。",
         "  · 已经有其中某一家的：继续用那一家，不用再买。"),
        ("  · Mainland China, starting from zero: first choice **Volcano Ark Agent Plan** — buy **Medium** first (it includes "
         "Kimi K3.1 Pro).",
         "  · Hong Kong / overseas: a **Kimi membership**, Plus or higher (billed in USD outside the mainland).",
         "  · Already paying for one of them: keep using it — no second plan."))
ARK_HEAD = ("火山方舟 Agent Plan（中国大陆首推；OpenCode 或 Claude Code）：",
            "Volcano Ark Agent Plan (first choice in mainland China; OpenCode or Claude Code):")
KIMI_HEAD = ("Kimi 会员（香港 / 海外首推，澳门也是，大陆也能用；Plus 或更高档，用 OpenCode 接入）：",
             "Kimi membership (first choice in Hong Kong / Macau / overseas; works in the mainland too; Plus or higher, through OpenCode):")
GLOBAL_NOTE = ("  注：kimi.com 买的会员，key 在 api.kimi.com 和 api.kimi.ai 两个地址都能用（实测）。在海外站 kimi.ai 买的会员用 "
               "{model_global}，验证地址 {verify_url_global}。",
               "  Note: a kimi.com membership key works on both api.kimi.com and api.kimi.ai (measured). For a membership bought "
               "on kimi.ai, use {model_global} and verify against {verify_url_global}.")
REASON = {"region": ("不服务此地区", "region not served"), "unreachable": ("连不上", "unreachable"), "ok": ("能连通", "reachable"),
          "unknown": ("没能确认", "not confirmed"), "skipped": ("未探测", "not probed")}


def render(res: dict, lang: str) -> str:
    i = 0 if lang == "zh" else 1
    s = res["signals"]
    out = [("AI 路线" if i == 0 else "AI route") + f": {res['route']}",
           " · ".join(f"{lab} {REASON.get(s[k], (s[k], s[k]))[i]}"
                      for k, lab in (("anthropic", "Claude Code"), ("openai", "Codex"), ("kimi", "Kimi"))),
           HEAD[res["route"]][i]]
    if res["confidence"] == "hint":
        out.append(HINT_NOTE[i])
    if res["route"] in ("kimi", "unsure"):
        out += list(PICK[i])
        ark_block = [ARK_HEAD[i], *(f"  {n}. {t}" for n, t in enumerate(ark_steps(lang), 1))]
        ark_first = res.get("primary") != "kimi"
        if ark_first:
            out += ark_block
        out.append(KIMI_HEAD[i])
        out.append("→ " + link_line(res["link"], lang))
        out += [f"  {n}. {t}" for n, t in enumerate(steps(lang, res["env_file"]), 1)]
        out.append(GLOBAL_NOTE[i].format(**data()))
        out.append("或者不用 OpenCode，用 Kimi 自己的 Kimi Code CLI 接同一个会员（让主人选）：" if i == 0 else
                   "Or, instead of OpenCode, Kimi's own Kimi Code CLI on the same membership (let the owner choose):")
        out += [f"  {n}. {t}" for n, t in enumerate(kimi_cli_steps(lang), 1)]
        out.append("也可以：阿里百炼 Token Plan 个人版（中国大陆，OpenCode 或 Qwen Code；先看下面的数据条款）：" if i == 0 else
                   "Also possible: Alibaba Cloud Bailian Token Plan, personal (mainland China, OpenCode or Qwen Code; read its "
                   "data terms below first):")
        out += [f"  {n}. {t}" for n, t in enumerate(bailian_steps(lang), 1)]
        if not ark_first:
            out += ark_block
        out.append("备选：" if i == 0 else "Alternatives:")
        out += [f"  - {a[lang]} {a['url']} — `{a['how']}`" + (f"（{a['env']}）" if lang == "zh" and a.get("env") else
                f" ({a['env']})" if a.get("env") else "") for a in res["alternatives"]]
        out.append("已经有其中某个服务账号的，继续用已有账号。" if i == 0 else
                   "Already have an account with one of these? Keep using it.")
    if res.get("guide"):
        out += guide_lines(res, lang)
    return "\n".join(out)


# ------------------------------------------------------------------ the whole thing
def _env_file() -> str:
    from . import service
    home = os.path.expanduser("~")
    p = service.env_file(service.name())
    return "~" + p[len(home):] if p.startswith(home + os.sep) else p


def run(st=None, environ: dict | None = None, signals: dict | None = None, call=None, use_platform: bool = True) -> dict:
    s = signals or reach(environ)
    h = hint(environ)
    res = decide(s["anthropic"], s["openai"], s.get("kimi", "unknown"), h["region"])
    res.update(signals=s, hint=h, checked_at=int(time.time()), env_file=_env_file(),
               link=invite(st, call, use_platform and res["route"] in ("kimi", "unsure")),
               model=data()["model"], key_env=data()["key_env"], alternatives=alternatives(h["region"]),
               harness_options=list(HARNESS_OPTIONS) if res["route"] in ("kimi", "unsure") else [],
               bailian=bailian_info() if res["route"] in ("kimi", "unsure") else None,
               primary=primary(h["region"]) if res["route"] in ("kimi", "unsure") else None,
               ark=ark_info() if res["route"] in ("kimi", "unsure") else None)
    res["guide"] = guide(res)
    _save(st, res)
    return res


def _save(st, res: dict) -> None:
    """Remember the answer for the first-run card (no network there). Codes and the link only; never a key."""
    if st is None or not st.exists():
        return
    try:
        from . import first_run
        keep = {k: res[k] for k in ("route", "confidence", "checked_at")}
        keep.update(region=res["hint"]["region"], link=res["link"])
        st.write_private(first_run._dir(st) / CACHE, json.dumps(keep, ensure_ascii=False, sort_keys=True).encode())
    except Exception:   # noqa: BLE001 — a cache, never a failure
        pass


def cached(st, max_age: int = 7 * 24 * 3600) -> dict | None:
    try:
        rec = json.loads((st.root / "setup" / CACHE).read_text(encoding="utf-8"))
    except (OSError, ValueError, AttributeError):
        return None
    if not isinstance(rec, dict) or rec.get("route") not in ROUTES or time.time() - int(rec.get("checked_at") or 0) > max_age:
        return None
    link = rec.get("link") if isinstance(rec.get("link"), dict) else {}
    ok = _on_hosts(link.get("link"), tuple(data()["hosts"]))
    rec["link"] = {"link": ok, "official": data()["official_url"], "invite": bool(link.get("invite")), "source": "cache"} \
        if ok else invite(use_platform=False)
    return rec


def journal_entry(v) -> dict | None:
    """The checklist journal's copy ({route, link}), re-validated on every read: a link off the Kimi hosts is dropped."""
    if not isinstance(v, dict) or v.get("route") != "kimi" or not isinstance(v.get("link"), dict):
        return None
    link = _on_hosts(v["link"].get("link"), tuple(data()["hosts"]))
    return {"route": "kimi", "link": {"link": link, "official": data()["official_url"], "invite": v["link"].get("invite") is True,
                                       "source": "journal"}} if link else None


def main(st=None, as_json: bool = False, lang: str = "zh", out=None) -> int:
    out = out or sys.stdout
    res = run(st)
    if as_json:
        print(json.dumps({**res, "disclosure": DISCLOSURE if res["link"]["invite"] else None}, ensure_ascii=False), file=out)
    else:
        print(render(res, lang), file=out)
    return 0
