"""Host-held refusal provenance for diagnostics/caching; never an approval decision."""
from .text import pick

DETACHED_BASH = (
    'busy run --detach 无法保证 Bash 脚本沿用当前会话的权限，未启动。不要自动重试。'
    '主人如需在当前会话前台运行，可另行请求 agentj busy run -- bash ./job.sh，仍按原权限检查。',
    'busy run --detach cannot preserve session permissions for Bash scripts. Nothing started. Do not retry automatically. '
    'The owner may separately request a foreground run in this session with agentj busy run -- bash ./job.sh. '
    'The usual permission checks apply.',
)

def reason(receipt):
    value=receipt.get('reason') if isinstance(receipt,dict) else None
    return value if isinstance(value,str) and value else 'unknown'

def owner_denied(receipt):
    return reason(receipt)=='device'

OUTCOMES = {
    'device': 'denied',
    'dismissed': 'dismissed',
    'verification_failed': 'verification_failed',
    'timeout': 'timeout',
    'unresolved_execution': 'undecidable',
}


def outcome_fields(why):
    return {'outcome': OUTCOMES[why]} if why in OUTCOMES else {}


def message(why,lang='zh',detail=None):
    messages={
        'device':('主人在已配对设备上拒绝了这次操作。','The owner denied this operation on a paired device.'),
        'owner_denied_before':('这一轮同一发起方的同类操作已被主人拒绝，本次未再弹卡。','The owner already denied this actor’s same category in this turn; no new card was shown.'),
        'timeout':('等待确认超时，主人没有作出拒绝。','Confirmation timed out; the owner did not deny it.'),
        'dismissed': ('主人关闭了确认卡，操作未执行。可以继续其他步骤，请勿自行重发这项确认。',
                      'The owner closed the confirmation card. The operation did not run. Continue independent steps without sending this confirmation again.'),
        'verification_failed': ('验证失败，操作未执行。请继续其他步骤，等主人重新发起后再请求确认。',
                                'Verification failed and the operation did not run. Continue independent steps. Request confirmation again only on a fresh owner request.'),
        'unresolved_execution': ('主机无法判断这条启动命令实际执行的动作，未执行。',
                                 'The host could not determine what this launcher would execute. The operation did not run.'),
        'unanswered':('手机上的这张卡没有人作答，操作未执行；这不是主人拒绝。','Nobody answered this card on the phone. The operation did not run; the owner did not deny it.'),
        'agent_gone':('发起会话已结束，请求已取消；这不是主人拒绝。','The initiating session ended and the request was cancelled; the owner did not deny it.'),
        'superseded':('旧请求已被替换并取消；这不是主人拒绝。','The old request was replaced and cancelled; the owner did not deny it.'),
        'serve_stop':('主机已停止，请求未执行；这不是主人拒绝。','The host stopped without executing the request; the owner did not deny it.'),
        'estop':('已急停，请求未执行。','Emergency stop is active; the request was not executed.'),
    }
    text=pick(lang,*messages.get(why,('主机未批准本次操作，未确认是主人拒绝。','The host did not approve this operation; an owner refusal is not established.')))
    if isinstance(detail,str) and detail.strip() and detail.strip() not in ('已拒绝。','Denied by paired phone or timeout.'):
        text+=' '+detail.strip()[:600]
    return text


def _owner_texts():
    """Both languages of serve's paired-device decline (sysmigrate.DECLINED) — security r1 F2."""
    try:
        from .sysmigrate import DECLINED
        return frozenset(DECLINED)
    except Exception:  # noqa: BLE001 — the literal pair below is the same text
        return frozenset(('用户在手机上拒绝了这个操作。', 'The owner declined this on the phone.'))


# Who refused decides what the Agent can do next (vr-cloud-sameowner-turns-1224): the harness, Agent J, or the owner.
HARNESS_NEXT = ('Next step: do it another way inside that sandbox, or tell the owner which setting blocks it. Only the owner '
                'changes that setting: `agentj codex-sandbox status` on this computer shows it.')
AGENTJ_NEXT = ('Next step: continue with what does not need this step, and tell the owner what is left; it runs when the owner '
               'asks for it from their remote, the local terminal or their other linked device. Do not retry it in this turn.')
OWNER_NEXT = 'Next step: do not retry it or look for a way around; ask the owner what they want instead.'


def dispatch_note(category):
    """After a refused background dispatch: Agent J decided, and the one thing that changes the answer."""
    if category == 'host_unreachable':
        return 'Nobody refused it: the Agent J host did not answer. Next step: check `agentj service status`, then dispatch once more.'
    text = 'Refused by Agent J, not by the owner and not by the harness. Next step: '
    if category in ('source_unverified', 'caller_unverified', 'caller_not_live'):
        return text + ('run the same command directly in the current session, in a turn from the owner, their other linked device '
                       'or a notice about work they started; if this already was one, do the work in this turn instead.')
    if category == 'stopped':
        return text + 'wait until the owner lifts the emergency stop.'
    return text + 'correct what the message names, then dispatch once more.'


def model_note(result, why, cls=None):
    """The model-facing line for a declined native request. `result` is the host decision dict (its `reason`, if any)."""
    why = why.strip() if isinstance(why, str) else ''
    msg = result.get('message') if isinstance(result, dict) else None
    if cls is None and (owner_denied(result) or reason(result) == 'owner_denied_before'
                        or (isinstance(msg, str) and msg.strip() in _owner_texts())):
        return ' '.join(('Agent J approval result: refused by the owner on a paired device.', why, OWNER_NEXT))
    cls = cls or reason(result)
    if cls == 'outside_codex_sandbox':
        return ' '.join(('Harness result: NOT refused by the owner (ignore the native "rejected by user" wording) and not by an '
                         'Agent J rule; the step is outside the Codex sandbox or approval setting this session runs with.',
                         why, HARNESS_NEXT))
    if cls in ('dismissed', 'verification_failed', 'timeout', 'unresolved_execution'):
        detached = cls == 'unresolved_execution' and msg == ' / '.join(DETACHED_BASH)
        return ('Agent J approval result (use this in place of the native decline label): '
                + (DETACHED_BASH[1] if detached else message(cls, 'en')))
    if cls == 'unknown':
        return 'Agent J approval result: declined; reason unknown; treat as refused, do not retry another way. ' + why
    text = ('Agent J approval result: NOT refused by the owner (ignore the native "rejected by user" wording); '
            f'refused by Agent J policy: {cls}. ' + why)
    if cls.startswith('off_list_write_'):
        # The frozen off-list rule names every request outside its closed read list "write" (find, grep, journalctl,
        # ls -t, a path outside the working folder, a pipe or redirect): say so instead of claiming the command writes.
        text += (' Note: this class covers every request outside the closed read list for this source (for example find, '
                 'grep, journalctl, a pipe or redirect, or a path outside the working folder), not only commands that write.')
    if cls == 'arguments_too_large':
        return text + ' Next step: send shorter arguments, for example a file path instead of its content.'
    return text + ' ' + AGENTJ_NEXT
