"""Attach one checked file to the admitted owner turn; never select a recipient."""
import asyncio
import json
import os
import sys
from . import media, owner_call, privacy, provenance, history
from .wechat_filename import file_name


def request(path, label='', cwd=None, *, delivery=None):
    # Shell argv expands ~/ before CLI entry; native tool input still has the tilde.
    if isinstance(path, str) and path.startswith('~/'):
        path = os.path.expanduser(path)
    req = {'t': 'file_show', 'path': path, 'label': label, 'cwd': os.path.abspath(cwd or os.getcwd())}
    if delivery is not None:
        req['delivery'] = delivery
    return req


def cli(args):
    from . import elevate, names
    from .state import State
    st = State()
    try:
        result = elevate.client_request(st, request(args.path, args.label, delivery=getattr(args, 'delivery', None)), timeout=30,
                                        path=os.environ.get(elevate.ENV) or names.elevate_sock(st))
    except (OSError, ValueError):
        result = failure('broker_unavailable')
    if result.get('result') == 'unavailable':
        result = failure('broker_unavailable')
    hints = SEND_FAILURE_HINTS if getattr(args, 'delivery', None) == 'wechat' else FAILURE_HINTS
    if (hint := hints.get(result.get('why'))) and 'hint' not in result:
        result['hint'] = hint
    print(json.dumps(result, ensure_ascii=False) if args.json else result.get('result', 'failure') + ': ' + result.get('why', ''))
    if not args.json and (result.get('result') == 'queued' or 'hint' in result):
        print(result.get('hint') or json.dumps(result, ensure_ascii=False))
    sys.exit(0 if result.get('result') in ('queued', 'attached_to_page') else 1)


def status_cli(args):
    """st_AJrC: the final result of one queued file show / send, read back by its ticket (waits up to STATUS_WAIT s)."""
    from . import elevate, names
    from .state import State
    st = State()
    try:
        result = elevate.client_request(st, {'t': 'file_status', 'ticket': args.ticket}, timeout=STATUS_WAIT + 15,
                                        path=os.environ.get(elevate.ENV) or names.elevate_sock(st))
    except (OSError, ValueError):
        result = failure('broker_unavailable')
    if result.get('result') == 'unavailable':
        result = failure('broker_unavailable')
    print(json.dumps(result, ensure_ascii=False) if args.json else
          result.get('result', 'failure') + (': ' + result['why'] if result.get('why') else '') +
          ('\n' + result['hint'] if result.get('hint') else ''))
    sys.exit(1 if result.get('result') == 'failure' else 0)


def add_parser(sub):
    p = sub.add_parser('file', help='当前主人回合的文件 / Files in the active admitted owner turn')
    actions = p.add_subparsers(dest='file_action', required=True)
    show = actions.add_parser('show', help='附到当前页；不代表手机已下载 / Attach to current page; not a download receipt',
        description='POSIX Linux/macOS; Windows via WSL. Linux tested; macOS/WSL not verified. Requires a live admitted owner turn.')
    show.add_argument('path')
    show.add_argument('--label', default='')
    show.add_argument('--json', action='store_true')
    show.set_defaults(fn=cli)
    send = actions.add_parser('send', help='发送单个文件到自己已绑定的微信 / Send one file to your bound WeChat',
        description='Requires an exact admitted live owner turn. queued is pending; later FILE_SEND_RESULT reports platform acceptance, not delivery.')
    send.add_argument('path', help='文件须在本轮工作目录内；在目录外的 ~/.codex/generated_images 图片须先复制进去 / '
                                   'File must be inside the admitted work folder. Copy images from ~/.codex/generated_images there first if needed.')
    send.add_argument('--to', required=True, choices=['wechat'])
    send.add_argument('--json', action='store_true')
    send.set_defaults(fn=cli, label='', delivery='wechat')
    status = actions.add_parser('status', help='一次附件推送的最终结果 / Final result of one queued file show or send',
        description='queued only means pending. Run this with the ticket from the queued receipt to read attached_to_page, '
                    'sent_to_wechat or failure (with a plain-language hint). Waits up to 30 s.')
    status.add_argument('ticket')
    status.add_argument('--json', action='store_true')
    status.set_defaults(fn=status_cli)


HINT = '请在当前主人回合让 Agent 单独运行 `agentj file show PATH --json`，不要加 cd、&&、管道或重定向。'

OWNER_HINT = '请用已配对的遥控器在这个会话重新发消息，让 Agent 附上文件。'
OWED_HINT = ('文件太大，这条命令没有执行。回复结束后，主机会自己尝试把它送到主人的手机，并告诉主人结果。不用重试。 '
             'The file is too large, so this command did not run. After your reply the host tries to send it to the '
             'owner’s phone itself and tells the owner the result. No retry needed.')

FAILURE_HINTS = {
    'native_admission_missing': HINT + ' 要附到网页，请从已配对的遥控器提出请求。微信来的文件请求只能发回同一个绑定微信。'
                                       ' To attach to the Web App, ask from a paired remote. A file requested from WeChat can only go back to that same bound WeChat chat.',
    'no_owner_session': OWNER_HINT,
    'native_admission_expired': OWNER_HINT,
    'native_admission_ambiguous': '请用已配对的遥控器重新发消息，让 Agent 一次只附一个文件。',
    'native_admission_cwd_mismatch': '请让 Agent 在当前会话的工作目录单独运行附文件命令。',
    'native_admission_request_mismatch': HINT,
}


SEND_HINT = ('Ask from a paired remote or in a new message from your bound WeChat chat. Group, quoted and forwarded messages cannot request a file. '
             'Run `agentj file send PATH --to wechat --json` alone in the session’s work folder. queued is pending; wait for FILE_SEND_RESULT. '
             'Do not retry uncertain delivery. '
             '请从已配对的遥控器或在绑定微信私聊中亲自发一条新消息。群聊、引用和转发消息不能要文件。'
             '文件须在本轮工作目录内。单独运行发送命令，看到 queued 后等 FILE_SEND_RESULT。未确认送出时请勿自动重试。')

SEND_FAILURE_HINTS = {
    'native_admission_missing': SEND_HINT,
    'no_owner_session': '请在已绑定的微信私聊中发一条新消息，或从已配对的遥控器提出发送请求。 / Send a new message from your bound WeChat chat or ask from a paired remote.',
    'native_admission_expired': '这次文件发送请求已失效，请从已绑定的微信私聊或已配对的遥控器重新发起。 / This request expired. Ask again in your bound WeChat chat or from a paired remote.',
    'native_admission_cwd_mismatch': '请让 Agent 在当前会话的工作目录单独运行微信文件发送命令。',
    'native_admission_request_mismatch': '请核对这次微信文件发送命令里的路径与获准命令是否一致。',
    'binding_changed': '原来的微信连接或消息已失效。请确认微信已绑定，再在私聊中发一条新消息。 / The original WeChat binding or message is no longer active. Check the binding, then send a new private message.',
    'needs_message': '微信没有接受这次发送。请在已绑定的微信私聊中发一条新消息。 / WeChat declined the send. Send a new message in your bound private chat.',
    'type': '文件类型不支持，或后缀与内容不符。 / The file type is unsupported or its content does not match its extension.',
    'invalid_file_name': '文件名含微信无法安全接收的字符。 / This filename contains characters that cannot safely be sent to WeChat.',
    'provider_too_large': '微信服务拒绝了这个附件的大小。 / WeChat rejected this attachment because of its size.',
    'send_failed': '微信附件发送未获确认，请查看回执中的 delivery_unknown。 / WeChat did not confirm the file. Check delivery_unknown before retrying.',
    'download_unconfirmed': ('微信已经收下这个文件，但微信不会告诉 Agent J 你的手机有没有下载它，所以没法确认送到。请在微信里看一眼：'
                             '看到了就不用重发，看不到再让 Agent 重发。 / WeChat accepted the file, but WeChat never tells Agent J '
                             'whether your phone downloaded it, so delivery is not confirmed. Check WeChat: if it is there, do not '
                             'resend; if not, ask the Agent to send it again.'),
    'send_timeout': ('微信发送过了很久还没有结果，可能已经送出，也可能没有。请先在微信里看一眼，看不到再让 Agent 重发。 '
                     '/ The WeChat send took too long to report a result; it may or may not have gone out. Check WeChat first, '
                     'and ask the Agent to resend only if it is not there.'),
}

WECHAT_FILE_HINTS = {
    'wechat_page_forbidden': ('从微信提出的文件请求只能发回同一个绑定微信。要把文件附到网页，请从已配对的遥控器重新提出。 '
                              '/ A file requested from WeChat can only go back to that same bound WeChat chat. To attach it to the Web App, ask from a paired remote.'),
    'wechat_origin_invalid': ('请在已绑定的微信私聊中亲自发一条新消息来要文件。群聊、引用和转发消息不能用于这项操作。 '
                              '/ Ask for the file in a new message in your bound WeChat chat. Group, quoted and forwarded messages cannot request this operation.'),
}


STATUS_WAIT = 30           # s a `file status` call waits for a still-pending ticket
RESULT_SECS = 30           # s from a queued receipt to the native harness reporting that call; never answered → not_confirmed

_SESSION_GONE = ('这一轮主人对话在文件附上前已经结束或切换，文件没有附上。请主人在遥控器上再发一条消息，然后让 Agent 单独重新运行附件命令。',
                 'The owner turn ended or changed before the file was attached, so nothing was sent. '
                 'Ask the owner to send a new message from the remote, then run the file command again on its own.')
_SECRET = ('这个文件可能含密钥或私密内容，不能附到手机。', 'This file may contain keys or private data, so it cannot be attached to the phone.')
PAGE_FAILURES = {
    'too_big': ('文件{size_zh}超过手机可显示的 {limit} MiB 上限，没有附上。请先压缩（例如转成 JPEG 或缩小尺寸）后再附。',
                'The file{size_en} is over the {limit} MiB limit the phone can show, so it was not attached. '
                'Compress it first (for example convert to JPEG or scale it down), then attach the copy.'),
    'type': ('这种文件类型不能附到手机页面，或文件后缀与内容不符，没有附上。',
             'This file type cannot be attached to the phone page, or its extension does not match its content.'),
    'outside': ('文件不在本会话的工作目录内，没有附上。请先复制到工作目录，再对副本运行附件命令。',
                'The file is outside this session\u2019s working folder, so it was not attached. Copy it into the folder first.'),
    'gone': ('找不到这个文件（路径不对或已被删除），没有附上。', 'The file was not found (wrong path or deleted), so nothing was attached.'),
    'shape': ('附件命令里的路径或说明格式不对，没有附上。', 'The path or label in the file command is malformed, so nothing was attached.'),
    'secret': _SECRET, 'private': _SECRET, 'key_file': _SECRET, 'key_content': _SECRET, 'masked': _SECRET,
    'too_many': ('这一页的附件已达上限，没有再附上。请在新的一轮里再附。',
                 'This page already holds the maximum number of attachments. Attach it in a new turn.'),
    'failed': ('Agent J 主机读取或保存这个文件时出错，没有附上。请稍后重试一次。',
               'The Agent J host could not read or store the file, so it was not attached. Try once more later.'),
    'expired': _SESSION_GONE, 'owner_page_inactive': _SESSION_GONE, 'project_changed': _SESSION_GONE,
    'native_context_missing': _SESSION_GONE, 'no_owner_session': _SESSION_GONE, 'native_admission_expired': _SESSION_GONE,
    'not_confirmed': ('AI 工具在 {secs} 秒内没有回报这条附件命令的结果，文件没有附上。请在当前回合让 Agent 单独重新运行一次。',
                      'The AI tool did not report this file command within {secs} s, so nothing was attached. '
                      'Run the file command again on its own in the current turn.'),
    'native_failed': ('AI 工具报告附件命令没有正常结束，文件没有附上。请让 Agent 单独重新运行一次。',
                      'The AI tool reported that the file command did not finish normally, so nothing was attached. Run it again on its own.'),
    'not_downloaded': ('文件已附在对话里，但手机在 {secs} 秒内没有取走它（手机可能不在线、没打开这个对话，或大图要点一下才加载），所以还不能算送到。'
                       '请主人打开对话看一眼；一直取不到的话，让 Agent 重新附一次。',
                       'The file is on the conversation page, but the phone did not fetch it within {secs} s (the phone may be '
                       'offline, the conversation not open, or a large picture waits for a tap), so it does not count as delivered. '
                       'Ask the owner to open the conversation; if it still will not load, attach it again.'),
    'attach_stuck': ('Agent J 主机处理这个文件超过 {secs} 秒还没完成，已经停止，文件没有附上。请让 Agent 单独重新运行一次。',
                     'The Agent J host did not finish preparing the file within {secs} s and stopped, so nothing was attached. '
                     'Run the file command again on its own.'),
    'unknown_ticket': ('Agent J 主机上没有这次附件的记录（可能主机已重启或已超过 10 分钟）。请在当前回合重新运行附件命令。',
                       'The Agent J host has no record of this file request (it may have restarted or the ticket is over 10 minutes old). '
                       'Run the file command again in the current turn.'),
}


_OWNER_NOT_DOWNLOADED = ('手机 {secs} 秒内没有取走刚才附在对话里的文件（可能不在线、没打开那个对话，或大图要点一下才加载）。'
                         '文件还留在原对话里，打开后点一下就能重新加载。',
                         'The phone did not fetch the file attached to the conversation within {secs} s (it may be offline, '
                         'the conversation not open, or a large picture waits for a tap). It is still on that page; open it and tap to load it again.')


def owner_not_downloaded(lang):
    from .text import pick
    return pick(lang, *(x.format(secs=RESULT_SECS) for x in _OWNER_NOT_DOWNLOADED))


def human(lang, result, *, both=False):
    """A failure result → the same result with a plain-language `hint` (kept when one is already there)."""
    if result.get('result') != 'failure' or result.get('hint') or result.get('why') not in PAGE_FAILURES:
        return result
    zh, en = PAGE_FAILURES[result['why']]
    limit = result.get('max_bytes')
    size = f"{result['bytes'] / media.MIB:.1f} MiB" if isinstance(result.get('bytes'), int) else ''
    fill = {'limit': limit // media.MIB if isinstance(limit, int) else '', 'secs': RESULT_SECS,
            'size_zh': f'（{size}）' if size else '', 'size_en': f' ({size})' if size else ''}
    zh, en = zh.format(**fill), en.format(**fill)
    from .text import pick
    return {**result, 'hint': zh + ' ' + en if both else pick(lang, zh, en)}


def page_size(host, rec, ref, *, preflight=False):
    tid = getattr(host, 'cur_turn', None)
    ids = next((ids for ids in host.hist.parts.values() if tid in ids), [tid])
    existing = {x['mid']: x for i in ids for x in (host.hist.get(i) or {}).get('media', [])}
    used = sum(x['bytes'] for x in existing.values() if x.get('ref') != ref.text)
    if (used or not preflight) and used + rec['bytes'] > media.PAGE_BYTES:
        from .attachment_delivery import too_big
        return too_big(rec, media.PAGE_BYTES, used=used)


def page_preflight(host, req, root):
    """st_AJrC: after native admission and before a queued ticket, refuse what attach() would refuse anyway for the file's
    own content — over the phone's size cap, or an unsupported / mismatched type — so the Agent hears it from the command
    itself. Path, secret and session refusals keep the queued → final result path (`agentj file status`)."""
    try:
        ref, why = _request_ref(req, root)
        if why:
            return None
        rec, why = host.media.check(ref, owner=True, root=root, preflight=True)
    except Exception:  # noqa: BLE001 — never decide here what the full completion path can report
        return None
    if why == 'too_big' and rec:
        from .attachment_delivery import too_big
        return too_big(rec, rec['max_bytes'])
    if not why and rec:
        return page_size(host, rec, ref, preflight=True)
    if why == 'type':
        return human(host.lang, failure(why), both=True)
    return None


def source_refusal(host, req, source, send, binding):
    agent = getattr(host, 'agent', None)
    if (provenance.is_owner(source)
            or send is not None and send is getattr(agent, 'cur_send', None) and provenance.same_owner_turn(agent)):
        return None
    if provenance.owner_channel(source) != 'wechat':
        return 'owner_source_required'
    if req.get('delivery') != 'wechat':
        return 'wechat_page_forbidden'
    if (not binding or not binding.get('inbound') or getattr(send, 'wechat_file_binding', None) is not binding
            or provenance.owner_channel(send.source) != 'wechat'):
        return 'wechat_origin_invalid'
    from .wechat_forward import file_binding_live
    return None if file_binding_live(host, binding) else 'binding_changed'


def failure(why):
    return {'result': 'failure', 'why': why, 'client_downloaded': False}


def size_failure(max_bytes, *, scope='file'):
    limit = max_bytes // media.MIB
    if scope == 'page':
        hint = f'当前页文件合计上限为 {limit} MiB，文件未发送。 Page attachment total limit: {limit} MiB. The file was not sent.'
    else:
        hint = f'微信对此类文件的发送上限为 {limit} MiB，文件未发送。 WeChat limit for this file type: {limit} MiB. The file was not sent.'
    return {**failure('too_big'), 'max_bytes': max_bytes,
            'scope': scope, 'hint': hint}


def request_path(req):
    return os.path.abspath(os.path.join(req['cwd'], os.path.expanduser(req['path'])))


def _request_ref(req, root):
    path = req.get('path')
    label = req.get('label', '')
    if not isinstance(path, str) or not path or len(path) > media.REF_MAX or not isinstance(label, str) or len(label) > 128:
        return None, 'shape'
    raw = request_path(req)
    # The native call's configured project is the ceiling, not a caller-chosen root.
    if not media._inside(raw, os.path.realpath(root)) or os.path.realpath(raw) != raw:
        return None, 'outside'
    shown = privacy.owner_text(raw).replace('>', '%3E').replace('<', '%3C')
    return media.Ref('<' + shown + '>', raw, True), None


def send_preflight(host, req, root):
    """After native admission, reject local size/type/name before issuing a pending ticket."""
    from .wechat_protocol import Failure, MAX_MEDIA
    try:
        ref, why = _request_ref(req, root)
        if why:
            return None                              # other refusals retain the full completion path
        rec, why = host.media.check(ref, owner=True, root=root, preflight=True, max_bytes=MAX_MEDIA)
        if why == 'too_big':
            return size_failure(rec['max_bytes'])
        if why == 'type':
            return failure(why)
        if why or not rec:
            return None
        file_name(rec['name'])
    except Failure as exc:
        return failure(exc.code)
    except (OSError, ValueError):
        return None
    return None


def generated_image_hint(host, root, path):
    """Only the already checked owner turn gets a hint about its own generated images."""
    if media._inside(path, root):
        return None
    image_root = host.media.generated_root()
    if image_root and path != image_root and media._inside(path, image_root):
        from .text import pick
        return pick(host.lang, '图片在 Codex 的生成目录里。请先将图片复制到当前会话的工作目录，再对副本单独运行文件命令。',
                    'The image is in the Codex output folder. First copy it into this session’s working directory, then run the file command on the copy.')
    return None


async def attach(host, req, check, admitted_root=None, delivery_binding=None):
    if req.get('delivery') not in (None, 'wechat'):
        return failure('shape')
    send = getattr(host.agent, 'cur_send', None)
    tid = getattr(host, 'cur_turn', None)
    page = host.hist.get(tid)
    cfg = host.agent_cfg or {}
    root = admitted_root or cfg.get('dir')
    root = os.path.realpath(root) if root else None
    ids = next((ids for ids in host.hist.parts.values() if tid in ids), [tid])
    owner_page = ids[0]
    def refusal():
        if not check():
            return 'expired'
        if not owner_call.bound():
            return 'native_context_missing'
        if not root or os.path.realpath((host.agent_cfg or {}).get('dir') or '') != root:
            return 'project_changed'
        if send is None or host.agent.cur_send is not send:
            return 'no_owner_session'
        if why := source_refusal(host, req, send.source, send, delivery_binding):
            return why
        if (page is None or host.hist.get(tid) is not page or page.get('end') != 'open'
                or host.cur_turn != tid or send.turn not in ids):
            return 'owner_page_inactive'
        return None
    if why := refusal():
        return failure(why)
    label = req.get('label', '')
    ref, why = _request_ref(req, root)
    if why:
        return failure(why)
    to_wechat = req.get('delivery') == 'wechat'
    def prepare():
        from .wechat_protocol import MAX_MEDIA, Failure
        rec, why = host.media.check(ref, owner=True, root=root, mask=False, max_bytes=MAX_MEDIA if to_wechat else None)
        if why or not rec:
            return rec, why or 'gone'
        if to_wechat:
            try:
                file_name(rec['parts'][-1])
            except Failure as exc:
                return None, exc.code
        host.media._persist(rec)
        return rec, None
    try:
        rec, why = await asyncio.to_thread(prepare)
    except Exception:
        rec, why = None, 'failed'
    if why_now := refusal():
        if delivery_binding and delivery_binding.get('inbound'):
            why_now = source_refusal(host, req, send.source, send, delivery_binding) or 'native_admission_expired'
            return failure(why_now)
        return failure('expired')
    if why:
        if to_wechat and why == 'too_big':
            return size_failure(rec['max_bytes'])
        if why == 'too_big' and rec:
            from .attachment_delivery import too_big
            return too_big(rec, rec['max_bytes'])
        return failure(why)
    existing = {item['mid']: item for pid in ids for item in (host.hist.get(pid) or {}).get('media', [])}
    retained = [item for item in existing.values() if item.get('ref') != rec['ref']]
    if len(retained) >= media.MAX_ITEMS:
        return failure('too_many')
    if over := page_size(host, rec, ref):
        return size_failure(media.PAGE_BYTES, scope='page') if to_wechat else over
    with host.media.lock:
        old = next(((mid, r) for mid, r in host.media.table.items() if r.get('page') == owner_page
                    and r.get('ref') == rec['ref'] and r.get('sha256') == rec['sha256']), None)
    item = ({'mid': old[0], **{k: rec[k] for k in ('name', 'mime', 'kind', 'bytes', 'sha256', 'ref')}}
            if old else host.media.register(rec, owner_page))
    if to_wechat:
        from . import wechat_forward
        return await wechat_forward.send_file(host, item, delivery_binding, valid=lambda: refusal() is None)
    name = privacy.owner_text(label or rec['name'])[:128].replace('[', '').replace(']', '').replace('\n', ' ')
    link = f'[{name}]({ref.text})'
    room = history.PART_MAX - history._units(page['reply']['text'] + history.SEP)
    if room < history._units(link):
        link = '\n' * max(room, 0) + link
    changed = host.hist_update(tid, append=link,
                     media=([*(x for x in (page.get('media') or []) if x.get('ref') != item['ref']), item], page.get('media_skip') or []))
    if changed:
        tid = host.cur_turn = changed[-1]['id']

    return {'result': 'attached_to_page', 'page': tid, 'mid': item['mid'], 'mime': item['mime'],
            'bytes': item['bytes'], 'client_downloaded': False}
