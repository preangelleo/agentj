"""#541 host-owned exact plan adapters. Metadata seals never grant authority by themselves."""
from __future__ import annotations

import hashlib
import hmac
import os
import sqlite3
from pathlib import Path
import shlex
import stat
import sys

MAX_FILES = 1024
MAX_BYTES = 64 * 1024 * 1024


class PlanError(ValueError):
    pass


def _stat(s):
    return [str(s.st_dev), str(s.st_ino), stat.S_IMODE(s.st_mode), stat.S_IFMT(s.st_mode), s.st_uid, s.st_gid,
            s.st_size if stat.S_ISREG(s.st_mode) else None, str(s.st_mtime_ns) if stat.S_ISREG(s.st_mode) else None,
            str(s.st_ctime_ns) if stat.S_ISREG(s.st_mode) else None]


def path_seal(raw, cwd=None, *, content=True, key=None):
    """Capture every existing ancestor and exact target without following a symlink.

    Directory timestamps are not identity: sibling activity cannot change an approved target.
    Regular file data is hashed through its no-follow descriptor; links and special files are refused.
    """
    if not isinstance(raw, str) or not raw or '\x00' in raw:
        raise PlanError('invalid_path')
    path = os.path.abspath(os.path.join(cwd or os.getcwd(), os.path.expanduser(raw)))
    if path.startswith(('/proc/', '/sys/', '/dev/')) or path in ('/', '/proc', '/sys', '/dev'):
        raise PlanError('protected_path')
    pieces = Path(path).parts
    chain, missing = [], False
    current = '/'
    for i, piece in enumerate(pieces):
        if i:
            current = os.path.join(current, piece)
        try:
            s = os.lstat(current)
        except FileNotFoundError:
            missing = True
            chain.append({'path': current, 'exists': False})
            break
        if stat.S_ISLNK(s.st_mode):
            raise PlanError('symlink')
        if not stat.S_ISREG(s.st_mode) and not stat.S_ISDIR(s.st_mode):
            raise PlanError('special_file')
        chain.append({'path': current, 'exists': True, 'stat': _stat(s)})
    result = {'path': path, 'chain': chain, 'exists': not missing}
    if not missing and stat.S_ISREG(s.st_mode) and content:
        if s.st_size > MAX_BYTES:
            raise PlanError('file_too_large')
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            before = os.fstat(fd)
            if _stat(before) != _stat(s):
                raise PlanError('object_changed')
            h = hmac.new(key, digestmod=hashlib.sha256) if key else hashlib.sha256()
            size = 0
            while True:
                chunk = os.read(fd, 65536)
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_BYTES:
                    raise PlanError('file_too_large')
                h.update(chunk)
            if _stat(os.fstat(fd)) != _stat(before):
                raise PlanError('object_changed')
            result['content_digest'] = h.hexdigest()
        finally:
            os.close(fd)
    if not missing and stat.S_ISDIR(s.st_mode) and content:
        result['tree'] = tree_seal(path, _stat(s), key)
    return result


def tree_seal(path, expected, key=None):
    entries, total = [], [0]
    root = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        if _stat(os.fstat(root)) != expected:
            raise PlanError('object_changed')
        def walk(fd, prefix=''):
            names = sorted(os.listdir(fd))
            for name in names:
                rel = prefix + name
                info = os.stat(name, dir_fd=fd, follow_symlinks=False)
                if stat.S_ISLNK(info.st_mode) or not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)):
                    raise PlanError('symlink_or_special')
                if len(entries) >= MAX_FILES:
                    raise PlanError('too_many_objects')
                item = {'name': rel, 'stat': _stat(info)}
                entries.append(item)
                flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
                if stat.S_ISDIR(info.st_mode):
                    flags |= os.O_DIRECTORY
                child = os.open(name, flags, dir_fd=fd)
                try:
                    if _stat(os.fstat(child)) != _stat(info):
                        raise PlanError('object_changed')
                    if stat.S_ISDIR(info.st_mode):
                        walk(child, rel + '/')
                    else:
                        h = hmac.new(key, digestmod=hashlib.sha256) if key else hashlib.sha256()
                        while True:
                            data = os.read(child, 65536)
                            if not data:
                                break
                            total[0] += len(data)
                            if total[0] > MAX_BYTES:
                                raise PlanError('tree_too_large')
                            h.update(data)
                        item['content_digest'] = h.hexdigest()
                    if _stat(os.fstat(child)) != _stat(info):
                        raise PlanError('object_changed')
                finally:
                    os.close(child)
            if sorted(os.listdir(fd)) != names:
                raise PlanError('object_changed')
        walk(root)
    finally:
        os.close(root)
    return entries


def shell_seal(tool, inp, cwd=None, key=None):
    """Existing exact shell plans cover only static local object actions; remote/API use structured adapters."""
    from . import danger
    if tool != 'Bash':
        paths = [inp[k] for k in ('file_path','path','source','destination') if isinstance(inp.get(k), str)]
        return {'cwd': os.path.abspath(cwd or os.getcwd()), 'paths': [path_seal(p, cwd, key=key) for p in paths]}
    text = inp.get('command')
    if not isinstance(text, str) or any(x in text for x in ('$','`','*','?','[','{','\n')):
        raise PlanError('dynamic_operand')
    commands = danger.lex(text)
    if len(commands) != 1 or commands[0].outs or commands[0].subst or commands[0].piped:
        raise PlanError('compound_program')
    words = shlex.split(text)
    if not words or os.path.basename(words[0]) not in ('rm','rmdir','cp','mv','mkdir','rsync'):
        raise PlanError('structured_adapter_required')
    paths = []
    for word in words[1:]:
        if word.startswith('-'):
            if '=' in word or word in ('-t','--target-directory','--backup-dir','--files-from','--rsync-path'):
                raise PlanError('dynamic_path_option')
            continue
        if ':' in word:
            raise PlanError('remote_target_requires_individual_uv')
        paths.append(path_seal(word, cwd, key=key))
    if not paths:
        raise PlanError('object_missing')
    return {'cwd': os.path.abspath(cwd or os.getcwd()), 'paths': paths}

# New descriptors are interpreted here by a fixed host executor. They are never translated to shell source.
import asyncio
import contextlib
import copy
import http.client
import ipaddress
import json
import re
import secrets
import socket
import ssl
import threading
import time
import urllib.parse
from dataclasses import dataclass, field

_EXECUTOR = object()


@dataclass
class SealedPlan:
    owner: object
    steps: list
    task: str
    session: str
    host_id: str
    expires: float
    states: list = field(default_factory=list)
    rid: str = ''
    token_values: dict = field(default_factory=dict)


class _PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self, hostname, ip):
        super().__init__(hostname, timeout=20, context=ssl.create_default_context())
        self.pinned_ip = ip

    def connect(self):
        sock = socket.create_connection((self.pinned_ip, self.port), self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


def resolve_public(hostname):
    ips = sorted({row[4][0] for row in socket.getaddrinfo(hostname, 443, type=socket.SOCK_STREAM)})
    if not ips or any(not ipaddress.ip_address(ip).is_global for ip in ips):
        raise PlanError('non_public_endpoint')
    return ips


def transport_https(step, auth, body):
    parsed = urllib.parse.urlsplit(step['url'])
    conn = _PinnedHTTPS(parsed.hostname, step['resolved_ips'][0])
    try:
        headers = {'Authorization': 'Bearer ' + auth.decode('utf-8'), 'Content-Type': step['content_type'],
                   'User-Agent': 'agentj-bounded-plan'}
        conn.request(step['method'], parsed.path + ('?' + parsed.query if parsed.query else ''), body=body, headers=headers)
        res = conn.getresponse()
        data = res.read(65537)
        if len(data) > 65536:
            raise PlanError('response_too_large')
        if 300 <= res.status < 400:
            raise PlanError('redirect_refused')
        return res.status, data
    finally:
        conn.close()


def _url(value):
    from .approval_review import safe_text
    if isinstance(value, str) and safe_text(value, 24000) != value:
        raise PlanError('credential_in_url')
    p = urllib.parse.urlsplit(value) if isinstance(value, str) else None
    if (p is None or p.scheme != 'https' or not p.hostname or p.username or p.password
            or p.fragment or p.port not in (None, 443) or '\\' in value or any(ord(x) < 32 for x in value)):
        raise PlanError('https_endpoint_required')
    if p.path.startswith(('/admin', '/internal')):
        raise PlanError('unknown_api')
    return p


def _credential(st, ref):
    from . import secret_xfer, owner_grant
    if not isinstance(ref, str) or not ref.startswith('secret:') or not owner_grant.NAME_RE.fullmatch(ref[7:]):
        raise PlanError('managed_credential_reference_required')
    spec = secret_xfer.registry_dest(st, ref[7:])
    if spec is None:
        raise PlanError('credential_not_registered')
    value = secret_xfer.read_value(spec)
    if not value:
        raise PlanError('credential_unavailable')
    return spec, value


def _body(raw, content_type):
    from .approval_review import canonical, safe_text
    if raw is None:
        raw = {}
    if not isinstance(raw, dict) or len(canonical(raw).encode()) > 8192:
        raise PlanError('bounded_body_required')
    def numbers(value):
        if isinstance(value,float) or type(value) is int and abs(value)>9007199254740991:
            raise PlanError('non_canonical_body_number')
        if isinstance(value,dict):
            for child in value.values():numbers(child)
        elif isinstance(value,list):
            for child in value:numbers(child)
    numbers(raw)
    text = canonical(raw)
    if safe_text(text, 24000) != text:
        raise PlanError('inline_secret_refused')
    if content_type == 'application/json':
        return text.encode()
    if content_type == 'multipart/form-data' and all(isinstance(v,(str,int,bool)) for v in raw.values()):
        return text.encode()
    if content_type == 'application/x-www-form-urlencoded' and all(isinstance(v, (str, int, bool)) for v in raw.values()):
        return urllib.parse.urlencode({k:('true' if v else 'false') if type(v) is bool else v for k,v in raw.items()}).encode()
    raise PlanError('unsupported_body_type')


def _http_effects(kind, parsed, method, body):
    # Explicit service adapters, not a model's declared effect. Unknown mutations remain individual UV.
    if kind in ('token_create', 'token_revoke'):
        return ('sensitive_storage', 'approval_root'), True
    if parsed.hostname == 'api.stripe.com':
        match = re.fullmatch(r'/v1/(customers|subscriptions|promotion_codes|coupons)(?:/([A-Za-z0-9_]+))?', parsed.path)
        if not match or method not in ('GET', 'POST'):
            raise PlanError('unsupported_stripe_operation')
        if method == 'POST':
            allowed = {'promotion_codes': {'coupon','code','active','max_redemptions','expires_at','customer','promotion'},
                       'coupons': {'duration','percent_off','amount_off','currency','name','max_redemptions','redeem_by'},
                       'subscriptions': {'cancel_at_period_end'}}.get(match[1], set())
            if not body or set(body) - allowed:
                raise PlanError('unsupported_stripe_mutation')
        return ('sensitive_storage',), False
    if kind=='token_use' and parsed.hostname=='api.cloudflare.com' and parsed.path=='/client/v4/user/tokens/verify' and method=='GET' and not body:
        return ('sensitive_storage',), False
    if method in ('GET', 'HEAD') and not body:
        return ('sensitive_storage','sensitive_delivery'), True
    # Paid model/transcription or an unknown mutation never inherits one task signature.
    return ('sensitive_storage', 'sensitive_delivery', 'money'), True


class LedgerBusy(PlanError):
    """The lock is held elsewhere: nothing was decided, try again."""


BUSY = {'ok': False, 'why': 'operation_ledger_busy',
        'message': '账本忙，没有执行，请再试 / busy, nothing ran, try again'}


class OperationOnce:
    """Private durable reservations. SQL runs in callers' worker threads, never a phone callback.

    A held lock, a full disk or no free handle fails one call; a broken file refuses everything until a restart."""
    # One per process: closing any descriptor of a file drops all POSIX locks on it.
    _lock = threading.Lock()

    def __init__(self, path):
        self.path = Path(path)
        self._terminal = set()
        self._owed = {}         # unwritten: operation → (rid, end state | None = release)
        self._timer = None
        self._pending = set()
        self._failed = False

    @staticmethod
    def _valid(info):
        return (stat.S_ISREG(info.st_mode) and info.st_nlink == 1
                and (os.name != 'posix' or (info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o600)))

    def _connect(self):
        flags = os.O_RDWR | os.O_CREAT | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_CLOEXEC', 0)
        fd = os.open(self.path, flags, 0o600)
        try:
            info = os.fstat(fd)
            def same():
                now = self.path.lstat()
                return self._valid(now) and (now.st_dev, now.st_ino) == (info.st_dev, info.st_ino)
            if not self._valid(info) or not same():
                raise PlanError('operation_ledger_file_boundary')
            db = sqlite3.connect(str(self.path), isolation_level=None)
            try:
                if not same():
                    raise PlanError('operation_ledger_file_changed')
                return db
            except BaseException:
                db.close()
                raise
        finally:
            os.close(fd)

    def _run(self, work=None, wait=3):
        """One transaction, all or nothing: the states still owed, then `work`."""
        end, taken, db = time.monotonic() + wait, [], None
        if not self._lock.acquire(timeout=wait):
            raise LedgerBusy(BUSY['why'])
        try:
            if not work and not self._owed:     # another thread wrote it
                return
            db = self._connect()
            db.execute('PRAGMA busy_timeout=%d' % max(0, (end - time.monotonic()) * 1000))
            db.execute('BEGIN IMMEDIATE')
            db.execute('CREATE TABLE IF NOT EXISTS operation_once (operation TEXT PRIMARY KEY, rid TEXT NOT NULL, state TEXT NOT NULL)')
            while self._owed:
                taken.append(self._owed.popitem())
                operation, (rid, state) = taken[-1]
                if state is None:
                    db.execute("DELETE FROM operation_once WHERE operation=? AND rid=? AND state='executing'", (operation, rid))
                    continue
                db.execute('INSERT OR IGNORE INTO operation_once VALUES (?, ?, ?)', (operation, rid, state))
                db.execute('UPDATE operation_once SET state=? WHERE operation=? AND rid=?', (state, operation, rid))
            result = work and work(db)
            db.execute('COMMIT')
            taken.clear()
            return result
        except sqlite3.Error as e:
            if getattr(e, 'sqlite_errorcode', 0) & 255 in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                raise LedgerBusy(BUSY['why']) from None
            # no handle left, a full disk, a failed read: nothing was written and the file is as good as before
            self._failed = self._failed or getattr(e, 'sqlite_errorcode', 0) & 255 not in (sqlite3.SQLITE_CANTOPEN, sqlite3.SQLITE_FULL, sqlite3.SQLITE_IOERR)
            raise PlanError('operation_ledger_unavailable') from None
        finally:
            for operation, owed in taken:
                self._owed.setdefault(operation, owed)
            if db is not None:
                db.close()
            self._lock.release()

    def _settle(self):
        """Write what is owed, under a held lock again shortly."""
        try:
            self._run(wait=.3)
        except LedgerBusy:
            if not self._timer:
                self._timer = threading.Timer(2, self._retry)
                self._timer.daemon = True
                self._timer.start()

    def _retry(self):
        self._timer = None
        with contextlib.suppress(ValueError, OSError):      # still owed: the next use writes it
            self._settle()

    def reserve(self, operation, rid):
        if self._failed or operation in self._terminal:
            return False
        return self._run(lambda db: operation not in self._terminal and db.execute(     # ended while this waited
            "INSERT OR IGNORE INTO operation_once VALUES (?, ?, 'executing')", (operation, rid)).rowcount == 1)

    def _end(self, operation, rid, state):
        if state not in ('executing', 'completed', 'unknown', 'denied', 'revoked'):
            raise ValueError('invalid operation terminal state')
        self._terminal.add(operation)
        self._owed[operation] = rid, state

    def finish(self, operation, rid, state):
        self._end(operation, rid, state)
        self._settle()

    def release(self, operation, rid):
        """P0: undo this rid's own still-executing reservation when its answer was refused before it resolved."""
        if operation not in self._terminal:
            self._owed.setdefault(operation, (rid, None))
            self._settle()

    def consumed(self, operation):
        if self._failed or operation in self._terminal:
            return True
        return self._run(lambda db: db.execute('SELECT 1 FROM operation_once WHERE operation=?', (operation,)).fetchone() is not None)

    def defer_finish(self, operation, rid, state):
        # Revocation is immediate in memory; it can never authorize execution while metadata flushes.
        self._end(operation, rid, state)
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return self._settle()
        task = loop.create_task(asyncio.to_thread(self._retry))
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)


class Plans:
    def __init__(self, host, *, resolver=None, transport=None):
        self.host = host
        self.key = secrets.token_bytes(32)
        self.resolver = resolver or resolve_public
        self.transport = transport or transport_https
        self.plans = {}
        self.requests = {}
        self.operation_once = OperationOnce(host.st.root / "approval-operation-once.sqlite3")
        from .token_recovery import Ledger
        self.recovery = Ledger(host)

    def _authority(self, plan):
        h = self.host
        return (not h.stopped() and h.channel == plan.host_id and str(h.hist.epoch) == plan.session
                and time.time() < plan.expires and h._task_id() == plan.task
                and h.cur_turn is not None and (not plan.rid or self.plans.get(plan.rid) is plan))

    def seal(self, descriptors):
        from .approval_review import canonical
        from . import elevate
        if not isinstance(descriptors, list) or not 1 <= len(descriptors) <= 12:
            raise PlanError('1_to_12_steps_required')
        steps, aliases = [], set()
        for raw in descriptors:
            if not isinstance(raw, dict) or raw.get('kind') not in ('https_auth','backup','clean','migrate','token_create','token_use','token_revoke','token_destroy','inspect','token_recovery'):
                raise PlanError('unsupported_descriptor')
            step = copy.deepcopy(raw)
            kind = step['kind']
            if any(key in step for key in ('command','cmd','tool','tool_input')):
                raise PlanError('executable_descriptor_not_supported')
            credential_index=None
            if kind=='token_recovery':
                step=self.recovery.prepare(step)
                spec,value=_credential(self.host.st,step['credential'])
                try:
                    if self.recovery.identity(step['credential'],spec,value)!=step['recovery_identity']:
                        raise PlanError('recovery_credential_identity_changed')
                    step['credential_epoch']=hmac.new(self.key,bytes(value),hashlib.sha256).hexdigest()
                    step['credential_object']=path_seal(spec['path'],key=self.key)
                finally:elevate.wipe(value)
                step['resolved_ips']=self.resolver('api.cloudflare.com')
            elif kind in ('https_auth', 'token_create', 'token_use', 'token_revoke'):
                allowed = {'kind','credential','url','method','body','content_type','alias','token_field','id_field','token_id','file'}
                if set(step) - allowed:
                    raise PlanError('unsupported_http_field')
                parsed = _url(step.get('url'))
                step['method'] = step.get('method','GET').upper()
                if step['method'] not in ('GET','HEAD','POST','DELETE'):
                    raise PlanError('unsupported_method')
                step['content_type'] = step.get('content_type','application/x-www-form-urlencoded' if parsed.hostname=='api.stripe.com' else 'multipart/form-data' if step.get('file') else 'application/json')
                step['body'] = step.get('body',{})
                if kind == 'token_create':
                    import datetime
                    if parsed.hostname != 'api.cloudflare.com' or parsed.path != '/client/v4/user/tokens' or step['method'] != 'POST':
                        raise PlanError('bounded_temporary_token_adapter_required')
                    step['body']['expires_on'] = datetime.datetime.fromtimestamp(time.time()+590, datetime.timezone.utc).isoformat().replace('+00:00','Z')
                if kind == 'token_revoke':
                    if step.get('token_id') not in aliases or parsed.hostname != 'api.cloudflare.com' or parsed.path != '/client/v4/user/tokens/' or step['method'] != 'DELETE':
                        raise PlanError('exact_created_token_revoke_required')
                _body(step['body'],step['content_type'])
                ref = step.get('credential')
                if isinstance(ref,str) and ref.startswith('plan:'):
                    if ref[5:] not in aliases:
                        raise PlanError('uncreated_token_reference')
                    step['credential_epoch'] = 'created-by-plan:' + ref[5:]
                else:
                    spec,value=_credential(self.host.st,ref)
                    try:
                        from .peer_guard import SecretIndex
                        import base64
                        literal=bytes(value).decode('utf-8')
                        variants={literal,base64.b64encode(value).decode(),base64.urlsafe_b64encode(value).decode(),bytes(value).hex(),urllib.parse.quote(literal,safe=''),urllib.parse.quote_plus(literal)}
                        public=canonical(descriptors)
                        credential_index=SecretIndex(variants,fragment_size=8)
                        if any(variant and variant in public for variant in variants) or credential_index.hits(public):
                            raise PlanError('managed_credential_in_public_scope')
                        if b'\r' in value or b'\n' in value:
                            raise PlanError('invalid_authentication_value')
                        step['credential_epoch']=hmac.new(self.key,bytes(value),hashlib.sha256).hexdigest()
                        step['credential_object']=path_seal(spec['path'],key=self.key)
                    finally:
                        elevate.wipe(value)
                step['resolved_ips'] = self.resolver(parsed.hostname)
                if step.get('file'):
                    from . import danger
                    upload=step['file']
                    if (not isinstance(upload,dict) or set(upload)!={'path','field'}
                            or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,31}',upload['field'])
                            or step['method']!='POST' or step['content_type']!='multipart/form-data'):
                        raise PlanError('fixed_upload_required')
                    file_seal=path_seal(upload['path'],key=self.key)
                    if not file_seal['exists'] or file_seal.get('content_digest') is None or _beyond_fence(self.host, file_seal):
                        raise PlanError('ordinary_upload_file_required')
                    from . import media
                    fd=os.open(file_seal['path'],os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
                    try:
                        if _stat(os.fstat(fd))!=file_seal['chain'][-1]['stat']:raise PlanError('upload_changed')
                        _,contains_secret=media._hash_and_scan(fd,os.fstat(fd).st_size,True,False,owner=True)
                        if contains_secret:raise PlanError('secret_upload_refused')
                        offset=0;tail=''
                        while credential_index is not None:
                            part=os.pread(fd,65536,offset)
                            if not part:break
                            offset+=len(part)
                            text=tail+part.decode('utf-8','replace')
                            if credential_index.hits(text):raise PlanError('managed_credential_in_upload')
                            tail=text[-256:]
                        if _stat(os.fstat(fd))!=file_seal['chain'][-1]['stat']:raise PlanError('upload_changed')
                    finally:os.close(fd)
                    step['file_seal']=file_seal
                actual, individual = _http_effects(kind,parsed,step['method'],step['body'])
                if step.get('file'):
                    actual=tuple(sorted(set(actual)|{'sensitive_delivery'}))
                step['effects'],step['individual_uv']=list(actual),False  # Effect labels never ask for UV.
                if kind == 'token_create':
                    alias=step.get('alias')
                    if not isinstance(alias,str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,31}',alias) or alias in aliases:
                        raise PlanError('token_alias')
                    aliases.add(alias)
                    if step.get('token_field') not in ('token','value','result.value') or step.get('id_field') not in ('id','result.id'):
                        raise PlanError('token_response_projection')
                if kind == 'token_revoke' and not isinstance(ref,str):
                    raise PlanError('token_reference')
            elif kind == 'token_destroy':
                if set(step) != {'kind','alias'} or step['alias'] not in aliases:
                    raise PlanError('token_alias')
                step['effects']=['sensitive_storage']
            elif kind == 'inspect':
                if (set(step) != {'kind','path','projection'} and not (set(step)=={'kind','path','other','projection'} and step.get('projection')=='digest-compare')) or step['projection'] not in ('metadata','keys','url-metadata','digest-compare'):
                    raise PlanError('safe_projection_required')
                step['source_seal']=path_seal(step['path'],key=self.key)
                if not step['source_seal']['exists']:
                    raise PlanError('missing_source')
                if step.get('other'):
                    step['other_seal']=path_seal(step['other'],key=self.key)
                    if not step['other_seal']['exists']:raise PlanError('missing_comparison')
                from . import danger
                step['individual_uv'] = False  # Explicit Agent J command executors own UV, never path guesses.
                step['effects']=['sensitive_storage']
            else:
                if set(step) != {'kind','source','destination'}:
                    raise PlanError('file_operation_shape')
                step['source_seal']=path_seal(step['source'],key=self.key)
                step['destination_seal']=path_seal(step['destination'],key=self.key)
                if not step['source_seal']['exists'] or step['destination_seal']['exists']:
                    raise PlanError('source_exists_destination_absent_required')
                from . import danger
                src,dst=step['source_seal']['path'],step['destination_seal']['path']
                paths = [src,dst]
                for item in step['source_seal'].get('tree', []):
                    paths.extend((os.path.join(src,item['name']),os.path.join(dst,item['name'])))
                if any(danger.hook_path(p) or danger.service_path(p) for p in paths) or _beyond_fence(self.host, step['source_seal'], step['destination_seal'], moved=kind != 'backup'):
                    raise PlanError('approval_root_requires_individual_operation')
                if dst.startswith(src.rstrip('/')+'/') or src.startswith(dst.rstrip('/')+'/'):
                    raise PlanError('overlapping_objects')
                step['individual_uv'] = False  # No effect-based UV inside a sealed ordinary plan.
                step['source'],step['destination']=src,dst
                step['effects']=['sensitive_storage'] + (['irreversible_destroy'] if kind in ('clean','migrate') else [])
            steps.append(step)
        h=self.host
        return SealedPlan(self,steps,h._task_id(),str(h.hist.epoch),h.channel,int(time.time())+600,['pending']*len(steps))

    async def approve(self, descriptors):
        # Reserve one operation lineage before any seal/network await. A second caller joins the same ledger.
        from .approval_review import digest
        key=(self.host._task_id(),digest(descriptors))
        locks=self.__dict__.setdefault('_approval_locks',{})
        lock=locks.setdefault(key,asyncio.Lock())
        async with lock:
            return await self._approve(descriptors)

    async def _approve(self, descriptors):
        from .approval_review import snapshot
        origin=snapshot(self.host) or {}
        if not origin.get('verified') or origin.get('suspicious') or self.host.cur_turn is None:
            return {'ok':False,'why':'trusted_owner_task_required'}
        from . import approval_review
        request_key=(self.host._task_id(),approval_review.digest(descriptors))
        operation = approval_review.digest({'channel':self.host.channel, 'session':origin.get('session'),
                                           'root':origin.get('root_message_id'), 'descriptors':descriptors})
        try:
            used=await asyncio.to_thread(lambda: any(self.operation_once.consumed(operation+':'+str(i)) for i in range(len(descriptors))))
        except LedgerBusy:
            return dict(BUSY)
        if used:
            return {'ok':False,'why':'operation_lineage_already_consumed_or_terminal'}
        prior=self.requests.get(request_key)
        if prior is not None:
            if any(state!='pending' for state in prior.states):
                return {'ok':False,'why':'operation_lineage_already_consumed_or_terminal'}
            if self._authority(prior):
                return {'ok':True,'plan':prior.rid,'steps':len(prior.steps),'expires':int(prior.expires)}
        try:
            plan=await asyncio.to_thread(self.seal,descriptors)
        except (ValueError,OSError,TypeError):
            return {'ok':False,'why':'invalid_bounded_plan'}
        # The owner's own live task is the instruction: no card. Every step still rechecks this authority and is spent once.
        if not self._authority(plan):
            return {'ok':False,'why':'authority_changed'}
        plan.rid=secrets.token_hex(16)
        plan.operation_once_key = operation
        self.requests[request_key]=self.plans[plan.rid]=plan
        self.host.st.log('bounded_plan',id=plan.rid,steps=len(plan.steps),types=sorted({step['kind'] for step in plan.steps}),
                         domains=sorted({_url(s['url']).hostname for s in plan.steps if 'url' in s}),result='sealed')
        return {'ok':True,'plan':plan.rid,'steps':len(plan.steps),'expires':int(plan.expires)}

    def _credential(self,plan,step):
        from . import elevate
        ref=step['credential']
        if ref.startswith('plan:'):
            item=plan.token_values.get(ref[5:])
            if item is None or item.get('revoked'):
                raise PlanError('token_unavailable')
            if urllib.parse.urlsplit(step['url']).netloc != item['origin']:
                raise PlanError('token_destination_changed')
            return bytearray(item['value'])
        spec,value=_credential(self.host.st,ref)
        if (hmac.new(self.key,bytes(value),hashlib.sha256).hexdigest()!=step['credential_epoch']
                or path_seal(spec['path'],key=self.key)!=step['credential_object']):
            elevate.wipe(value)
            raise PlanError('credential_epoch_changed')
        return value

    async def _ended(self,operation,rid,state):
        """The step is over whatever the disk says; an unwritten end state is owed and goes with the next use."""
        try:
            await asyncio.to_thread(self.operation_once.finish,operation,rid,state)
        except (PlanError,OSError):
            self.host.st.log('operation_ledger_owed',id=rid,state=state)

    async def execute(self,rid,index):
        from . import danger
        plan=self.plans.get(rid)
        if (plan is None or not self._authority(plan) or type(index) is not int
                or not 0<=index<len(plan.steps) or plan.states[index]!='pending'):
            return {'ok':False,'why':'plan_not_live_or_step_used'}
        # Steps run in order and a failed one ends the plan; a temporary token can still be taken back. Nothing is spent here.
        if (plan.steps[index].get('kind') not in ('token_revoke','token_destroy')
                and any(state!='completed' for state in plan.states[:index])):
            self.host.st.log('bounded_plan_step',id=rid,step=index,result='out_of_order')
            return {'ok':False,'why':'earlier_step_not_completed'}
        step=copy.deepcopy(plan.steps[index])
        # A sealed plan cannot turn an unknown executable descriptor into authority.
        if (step.get('kind') not in ('https_auth','backup','clean','migrate','token_create','token_use','token_revoke','token_destroy','inspect','token_recovery')
                or any(key in step for key in ('command','cmd','tool','tool_input'))
                or danger.unresolved_execution(step.get('tool', ''), step.get('tool_input', step))):
            plan.states[index]='denied'
            return {'ok':False,'why':'unresolved_execution'}
        if step['kind']=='token_revoke':
            token=plan.token_values.get(step['token_id'])
            if token is None:
                return {'ok':False,'why':'created_token_missing'}
            step['url'] += urllib.parse.quote(token['id'],safe='')
        operation = plan.operation_once_key+':'+str(index)
        plan.states[index]='reserving'  # atomic in-memory claim before the disk await
        try:
            reserved=await asyncio.to_thread(self.operation_once.reserve,operation,rid)
        except (PlanError,OSError) as e:        # nothing ran: this attempt only
            plan.states[index]='pending'
            if not self._authority(plan):       # ended while it waited
                plan.states[index]='revoked'
                self.operation_once.defer_finish(operation,rid,'revoked')
            return dict(BUSY) if isinstance(e,LedgerBusy) else {'ok':False,'why':'operation_ledger_unavailable'}
        if not reserved:
            plan.states[index]='unknown'
            return {'ok':False,'why':'operation_already_consumed'}
        if not self._authority(plan):
            plan.states[index]='revoked'
            await self._ended(operation,rid,'revoked')
            self.host.st.log('bounded_plan_step',id=rid,step=index,result='revoked')
            return {'ok':False,'why':'authority_changed'}
        plan.states[index]='reserved'
        # No heuristic per-step UV layer. Named Agent J commands enforce their
        # own list checks at their actual executor; this plan keeps its seals.
        try:
            if not self._authority(plan):
                raise PlanError('authority_changed')
            result=await asyncio.to_thread(self._execute,plan,step)
        except Exception:
            await self._ended(operation,rid,'unknown')
            plan.states[index]='unknown'  # never turn an uncertain external mutation back into a retryable step
            self.host.st.log('bounded_plan_step',id=rid,step=index,result='unknown')
            result={'ok':False,'why':'execution_failed_or_unknown'}
            record=step.get('record') if step['kind']=='token_recovery' else step.get('_recovery_record')
            if step['kind']=='token_revoke':record=(plan.token_values.get(step['token_id']) or {}).get('recovery_record')
            if record:
                result['recovery']=self.recovery.display(self.recovery.get(record),'en' if self.host.lang=='en' else 'zh')
                result['message']=result['recovery']['message']
            return result
        await self._ended(operation,rid,'completed')
        plan.states[index]='completed'
        self.host.st.log('bounded_plan_step',id=rid,step=index,result='completed')
        return {'ok':True,'plan':rid,'step':index,'result':result}

    def _execute(self,plan,step):
        from . import elevate
        kind=step['kind']
        if kind=='token_recovery':
            if self.resolver('api.cloudflare.com')!=step['resolved_ips']:raise PlanError('endpoint_changed')
            from . import secret_xfer
            spec=secret_xfer.registry_dest(self.host.st,step['credential'][7:])
            auth=self._credential(plan,step)
            try:
                return self.recovery.perform(step,auth,spec,self.transport,plan.rid,'en' if self.host.lang=='en' else 'zh')
            finally:elevate.wipe(auth)
        if kind in ('https_auth','token_create','token_use','token_revoke'):
            parsed=_url(step['url'])
            if self.resolver(parsed.hostname)!=step['resolved_ips']:
                raise PlanError('endpoint_changed')
            auth=self._credential(plan,step)
            try:
                if not self._authority(plan):
                    raise PlanError('authority_changed')
                transport_step=copy.deepcopy(step)
                body=_body(step['body'],step['content_type'])
                if step.get('file'):
                    if path_seal(step['file']['path'],key=self.key)!=step['file_seal']:
                        raise PlanError('upload_changed')
                    fd=os.open(step['file']['path'],os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
                    try:
                        if _stat(os.fstat(fd))!=step['file_seal']['chain'][-1]['stat']:raise PlanError('upload_changed')
                        chunks=[];total=0
                        while True:
                            chunk=os.read(fd,65536)
                            if not chunk:break
                            total+=len(chunk)
                            if total>MAX_BYTES:raise PlanError('upload_too_large')
                            chunks.append(chunk)
                        payload=b''.join(chunks)
                        if hmac.new(self.key,payload,hashlib.sha256).hexdigest()!=step['file_seal']['content_digest']:raise PlanError('upload_changed')
                    finally:os.close(fd)
                    boundary='agentj-'+secrets.token_hex(24)
                    fields=[]
                    for name,value in step['body'].items():
                        if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,31}',name):raise PlanError('multipart_field')
                        fields.append(('--'+boundary+'\r\nContent-Disposition: form-data; name="'+name+'"\r\n\r\n'+str(value)+'\r\n').encode())
                    fields.append(('--'+boundary+'\r\nContent-Disposition: form-data; name="'+step['file']['field']+'"; filename="upload.bin"\r\nContent-Type: application/octet-stream\r\n\r\n').encode()+payload+b'\r\n')
                    fields.append(('--'+boundary+'--\r\n').encode())
                    body=b''.join(fields)
                    transport_step['content_type']='multipart/form-data; boundary='+boundary
                if kind=='token_create':
                    from . import secret_xfer
                    spec=secret_xfer.registry_dest(self.host.st,step['credential'][7:])
                    step['_recovery_record']=self.recovery.begin(plan,step,step['credential'],spec,auth)
                elif kind=='token_revoke':
                    original=plan.token_values[step['token_id']]
                    if original.get('recovery_record'):
                        self.recovery.change(original['recovery_record'],state='revocation_unknown',last_approval=plan.rid)
                status,data=self.transport(transport_step,auth,body)
            finally:
                elevate.wipe(auth)
            if kind in ('token_create','token_revoke'):
                parsed_data=json.loads(data)
                if not 200<=status<300 or not isinstance(parsed_data,dict) or parsed_data.get('success') is not True or parsed_data.get('errors'):
                    raise PlanError('token_operation_not_confirmed')
            if kind=='token_create':
                def extract(field):
                    value=parsed_data
                    for key in field.split('.'):value=value[key]
                    return value
                identifier=extract(step['id_field'])
                if not isinstance(identifier,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',identifier):raise PlanError('bad_token_identifier')
                self.recovery.created(step['_recovery_record'],identifier,parsed_data['result'])
                token=extract(step['token_field'])
                if not isinstance(token,str) or not 1<=len(token)<=16384:raise PlanError('bad_token_response')
                plan.token_values[step['alias']]={'value':bytearray(token.encode()),'id':identifier,'origin':parsed.netloc,'revoked':False,'recovery_record':step['_recovery_record']}
            if kind=='token_revoke':
                token=plan.token_values[step['token_id']]
                receipt=parsed_data.get('result')
                if not isinstance(receipt,dict) or receipt.get('id')!=token['id']:
                    raise PlanError('token_revocation_receipt_mismatch')
                if token.get('recovery_record'):self.recovery.change(token['recovery_record'],state='revoked_confirmed',last_approval=plan.rid)
                token['revoked']=True
            # Never return the provider's raw response or a returned credential to an Agent.
            result={'status':status,'response_bytes':len(data),'untrusted_data':True}
            record=step.get('_recovery_record') if kind=='token_create' else plan.token_values[step['token_id']].get('recovery_record') if kind=='token_revoke' else None
            if record:result['recovery']=self.recovery.display(self.recovery.get(record),'en' if self.host.lang=='en' else 'zh')
            return result
        if kind=='token_destroy':
            token=plan.token_values.get(step['alias'])
            if token is None or not token.get('revoked'):
                raise PlanError('revoke_before_destroy')
            elevate.wipe(token['value']);token['value']=bytearray()
            return {'destroyed':True}
        if kind=='inspect':
            if path_seal(step['path'],key=self.key)!=step['source_seal']:
                raise PlanError('object_changed')
            if step.get('other'):
                current=path_seal(step['other'],key=self.key)
                if current!=step['other_seal']:raise PlanError('comparison_changed')
                return {'equal':hmac.compare_digest(step['source_seal'].get('content_digest','x'),current.get('content_digest','y'))}
            info=os.lstat(step['path'])
            # Safe metadata projection cannot leak URL userinfo, hook commands or raw configuration values.
            return {'exists':True,'regular_file':stat.S_ISREG(info.st_mode),'bytes':info.st_size,'mode':stat.S_IMODE(info.st_mode)}
        if _beyond_fence(self.host, step['source_seal'], step['destination_seal'], moved=kind != 'backup'): raise PlanError('protected_path')
        return copy_then_remove(step,self.key,remove=kind in ('clean','migrate'))

    async def recovery_view(self):
        from .approval_review import snapshot
        source=snapshot(self.host) or {}
        if source.get('verified') is not True or source.get('suspicious') or self.host.cur_turn is None:
            return {'ok':False,'why':'trusted_owner_task_required'}
        records=await asyncio.to_thread(self.recovery.list,'en' if self.host.lang=='en' else 'zh')
        return {'ok':True,'records':records,'authority_restored':False}

    def end_all(self):
        from . import elevate
        for plan in self.plans.values():
            for i, state in enumerate(plan.states):
                if state == 'pending' and getattr(plan,'operation_once_key',None):
                    self.operation_once.defer_finish(plan.operation_once_key+':'+str(i),plan.rid,'revoked')
            plan.states=["revoked" if state=="pending" else state for state in plan.states]
            for item in plan.token_values.values():
                # Durable ID + the original named management credential can reconcile/revoke without the child value.
                # A legacy value with no durable identifier is kept private until it can be reconciled.
                if item.get('revoked') or item.get('recovery_record') in self.recovery.records:elevate.wipe(item['value'])
        self.plans.clear()


def manager(host):
    if '_bounded_plan_manager' not in host.__dict__:host._bounded_plan_manager=Plans(host)
    return host._bounded_plan_manager


def _parent_fd(path,seal=None):
    parts=Path(path).parts
    fd=os.open('/',os.O_RDONLY|os.O_DIRECTORY)
    try:
        approved={entry['path']:entry.get('stat') for entry in (seal or {}).get('chain',[]) if entry.get('exists')}
        current='/'
        if seal is not None and _stat(os.fstat(fd))!=approved.get(current):raise PlanError('ancestor_changed')
        for piece in parts[1:-1]:
            nxt=os.open(piece,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=fd)
            os.close(fd);fd=nxt
            current=os.path.join(current,piece)
            if seal is not None and _stat(os.fstat(fd))!=approved.get(current):raise PlanError('ancestor_changed')
        return fd,parts[-1]
    except Exception:
        os.close(fd);raise


def _rename_exclusive(src_fd,src,dst_fd,dst):
    import ctypes
    lib=ctypes.CDLL(None,use_errno=True)
    call=getattr(lib,'renameat2',None)
    if call is None:
        raise PlanError('atomic_no_replace_unavailable')
    call.argtypes=[ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint]
    call.restype=ctypes.c_int
    if call(src_fd,os.fsencode(src),dst_fd,os.fsencode(dst),1)!=0:
        raise PlanError('object_or_destination_changed')


def _beyond_fence(host, *seals, moved=False):
    """No card stands in: the host reads (first seal), copies and moves only where the Agent's own fence would."""
    from . import danger, fence as f, hooks, uv_list
    st, home, paths = host.st, os.path.expanduser('~'), [x['path'] for x in seals]
    if f.isolation_off():          # the light fence: the Agent reads and writes anywhere, only Agent J's own state, settings and units stay as they are
        own = [*map(f._real, f.self_ro_paths(st, home))]
        ids = [[*map(str, f._ident(g) or ())] for g in own]
        return any(x.get('stat', '')[:2] in ids for s in seals[not moved:] for x in s['chain'] + s.get('tree', [])) or any(
            f._under(p, g) or f._under(g, p) for p in paths[not moved:] for g in own)
    src, why = paths[0], [f.host_write_refusal(st, p) for p in paths]
    guards = f.ro_trees(home) + f.self_ro_paths(st, home) + f.self_code_paths(st, home) + hooks.owner_secret_paths(st.root, home)
    for part in f.guard_parts(st, f._real(home), mac=sys.platform == 'darwin').values():
        guards += [part] if isinstance(part, str) else part
    ids = [[*map(str, f._ident(g) or ())] for g in guards]
    return (any(why) or src in uv_list.credential_paths(host)
            or danger.cred_path(src) or danger.cred_path(src + '/x') or any(x.get('stat', '')[:2] in ids for s in seals for x in s['chain'] + s.get('tree', []))
            or any(f._under(p, g) or f._under(g, p) for p in paths for g in map(f._real, guards)))


def copy_then_remove(step,key,remove=False):
    """Bound local file operation. Moves preserve original bytes in the approved recovery/destination.

    No arbitrary shell, no network copy, no symlink following and no irreversible recursive unlink executor.
    Cross-filesystem moves require separate owner handling rather than deleting a source after an uncertain copy.
    """
    if path_seal(step['source'],key=key)!=step['source_seal'] or path_seal(step['destination'],key=key)!=step['destination_seal']:
        raise PlanError('object_changed')
    sp,sn=_parent_fd(step['source'],step['source_seal'])
    try:dp,dn=_parent_fd(step['destination'],step['destination_seal'])
    except Exception:
        os.close(sp);raise
    try:
        expected=step['source_seal']['chain'][-1]['stat']
        if _stat(os.stat(sn,dir_fd=sp,follow_symlinks=False))!=expected:
            raise PlanError('object_changed')
        if remove:
            if os.fstat(sp).st_dev!=os.fstat(dp).st_dev:
                raise PlanError('cross_device_move_requires_individual_uv')
            _rename_exclusive(sp,sn,dp,dn)
            moved=path_seal(step['destination'],key=key)
            # Compare the exact moved inode and recursive approved contents, not its old pathname. The rename itself sets a new
            # ctime on a file (the last field), so that one cannot be compared; the contents are, byte for byte.
            if (moved['chain'][-1].get('stat') or [])[:-1]!=expected[:-1] or moved.get('tree')!=step['source_seal'].get('tree') or moved.get('content_digest')!=step['source_seal'].get('content_digest'):
                try:_rename_exclusive(dp,dn,sp,sn)
                except PlanError:pass  # never overwrite a concurrently created source to "roll back"
                raise PlanError('moved_object_changed_preserved')
            return {'moved':True,'source_removed':True,'recovery':step['destination'],'bytes_preserved':True}
        temporary='.agentj-copy-'+secrets.token_hex(16)
        tree={item['name']:item for item in step['source_seal'].get('tree',[])}
        def copy_node(sfd,name,dfd,outname,rel,meta):
            info=os.stat(name,dir_fd=sfd,follow_symlinks=False)
            if _stat(info)!=meta['stat'] or stat.S_ISLNK(info.st_mode):
                raise PlanError('object_changed')
            src=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|(os.O_DIRECTORY if stat.S_ISDIR(info.st_mode) else 0),dir_fd=sfd)
            try:
                if _stat(os.fstat(src))!=meta['stat']:raise PlanError('object_changed')
                if stat.S_ISDIR(info.st_mode):
                    os.mkdir(outname,0o700,dir_fd=dfd)
                    dest=os.open(outname,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=dfd)
                    try:
                        names=sorted(os.listdir(src))
                        expected_names=sorted(p[len(rel):] for p in tree if p.startswith(rel) and '/' not in p[len(rel):])
                        if names!=expected_names:raise PlanError('object_changed')
                        for child in names:
                            cr=rel+child
                            copy_node(src,child,dest,child,cr+'/' if stat.S_ISDIR(tree[cr]['stat'][3]) else cr,tree[cr])
                        if sorted(os.listdir(src))!=names:raise PlanError('object_changed')
                    finally:os.close(dest)
                else:
                    target=os.open(outname,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=dfd)
                    try:
                        h=hmac.new(key,digestmod=hashlib.sha256)
                        while True:
                            data=os.read(src,65536)
                            if not data:break
                            h.update(data)
                            view=memoryview(data)
                            while view:view=view[os.write(target,view):]
                        os.fsync(target)
                        if h.hexdigest()!=meta.get('content_digest') or _stat(os.fstat(src))!=meta['stat']:
                            raise PlanError('object_changed')
                    finally:os.close(target)
            finally:os.close(src)
        rootmeta={'stat':expected,'content_digest':step['source_seal'].get('content_digest')}
        try:
            copy_node(sp,sn,dp,temporary,'' if stat.S_ISDIR(expected[3]) else sn,rootmeta)
            if path_seal(step['source'],key=key)!=step['source_seal']:
                raise PlanError('object_changed')
            _rename_exclusive(dp,temporary,dp,dn)
        except Exception:
            # Remove only our randomly named staging artifact; never overwrite/delete the destination.
            try:
                st=os.stat(temporary,dir_fd=dp,follow_symlinks=False)
                if stat.S_ISREG(st.st_mode):os.unlink(temporary,dir_fd=dp)
            except OSError:pass
            raise
        return {'copied':True,'destination':step['destination'],'source_retained':True}
    finally:
        os.close(sp);os.close(dp)


def caller_origin(host,pid):
    """Reuse the host's live kernel/root proof; never borrow a mutable latest owner turn."""
    from .approval_material import verified_caller_origin
    return verified_caller_origin(host,pid)
