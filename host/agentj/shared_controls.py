"""Exact-session native slash transport. Never type into a busy/blocked pane."""
from .shared_interrupt import herdr_bin, locate, _run


def send(session, text):
    if not (text == '/clear' or text == '/compact' or text.startswith('/compact ')) or any(c in text for c in '\r\n\x1b\x00'):
        return 'refused'
    binary = herdr_bin()
    if not binary:
        return 'no_herdr'
    pane, status = locate(session, binary)
    if not pane:
        return 'no_exact_pane'
    if status not in ('idle', 'done'):
        return 'not_idle'
    # Herdr prompt also refuses blocked panes; never issue send-keys/Enter.
    return 'sent' if _run(binary, 'agent', 'prompt', pane, text) is not None else 'input_failed'



ROUTELESS = ('no_herdr', 'no_exact_pane')


def failed(lang, name, why):
    en = lang == 'en'
    act = ({'compact': '压缩', 'clear': '清空'}, {'compact': 'compacted', 'clear': 'cleared'})[en][name]
    mode = ('在「设置 → 安全 → 会话模式」选「独立会话」，保存后在「紧急修复」点「重启服务」（工作文件夹是主目录会先提示）',
            'Settings → Safety → Session mode → Use a separate session, save, then Emergency repair → Restart service (a home work folder is flagged first)')[en]
    if why not in ROUTELESS:
        return (f'没{act}：/{name} 这次没送进桌面会话，稍后在手机上再试；长期：{mode}。',
                f'Not {act}: /{name} did not reach the desktop session; retry from the phone later, or for good: {mode}.')[en]
    return (f'没{act}：这段对话开在你自己的 Claude Code 窗口里，Agent J 无法安全地把命令送进这个窗口，消息里的 /{name} 只算文字。'
            f'不回主机：① 不管它，快满时 Claude Code 通常自己压缩，交接会接上；② {mode}，之后手机能直接压缩、清空。'
            f'装好 Herdr、窗口可定位后，从手机再发一次 /{name} 即可。',
            f'Not {act}: this conversation runs in your own Claude Code window; Agent J cannot safely deliver commands into this window, '
            f'and a /{name} in a message is only text. Without the computer: 1) leave it; Claude Code usually compacts itself when '
            f'nearly full and the handoff carries over; 2) {mode}; then the phone can compact and clear. '
            f'Once Herdr is installed and the window can be located, send /{name} from the phone again.')[en]
