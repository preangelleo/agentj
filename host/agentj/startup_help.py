"""Fixed startup diagnostics: no provider exception, environment value or guessed cause."""
CODES = {"launch", "listen", "prepare", "events", "session", "start_failed", "start_timeout", "no_reply", "timeout", "call_failed", "native_failed"}


def category(reason=None):
    """Closed, structured reasons only. Startup timeouts do not prove a network fault."""
    return {'network': 'network', 'provider_probe_network': 'network', 'provider_probe_tls': 'network',
            'provider_probe_timeout': 'network', 'region': 'region', 'unsupported_country': 'region',
            'auth': 'auth', 'login': 'auth', 'no_key': 'auth', 'provider_probe_auth': 'auth',
            'access': 'access', 'model': 'model', 'model_missing': 'model',
            'provider_probe_model_or_endpoint': 'model', 'provider_probe_model': 'model',
            'rate_limit': 'quota', 'quota_window': 'quota', 'balance': 'quota',
            'provider_probe_rate_limit': 'quota', 'server': 'server', 'provider_probe_server': 'server',
            'missing': 'installation'}.get(reason, 'unknown')


def domestic_note(lang='zh'):
    # Existing registered setup paths; reply links ask the current main Agent.
    # They do not execute a CLI command, buy a plan or enable a paid model.
    from .ai_route import domestic_routes
    routes = domestic_routes()
    facts = '; '.join(f"{r['name'] if lang.startswith('en') else r['name_zh']} ({'/'.join(r['harnesses'])}; {r['setup']})" for r in routes)
    if lang.startswith('en'):
        return ('If mainland availability is the issue, choose [Volcano Ark](reply:Help me select Volcano Ark), '
                '[Alibaba Bailian](reply:Help me select Alibaba Bailian), or [Kimi](reply:Help me switch to Kimi). '
                f'Existing provider setup/switch paths: {facts}. '
                'Confirm plan/API compatibility first; no purchase or paid model is enabled automatically. Keys stay on the phone key card.')
    return ('若是中国大陆可用性问题，可选择[火山方舟](reply:帮我选择火山方舟)、[阿里百炼](reply:帮我选择阿里百炼)或'
            f'[Kimi](reply:帮我切换Kimi)，沿现有服务商配置/切换路径办理：{facts}。'
            '先确认套餐与 API 兼容性，不自动购买或启用付费模型；密钥只填手机密钥卡。')


# Why OpenCode did not start (phone, doctor): zh, en, the line, a note on it zh, en
WHY = {
    "missing": ("后台服务没找到 OpenCode", "the background service finds no OpenCode", "agentj service install", "先装好 OpenCode。", "Install OpenCode first. "),
    "plugin": ("另一个 Agent J 的插件挡住了这一个：{at}/agentj-dispatch", "another Agent J's plugin is in the way: {at}/agentj-dispatch", "rm -rf {at}/agentj-dispatch && agentj service restart",
               "那个 Agent J 不用了才删。", "Only if that Agent J is no longer used. "),
    "fence": ("隔离开着，沙箱挡住了 OpenCode 和 Agent J 的联系", "isolation keeps OpenCode from reaching Agent J", "agentj config set agent.isolation false",
              "先更新 Agent J；还不行，再由你决定要不要关掉隔离，手机会请你确认。", "Update Agent J first. Turning isolation off is your choice; the phone asks you. "),
    "slow": ("OpenCode 启动超时", "OpenCode was not ready in time", "agentj service restart", "", ""),
    "exited": ("OpenCode 刚启动就退出了", "OpenCode ended as it started", "cd {at} && opencode serve", "看它自己报什么错。", "See its own error. "),
    "api": ("OpenCode 的回答和这个版本的 Agent J 对不上", "OpenCode answers in a way this Agent J does not know", "opencode upgrade && agentj service restart", "", ""),
}


def why(cause, at) -> list:
    import shlex
    return [x.replace("{at}", shlex.quote(str(at))) for x in WHY[cause]]


def why_notice(cause, at, phase, lang="zh") -> str:
    zh, en, line, note, note_en = why(cause, at)
    return ((f"OpenCode did not start and your message was not delivered: {en}.\n{note_en}In a terminal on the computer:" if lang.startswith("en") else
             f"OpenCode 没起来，这条消息没有交给它。原因：{zh}。\n{note}在 Agent J 主机的终端里粘贴：")
            + f"\n```sh\n{line}\n```\nAJ_START_OPENCODE_{phase.upper()}")


def guidance(kind: str, phase: str, lang: str = "zh", *, reason=None) -> str:
    phase = phase if phase in CODES else "start_failed"
    code = "AJ_START_" + kind.upper() + "_" + phase.upper()
    if lang.startswith("en"):
        text = (f"Diagnostic code: {code}. Cause: {category(reason)}. Run agentj doctor --offline to check the background service's PATH, HOME and proxy settings; "
                "a working terminal command can have a different environment. An unknown cause does not establish a key or network failure.")
    else:
        text = (f"原因码：{code}。原因分类：{category(reason)}。运行 agentj doctor --offline 检查后台服务的 PATH、HOME 和代理；"
                "终端能运行时，后台服务的环境也可能不同。未知原因不能据此判定 Key 或网络失效。")
    return text + ('\n' + domestic_note(lang) if category(reason) in ('network', 'region') else '')
