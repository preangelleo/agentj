"""Exact native-call feedback transport. A CLI ticket is never sending authority."""
from __future__ import annotations
import argparse
import asyncio
import contextlib
import copy
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import time
import shlex
import shutil

TTL = 300
MAX_BODY = 65536

REFUSAL_TEXT = {
    'draft_invalid': 'the feedback draft is invalid',
    'admission_missing': 'the host could not confirm this native call',
    'admission_ambiguous': 'more than one current call matches the draft',
    'caller_unverified': 'the original native caller could not be verified',
    'already_pending': 'one matching submission is already pending',
    'approval_refused': 'feedback approval was refused or expired',
}


def not_sent(reason):
    return {'exit': 3, 'reason': reason, 'output': f'NOT SENT [{reason}] — {REFUSAL_TEXT[reason]}.\n'}


def command(tool, inp, cwd):
    """Separate from the secret/file parser: existing harness permission hooks keep their contract."""
    if tool != 'Bash' or not isinstance(inp, dict) or not isinstance(inp.get('command'), str):
        return None
    raw = inp['command']
    if any(c in raw for c in '$`<>\r\n'):
        return None
    from .static_shell import _statements
    statements = _statements(raw)
    if not statements or len(statements) != 1 or statements[0][1] or any(w[3] for w in statements[0][0]):
        return None
    try: words = shlex.split(raw)
    except ValueError: return None
    if len(words) < 3 or not (words[0] == 'agentj' or shutil.which('agentj') and os.path.realpath(words[0]) == os.path.realpath(shutil.which('agentj'))):
        return None
    return parse(words, cwd)


def codex_prehook(agent, event, tool, inp):
    """Snapshot process lineage before exec. The hook alone never admits a call."""
    if (tool != 'Bash' or not isinstance(inp, dict) or not isinstance(inp.get('command'), str)
            or 'support' not in inp['command'] or getattr(agent, 'research', False)
            or not event.get('_agentj_path_authenticated')):
        return
    call, cwd = event.get('tool_use_id'), event.get('cwd')
    native = (event.get('session_id'), event.get('turn_id'))
    peers = getattr(agent.host, 'peers', None)
    if (peers is None or not all(isinstance(v, str) and v for v in (call, cwd, *native))
            or native != (agent.tid, agent.turn_id) or not os.path.isabs(cwd)
            or command(tool, inp, cwd) is None):
        return
    broker = peers.xfer.broker
    if not broker.feedback_applicable():
        return
    row = broker.calls.get(call)
    if row is None:
        broker.register(call, tool, inp, cwd, native=native, prehook=True)
    elif row.get('awaiting_native'):
        # Competing pre-hooks cannot move the launch boundary earlier than the real call.
        row['feedback'].closed = True
        row['native_ready'].set()


def codex_started(agent, params, item):
    """Independently match Codex's actual root execution before the CLI may ask the Host."""
    from .agent_codex import unwrap_shell
    from .approval_jev import with_cwd
    call, raw, cwd = item.get('id'), item.get('command'), item.get('cwd')
    turn = params.get('turnId')
    if (not isinstance(call, str) or not isinstance(raw, str) or 'support' not in raw or not isinstance(cwd, str)
            or not os.path.isabs(cwd) or not isinstance(turn, str) or turn != agent.turn_id
            or getattr(agent, 'research', False) or item.get('status') != 'inProgress'):
        return
    broker = agent.host.peers.xfer.broker
    row = broker.calls.get(call)
    if not row or not row.get('awaiting_native'):
        return
    spec = command('Bash', {'command': unwrap_shell(raw)}, cwd)
    if spec != row['request'] or row['native'] != (agent.tid, turn) or not row['feedback'].live():
        row['feedback'].closed = True
        row['native_ready'].set()
        return
    row['input'] = {'command': with_cwd(unwrap_shell(raw), cwd, agent.cfg['dir'])}
    row.pop('awaiting_native')
    row['observed_start'] = True
    row['native_ready'].set()


async def receive(broker, req, peer):
    """The observed command receives the identical Host policy decision as requestApproval."""
    body = canonical(req)
    matches = []
    if body is not None:
        for cid, row in list(broker.calls.items()):
            bound = row.get('feedback')
            if not (row.get('observed_start') or row.get('awaiting_native')) or row.get('admitted') or not bound or not bound.peer(peer):
                continue
            try:
                expected = await asyncio.to_thread(payload, row['request'], bound.root)
            except (OSError, ValueError, UnicodeError):
                continue
            if expected == body:
                matches.append((cid, row))
    if len(matches) == 1:
        cid, row = matches[0]
        if row.get('awaiting_native'):
            # The local socket and the app-server stream are independent. A timeout grants nothing.
            try:
                await asyncio.wait_for(row['native_ready'].wait(), 2)
            except asyncio.TimeoutError:
                pass
        if broker.calls.get(cid) is row and row.get('observed_start') and not row.get('admitted'):
            result = await broker.execute('Bash', row['input'], cid)
            if not result or result.get('behavior') != 'allow':
                return not_sent('approval_refused')
    return broker.feedback_receipt(req, peer)


def parse(words, cwd):
    if words[1:2] != ['support'] or len(words) < 3 or words[2] not in ('ask', 'report', 'feedback'):
        return None
    p = argparse.ArgumentParser(add_help=False, exit_on_error=False)
    p.add_argument('text', nargs='*')
    p.add_argument('--kind', choices=('bug', 'report'), default='report' if words[2] == 'feedback' else 'bug')
    p.add_argument('--file')
    p.add_argument('--thread')
    from .support import default_wait
    p.add_argument('--wait', type=int, default=default_wait(words[2]))
    p.add_argument('--lang', choices=('zh', 'en'))
    p.add_argument('--attach-doctor', action='store_true')
    p.add_argument('--owner-confirmed', action='store_true')
    flags = [w.split('=', 1)[0] for w in words[3:] if w.startswith('--')]
    if len(flags) != len(set(flags)) or words[2] == 'ask' and '--kind' in flags:
        return None
    try:
        a, extra = p.parse_known_args(words[3:])
    except (argparse.ArgumentError, SystemExit):
        return None
    if extra or a.file and a.text or a.wait != 0:
        return None
    return {'t': 'support_native', 'cwd': os.path.abspath(cwd), 'file': a.file,
            'fields': {'kind': 'question' if words[2] == 'ask' else a.kind,
                       'text': ' '.join(a.text), 'thread': a.thread, 'wait': a.wait,
                       'lang': a.lang, 'attach_doctor': a.attach_doctor, 'owner_confirmed': a.owner_confirmed}}


def canonical(req):
    allowed = {'t', 'op', 'kind', 'text', 'thread', 'wait', 'lang', 'attach_doctor', 'owner_confirmed'}
    if not isinstance(req, dict) or set(req) - allowed or req.get('t') != 'host_diagnostics' or req.get('op') != 'support':
        return None
    fields = {k: req.get(k, default) for k, default in (
        ('kind', None), ('text', None), ('thread', None), ('wait', 180), ('lang', None),
        ('attach_doctor', False), ('owner_confirmed', False))}
    if fields['kind'] not in ('question', 'bug', 'report') or not isinstance(fields['text'], str) or not fields['text'].strip() or len(fields['text'].encode()) > MAX_BODY:
        return None
    if type(fields['wait']) is not int or fields['wait'] != 0 or fields['lang'] not in (None, 'zh', 'en'):
        return None
    if any(type(fields[k]) is not bool for k in ('attach_doctor', 'owner_confirmed')):
        return None
    from .support import _THREAD
    if fields['thread'] is not None and (not isinstance(fields['thread'], str) or not _THREAD.fullmatch(fields['thread'])):
        return None
    return json.dumps(fields, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()


def payload(spec, root):
    """Only a regular, single-link UTF-8 draft below the served project; never follow links."""
    fields = dict(spec['fields'])
    if spec['file']:
        path = Path(spec['file']).expanduser()
        path = path if path.is_absolute() else Path(spec['cwd']) / path
        parts = path.absolute().relative_to(root).parts
        if not parts or any(x in ('.', '..') for x in parts):
            raise ValueError('draft path')
        fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            for part in parts[:-1]:
                nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                os.close(fd); fd = nxt
            filefd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
            with os.fdopen(filefd, 'rb') as stream:
                before = os.fstat(stream.fileno())
                if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_size > MAX_BODY:
                    raise ValueError('draft shape')
                raw = stream.read(MAX_BODY + 1)
                after = os.fstat(stream.fileno())
            identity = lambda s: (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)
            if len(raw) > MAX_BODY or identity(before) != identity(after):
                raise ValueError('draft changed')
            fields['text'] = raw.decode('utf-8')
        finally:
            os.close(fd)
    value = canonical({'t': 'host_diagnostics', 'op': 'support', **fields})
    if value is None:
        raise ValueError('support shape')
    return value


class Binding:
    """Constructed from Host-observed native call + exact execution Send, never CLI fields."""
    def __init__(self, broker, row):
        from . import approval_review, provenance
        h = broker.xfer.svc.host
        self.broker, self.row, self.host, self.agent = broker, row, h, h.agent
        self.send = row['execution'].send
        self.origin = copy.deepcopy(approval_review.snapshot(h))
        self.source = copy.deepcopy(provenance.turn_source(self.agent))
        if not provenance.is_owner(self.source) or provenance.untrusted_turn(self.agent) or provenance.owner_grant_required(self.agent) or not self.origin or not self.origin.get('verified') or self.origin.get('suspicious') or self.origin.get('material_unknown') or self.origin != getattr(self.send, 'approval_origin', None):
            raise ValueError('native source')
        task = getattr(h, '_task_id', None)
        if callable(task): task()
        self.state, self.epoch, self.task_epoch = h.st, str(h.hist.epoch), getattr(h, 'task_epoch', None)
        self.estop = h.estop
        self.proc = getattr(self.agent, 'proc', None) or getattr(self.agent, 'native', None)
        self.device = getattr(self.send, 'device', None)
        self.key = h.st.sign_key(self.device) if self.device else None
        self.root = os.path.realpath((h.agent_cfg or {}).get('dir') or '')
        self.expires, self.closed, self.body = time.monotonic() + TTL, False, None
        self.body_sha256 = None
        self.stored_thread = h.st.agent_session(self.agent.kind)
        self.ticket = None
        self.attempted = False
        if self.proc is None or not self.key:
            raise ValueError('native identity')
        from .peer_origin import _stat
        process = _stat(Path('/proc'), self.proc.pid) if sys.platform == 'linux' else None
        self.process_identity = process[1:] if process else None
        self.native_identity = self.kernel_root() if sys.platform == 'linux' else None
        self.existing_descendants = set()
        self.registered_tick = None
        if sys.platform == 'linux':
            from . import busy_launch
            if self.native_identity is None:
                raise ValueError('native kernel root')
            table = busy_launch.procs()
            anchor = self.native_identity[0]
            if anchor not in table:
                raise ValueError('native process snapshot')
            self.registered_tick = int(time.clock_gettime(time.CLOCK_BOOTTIME) * busy_launch.HZ)
            children = {}
            for pid, item in table.items():
                children.setdefault(item[0], []).append(pid)
            pending = list(children.get(anchor, ()))
            while pending:
                pid = pending.pop()
                identity = (pid, str(table[pid][2]))
                if identity in self.existing_descendants:
                    raise ValueError('native process cycle')
                self.existing_descendants.add(identity)
                if len(self.existing_descendants) > 4096:
                    raise ValueError('native process snapshot limit')
                pending.extend(children.get(pid, ()))

    def bind_body(self, body):
        if self.body is not None and self.body != body:
            raise ValueError('native feedback payload changed')
        self.body = bytes(body)
        self.body_sha256 = hashlib.sha256(self.body).hexdigest()

    def kernel_root(self):
        from . import peer_origin
        proc = Path('/proc'); anchor = self.proc.pid
        try:
            row = peer_origin._stat(proc, anchor)
            # _stat rejects dead processes. Its scheduler state can change between reads.
            if not row or row[1:] != self.process_identity:
                return None
            wrapped = Path(os.readlink(proc / str(anchor) / 'exe')).name == 'bwrap'
            if getattr(self.agent, 'cfg', {}).get('fence') and not wrapped:
                return None
            from .approval_material import _ro_child
            light = wrapped and not getattr(self.agent, 'cfg', {}).get('fence') and _ro_child(anchor)
            if light:                   # 0319 S1: the light fence's one harness, as if unfenced
                child = peer_origin._stat(proc, light)
                if not child or child[1] != anchor:
                    return None
                anchor, row = light, child
            elif wrapped:
                children = (proc / str(anchor) / 'task' / str(anchor) / 'children').read_text().split()
                if len(children) != 1:
                    return None
                native = int(children[0]); path = proc / str(native)
                nspid = next(x.split()[1:] for x in (path/'status').read_text().splitlines() if x.startswith('NSpid:'))
                child = peer_origin._stat(proc, native)
                if not child or child[1] != anchor or nspid[-1] != '1' or peer_origin._uid(proc, native) != os.getuid() or os.readlink(path/'ns/pid') == os.readlink(proc/str(anchor)/'ns/pid'):
                    return None
                anchor, row = native, child
            return (anchor, row[1:], os.readlink(proc/str(anchor)/'ns/pid'))
        except (OSError, ValueError, StopIteration, IndexError):
            return None

    def live(self):
        from . import approval_material, provenance
        h = self.host
        return (not self.closed and time.monotonic() < self.expires and h.st is self.state and h.agent is self.agent
            and self.broker.xfer.execution is self.row['execution'] and self.row['execution'].live
            and self.agent.cur_send is self.send and getattr(self.agent, 'proc', None) is self.proc
            and (self.row['native'] is None or self.row['native'] == (getattr(self.agent,'tid',None),getattr(self.agent,'turn_id',None)))
            and self.proc.returncode is None and str(h.hist.epoch) == self.epoch and not h.stopped()
            and h.estop is self.estop and not provenance.untrusted_turn(self.agent) and not provenance.owner_grant_required(self.agent)
            and not h.stopping.is_set() and getattr(h, 'task_epoch', None) == self.task_epoch
            and self.send.state not in ('cancelled', 'failed') and self.send.approval_origin == self.origin
            and (self.body is None or isinstance(self.body, bytes) and hashlib.sha256(self.body).hexdigest() == self.body_sha256)
            and provenance.normalize(self.send.source) == self.source and h.st.sign_key(self.device) == self.key
            and approval_material.feedback_pairing_live(h, self.send)
            and os.path.realpath((h.agent_cfg or {}).get('dir') or '') == self.root
            and (sys.platform != 'linux' or self.native_identity is not None and self.kernel_root() == self.native_identity))

    def peer(self, pid):
        """Kernel pedigree is only ticket delivery; native call completion still owns sending."""
        from . import approval_material, busy_launch, peer_origin
        if not self.live() or type(pid) is not int:
            return False
        if sys.platform != 'linux':
            return approval_material.verified_caller_origin(self.host, pid) == self.origin
        proc = Path('/proc'); anchor = self.native_identity[0]
        if peer_origin._uid(proc, pid) != os.getuid():
            return False
        try:
            table = busy_launch.procs()
            current, seen = pid, set()
            while current != anchor and current > 1 and current not in seen and len(seen) < 64:
                seen.add(current); item = table.get(current)
                if not item or (current, str(item[2])) in self.existing_descendants or int(item[2]) < self.registered_tick:
                    return False
                current = item[0]
            return bool(seen) and current == anchor and self.live()
        except (OSError, ValueError, StopIteration, IndexError):
            return False

    @contextlib.contextmanager
    def review_scope(self):
        """Private Host callback after exact native result; public privacy_check is unchanged."""
        from . import privacy_host, privacy
        from dataclasses import asdict
        loop = asyncio.get_running_loop()
        async def review(draft, gate):
            if gate != 'feedback' or not self.live():
                result = privacy_host.failure('source_denied')
            elif len(json.dumps(draft, ensure_ascii=False).encode()) > privacy_host.MAX_DRAFT:
                result = privacy_host.failure('draft_limit')
            else:
                try:
                    result = await asyncio.to_thread(privacy_host.review_draft, draft, 'feedback')
                except Exception:
                    result = privacy.Verdict('unavailable', reason='privacy-check/backend_unavailable')
                if not self.live():
                    result = privacy_host.failure('session_changed')
                elif not isinstance(result, privacy.Verdict) or result.status not in ('ok', 'blocked', 'unavailable'):
                    result = privacy_host.failure('backend_unavailable')
                else:
                    result = asdict(result)
            if isinstance(result, dict) and result.get('status') != 'ok':
                reason = str(result.get('reason') or 'privacy-check/host_unavailable').replace('privacy-check/', '')
                if result.get('status') != 'blocked':
                    privacy_host.notify_failure(self.host, 'feedback', reason)
            return result
        def failed(why):
            result = privacy_host.failure(why)
            privacy_host.notify_failure(self.host, 'feedback', why)
            return result
        def request(draft, gate):
            if gate != 'feedback' or not self.live():
                return failed('source_denied')
            if loop.is_closed():
                return failed('host_unavailable')
            try:
                if asyncio.get_running_loop() is loop:
                    return failed('broker_thread_required')
            except RuntimeError:
                pass
            job = asyncio.run_coroutine_threadsafe(review(draft, gate), loop)
            try: return job.result(timeout=30)
            except Exception:
                job.cancel(); return failed('host_unavailable')
        token = privacy_host._BROKER_REVIEW.set(request)
        try: yield
        finally: privacy_host._BROKER_REVIEW.reset(token)

    def report(self):
        """Project a fixed result onto the original owner's main history after the HTTP attempt."""
        h = self.host
        message = self.origin['message_id']
        refs = h.__dict__.get('_approval_origins', {})
        page = h.hist.get(message) or {}
        src = page.get('src') or {}
        native_thread = (self.row.get('native') or (None,))[0]
        current_thread = getattr(self.agent, 'tid', None) or self.stored_thread
        if (self.closed or h.st is not self.state or h.agent is not self.agent
                or str(h.hist.epoch) != self.epoch or h.estop is not self.estop
                or h.stopped() or h.stopping.is_set() or h.task_epoch != self.task_epoch
                or os.path.realpath((h.agent_cfg or {}).get('dir') or '') != self.root
                or h.st.agent_session(self.agent.kind) != self.stored_thread
                or native_thread and current_thread != native_thread
                or self.origin.get('channel') != 'phone' or self.send.turn != message
                or src.get('k') != 'phone' or src.get('dev') != self.device
                or h.st.sign_key(self.device) != self.key
                or max(refs, default=None) != message or refs.get(message) != self.origin):
            return
        if self.ticket:
            text = (f'反馈已提交给客服，工单号 {self.ticket}。',
                    f'Your feedback was submitted to support. Ticket {self.ticket}.')
        elif self.attempted:
            text = ('暂未收到客服工单号，无法确认这次反馈是否提交成功。',
                    'Support has not confirmed this feedback with a ticket number.')
        else:
            text = ('这次反馈未能发给客服。', 'Your feedback could not be sent to support.')
        h.hist_add({'k':'agent', 'text':'', 'quote':{'id':message}}, text[h.lang == 'en'], 'done')

    def channel(self, original):
        binding = self
        class Guarded:
            signed, st = original.signed, original.st

            def existing_incident(self, ticket):
                from .support import SupportError, _THREAD
                if not binding.live() or not _THREAD.fullmatch(ticket):
                    raise SupportError('Original native feedback task expired.')
                binding.ticket = ticket

            def send(self, fields):
                from .support import SupportError, _THREAD
                if not binding.live():
                    raise SupportError('NOT SENT — original native feedback task expired.')
                binding.attempted = True
                status, response = original.send(fields)
                ticket = response.get('thread') if isinstance(response, dict) else None
                if 200 <= status < 300 and isinstance(ticket, str) and _THREAD.fullmatch(ticket):
                    binding.ticket = ticket
                return status, response
        return Guarded()
