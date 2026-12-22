"""Exact-session native slash transport. Never type into a busy/blocked pane."""
from .shared_interrupt import herdr_bin, locate, no_herdr, no_pane, _run


def send(session, text):
    if not (text == '/clear' or text == '/compact' or text.startswith('/compact ')) or any(c in text for c in '\r\n\x1b\x00'):
        return 'refused'
    binary = herdr_bin()
    if not binary:
        return no_herdr()
    pane, status = locate(session, binary)
    if not pane:
        return no_pane(binary)
    if status not in ('idle', 'done'):
        return 'not_idle'
    # Herdr prompt also refuses blocked panes; never issue send-keys/Enter.
    return 'sent' if _run(binary, 'agent', 'prompt', pane, text) is not None else 'input_failed'



NO_BINARY = ('no_herdr', 'herdr_refused', 'herdr_unofficial', 'herdr_unchecked')
ROUTELESS = (*NO_BINARY, 'no_exact_pane', 'herdr_old_server', 'herdr_old_client', 'claude_too_old')
# One state, one thing to do. {name}: the command to send again from the phone.
WHY = {
    'no_herdr': ('Agent J 主机上没装 Herdr，手机命令送不进你自己打开的 Claude Code 窗口。请在 Agent J 主机上运行 `curl -fsSL https://herdr.dev/install.sh | sh` 装好，'
                 '在 Herdr 里运行 `claude --continue` 接着这段对话，然后从手机再发一次 /{name}。',
                 'Herdr is not installed on the Agent J host, so phone commands cannot get into the Claude Code window you opened. On the '
                 'computer run `curl -fsSL https://herdr.dev/install.sh | sh`, continue this conversation inside Herdr with '
                 '`claude --continue`, then send /{name} from the phone again.'),
    'herdr_refused': ('Herdr 已经装了，但这一份没通过安全检查，Agent J 不会运行它。请在 Agent J 主机上运行 `curl -fsSL https://herdr.dev/install.sh | sh` 重装，'
                      '然后从手机再发一次 /{name}。',
                      'Herdr is installed, but this copy did not pass the safety check, so Agent J does not run it. On the computer run '
                      '`curl -fsSL https://herdr.dev/install.sh | sh` to reinstall it, then send /{name} from the phone again.'),
    'herdr_unofficial': ('找到了 Herdr，但它和 Herdr 官方发布的版本对不上，Agent J 不会运行它。请在 Agent J 主机上运行 `curl -fsSL https://herdr.dev/install.sh | sh` '
                         '换成官方版本，然后从手机再发一次 /{name}。',
                         'Herdr was found, but it does not match any official Herdr release, so Agent J does not run it. On the computer run '
                         '`curl -fsSL https://herdr.dev/install.sh | sh` to get the official version, then send /{name} from the phone again.'),
    'herdr_unchecked': ('找到了 Herdr，但现在连不上官方发布清单，还没法核对这个版本。请确认 Agent J 主机能上网，过十分钟从手机再发一次 /{name}。',
                        'Herdr was found, but the official release list cannot be reached to check this version. Make sure the computer is '
                        'online and send /{name} from the phone again in ten minutes.'),
    'no_exact_pane': ('Herdr 已经装了，但这段对话不是开在 Herdr 里的。请在 Agent J 主机上退出这个 Claude Code 窗口，到 Herdr 里运行 `claude --continue` '
                      '接着这段对话，然后从手机再发一次 /{name}。',
                      'Herdr is installed, but this conversation is not open inside it. On the computer exit this Claude Code window, run '
                      '`claude --continue` inside Herdr, then send /{name} from the phone again.'),
    'herdr_old_server': ('Herdr 更新过了，但正在运行的还是旧版本，两边连不上。请在 Agent J 主机上运行 `herdr server stop`（会关掉 Herdr 里的窗口），重新打开 Herdr 后运行 '
                         '`claude --continue`，然后从手机再发一次 /{name}。',
                         'Herdr was updated, but the one running is still the old version and the two cannot talk. On the computer run '
                         '`herdr server stop` (it closes the windows in Herdr), open Herdr again and run `claude --continue`, then send /{name} '
                         'from the phone again.'),
    'herdr_old_client': ('Agent J 找到的 Herdr 比正在运行的旧，两边连不上。请在 Agent J 主机上运行 `herdr update`，然后从手机再发一次 /{name}。',
                         'The Herdr that Agent J found is older than the one running, and the two cannot talk. On the computer run '
                         '`herdr update`, then send /{name} from the phone again.'),
    'claude_too_old': ('这段对话用的 Claude Code 太旧。请在 Agent J 主机上运行 `claude update`，再在「设置 → 紧急修复」点「重启 Agent」，然后从手机再发一次 /{name}。',
                       'This conversation runs a Claude Code that is too old. On the computer run `claude update`, tap Settings → Emergency '
                       'repair → Restart Agent, then send /{name} from the phone again.'),
}


def failed(lang, name, why):
    en = lang == 'en'
    act = ({'compact': '压缩', 'clear': '清空', 'model': '切换'}, {'compact': 'compacted', 'clear': 'cleared', 'model': 'switched'})[en][name]
    head = f'Not {act}: ' if en else f'没{act}：'
    if why in WHY:
        return head + WHY[why][en].format(name=name)
    mode = ('在「设置 → 安全 → 会话模式」选「独立会话」，保存后在「紧急修复」点「重启服务」（工作文件夹是主目录会先提示）',
            'Settings → Safety → Session mode → Use a separate session, save, then Emergency repair → Restart service (a home work folder is flagged first)')[en]
    return head + (f'/{name} 这次没送进桌面会话，稍后在手机上再试；长期：{mode}。',
                   f'/{name} did not reach the desktop session; retry from the phone later, or for good: {mode}.')[en]
