"""R-0109 R8 paid gateway client of the Default Agent; see agentjarvis/ARCHITECTURE.md R-0109 0.31.13 R8."""
import hashlib
import re
import secrets
import threading
import time

from . import cloud, seaturl

URL = ''    # set at R7 (chairman approval) only; empty = no paid route (0.31.12 behaviour)
MODEL, ENV = 'agentj/default-agent', 'AGENTJ_DEFAULT_AGENT_KEY'
CTX = 'agentj-default-agent-%s-v1'
TOKEN = re.compile(r'dat_[\w-]{22}_[\w-]{43}', re.A)


def base():
    try:
        return URL and cloud.check_url(URL)
    except cloud.CloudError:
        return ''


def _int(v):
    return v if type(v) is int else None


class Gate:
    """One Default Agent session's token: host memory only (and the stand-in's env); never logged."""

    def __init__(self, host, reason, region):
        self.st, self.seat, self.reason = host.st, getattr(host, 'seat', None), reason
        self.region = 'cn' if region == 'cn' else 'intl'
        self.sid, self.lock = secrets.token_urlsafe(18), threading.Lock()
        self.token, self.exp, self.left, self.budget, self.every, self.ts = None, 0, None, 0, 60, 0

    def _send(self, kind, inner, tok=None, cert=None):
        u = base()
        if not u:
            return 0, {}
        if inner is not None:
            ch = cloud.channel_of(self.st)
            self.ts = max(int(time.time()), self.ts + 1)       # strictly increasing
            inner = cloud.envelope(CTX % kind, {'v': 1, 't': 'agent_' + kind, 'channel': ch, 'session_id': self.sid,
                                                'ts': self.ts, **inner}, self.st.signing_key())
        try:
            st, o = cloud.post_json(f'{u}/v1/agent/{kind}', {**(inner or {}), **({'cert': cert} if cert else {})}, auth=tok)
        except cloud.CloudError as e:
            st, o = e.kind, {}
        if st != 200:
            c = (o.get('error') or {}).get('code') if isinstance(o.get('error'), dict) else None
            self.st.log('default_agent_gateway', step=kind, status=st, code=c if re.fullmatch(r'[a-z_]{1,32}', str(c)) else None)
        return st, o

    def open(self):
        """A new token (the gateway voids this seat's previous one) and its first heartbeat at once."""
        cert = self.seat.cert() if self.seat and base() else None
        if not cert:
            return False
        with self.lock:
            ch = cloud.channel_of(self.st)
            st, o = self._send('open', {'seat_id': seaturl.seat_id(ch), 'reason': self.reason, 'region': self.region}, cert=cert)
            t = o.get('token')
            if st != 200 or not isinstance(t, str) or not TOKEN.fullmatch(t) or t[4:26] != ch or not _int(o.get('expires_at')):
                return False       # review F8: no expiry = no usable token (unbeaten, the gateway voids it ≤ 60 s)
            self.token, self.exp = t, o['expires_at']
            self.left = self.budget = _int(o.get('budget_micro')) or 0
            self.every = min(60, max(1, _int(o.get('heartbeat_s')) or 60))
        return self.beat()

    def beat(self):
        with self.lock:
            t = self.token
            if not t:
                return False
            st, o = self._send('heartbeat', {'tok': hashlib.sha256(t.encode()).hexdigest()[:16]}, t)   # binds this token
            if st == 200:
                x = _int(o.get('left_micro'))
                self.exp, self.left = _int(o.get('expires_at')) or self.exp, self.left if x is None else x
            elif type(st) is int and 400 <= st < 500 and self.token == t:
                self.token = None          # refused: the next turn renews (a voided older token never clears a new one)
            return st == 200

    def due(self):
        # < $0.10 left of what was spent from (a fresh small token — the seat's day / month remainder — is not reissued)
        return not self.token or self.exp - time.time() < 600 or self.left < min(100_000, self.budget)

    def close(self):
        with self.lock:
            t, self.token = self.token, None
            if t:
                self._send('close', None, t)
