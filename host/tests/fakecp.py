"""A tiny fake control plane (PROTOCOL.md §7) on 127.0.0.1 for host tests. It verifies every envelope the way the real
one must (shape → pk → channel derivation → signature → |ts − now| ≤ 300 → strict schema) and records what it accepted."""
from __future__ import annotations

import base64
import hashlib
import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

CONTEXTS = {"/v1/host/login": "agentjarvis-host-login-v1", "/v1/host/poll": "agentjarvis-host-poll-v1",
            "/v1/host/report": "agentjarvis-host-report-v1", "/v1/host/sync": "agentjarvis-host-sync-v1",
            "/v1/host/rename": "agentjarvis-host-rename-v1", "/v1/host/seat-bind": "agentjarvis-host-seat-bind-v1",
            "/v1/host/seat-leave": "agentjarvis-host-seat-leave-v1",
            "/v1/host/upgrade-auth": "agentjarvis-host-upgrade-auth-v1",
            "/v1/host/seat-transfer": "agentj-host-seat-transfer-v1",                   # P547
            "/v1/host/seat-transfer/cancel": "agentj-host-seat-transfer-cancel-v1",
            "/v1/host/seat-transfer/status": "agentj-host-seat-transfer-status-v1"}
KEYS = {"login": {"v", "t", "channel", "ts"}, "poll": {"v", "t", "channel", "ts", "login_id"},
        "report": {"v", "t", "channel", "ts", "seq", "agent", "devices", "pending"},
        "sync": {"v", "t", "channel", "ts", "results"}, "rename": {"v", "t", "channel", "ts", "name"},
        "seat_bind": {"v", "t", "channel", "ts", "token", "name"}, "seat_leave": {"v", "t", "channel", "ts"},
        "upgrade_auth": {"v", "t", "channel", "ts", "code", "version"},
        "seat_transfer": {"v", "t", "channel", "ts", "token_hash", "handover"},   # P547 (dashboard seat_transfer.ts KEYS)
        "seat_transfer_cancel": {"v", "t", "channel", "ts"}, "seat_transfer_status": {"v", "t", "channel", "ts"}}
OPTIONAL = {"report": {"agent_name", "machine", "language", "language_at", "harness", "notices_v", "notice_receipts"},   # A3.2 / A1 (0.15): optional report keys
            "seat_bind": {"arrival"},   # P547: the new host's HMAC'd arrival (dashboard hostapi.ts OPTIONAL seat_bind)
            "seat_leave": {"host"}}     # the binding that is left; any other one is "not found"
# the live 0.14 dashboard (agentjarvis/dashboard/src/hostapi.ts at the 0.14 release): same KEYS, report OPTIONAL only
# ["agent_name", "machine"] (anything else → 400 bad_request in openEnvelope, before the seq gate), and no upgrade-auth route
# (→ the front Worker's bare `404 Not Found`, text/plain)
OPTIONAL_014 = {"report": {"agent_name", "machine"}}
PATH_OF = {"seat_bind": "/v1/host/seat-bind", "seat_leave": "/v1/host/seat-leave",
           "upgrade_auth": "/v1/host/upgrade-auth", "seat_transfer": "/v1/host/seat-transfer",
           "seat_transfer_cancel": "/v1/host/seat-transfer/cancel", "seat_transfer_status": "/v1/host/seat-transfer/status"}
SEAT_TOKEN = re.compile(r"aj[th]_[A-Za-z0-9_-]{43}")   # P547: ajh_ = a host-issued transfer code


def unb64u(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def channel_id(pub: bytes) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(b"agentjarvis/channel/v1" + pub).digest()[:16]).rstrip(b"=").decode()


class FakeCP:
    def __init__(self, interval: int = 4, bound_after: int = 2):
        self.interval, self.bound_after = interval, bound_after
        self.lock = threading.Lock()
        self.logins: dict[str, dict] = {}
        self.reports: list[dict] = []          # accepted (signature-valid) report bodies, whatever the answer
        self.rejected: list[tuple[str, int]] = []
        self.poll_times: list[float] = []
        self.last_seq = 0
        self.script: list = []                 # scripted answers for /report: "replay" | "unbound" | 500 | ("hang", s)
        self.login_mode = "ok"                 # ok | already_bound
        self.syncs: list[dict] = []            # accepted sync bodies
        self.unbind: list[dict] = []           # pending unbind requests handed out on /sync until a result names them
        self.sync_extra: dict = {}             # extra keys in the sync answer (must be ignored by the host)
        self.sync_times: list[float] = []
        self.unbind_factory = None             # n → fresh requests for every sync (a hostile control plane)
        self.bound_name = None                 # A3.2: agent_name in the bound poll answer (None = absent)
        self.sync_name = None                  # A3.2: agent_name in every sync answer (None = absent; "NULL" = JSON null)
        self.renames: list[dict] = []          # accepted rename bodies
        self.rename_script: list = []          # scripted rename answers: "taken" | "unbound" | "rate" | "bad" | 500 | ("echo", n)
        self.taken = {"wren"}                  # names (lower case) already used in the company
        self.bound_extra = {"devices": [{"id": "EVILEVILEVILEVIL", "pub": "A" * 43, "name": "evil"}],
                            "approve": ["EVILEVILEVILEVIL"], "allowlist": ["x"]}
        # seat setup §4: /v1/host/seat-bind
        self.seat_tokens: set[str] = set()     # issued, unexpired codes (single use: removed when bound)
        self.seat_binds: list[dict] = []       # accepted (signature-valid) seat-bind bodies
        self.seat_script: list = []            # scripted answers: "invalid" | "taken" | "payment" | "rate" | "already_bound"
        #                                        | "bad_name" | "garbled" (200 without a usable body) | int (5xx)
        self.seat_channel_bound: set[str] = set()
        self.seat_bound_token: dict[str, tuple] = {}   # channel → (code, name) that bound it (review SS-02: idempotent replay)
        # P547: /v1/host/seat-transfer[/cancel|/status] — channels in xfer_hosts count as bound
        self.xfer_hosts: set[str] = set()
        self.xfers: list[dict] = []            # accepted seat-transfer bodies
        self.xfer_live: dict[str, dict] = {}   # channel → {"status", "token_hash", "handover"}
        self.xfer_answer: dict | None = None   # a scripted status answer
        # review SS-02: /v1/host/seat-leave
        self.seat_leaves: list[dict] = []      # accepted (signature-valid) seat-leave bodies
        self.leave_script: list = []           # scripted answers: "not_found" | "rate" | int (5xx)
        self.seat_host = "h_seat"              # the host id of every seat bound here
        self.seats_left: set[str] = set()      # host ids that left by themselves
        # A1 (0.15): the account's one language value; None = an older server (the report answer carries neither key)
        self.account_language: str | None = None
        self.account_language_at = 0
        # F12 / C2: /v1/host/upgrade-auth — grants {code: version}; spent {(channel, code)}
        self.grants: dict[str, str] = {}
        self.grant_expired: set[str] = set()
        self.spent: set[tuple] = set()
        self.upgrade_auths: list[dict] = []
        self.upgrade_script: list = []         # scripted answers: "rate" | int (5xx)
        self.server_014 = False                # P44 back-compat: answer like the live 0.14 server (see OPTIONAL_014)
        cp = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, obj):
                b = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def do_POST(self):
                n = int(self.headers.get("content-length", 0))
                raw = self.rfile.read(n)
                ctx = CONTEXTS.get(self.path)
                if cp.server_014 and self.path == "/v1/host/upgrade-auth":
                    b = b"Not Found"
                    self.send_response(404)
                    self.send_header("content-type", "text/plain")
                    self.send_header("content-length", str(len(b)))
                    self.end_headers()
                    self.wfile.write(b)
                    return
                if not ctx:
                    return self._send(404, {"error": "not_found"})
                inner, err = cp.verify(ctx, raw, self.headers.get("content-type", ""))
                if err:
                    cp.rejected.append((self.path, err[0]))
                    return self._send(*err)
                code, obj = cp.handle(self.path, inner)
                if code == "hang":
                    time.sleep(obj)
                    code, obj = 200, {"ok": True}
                self._send(code, obj)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.httpd.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *a):
        self.httpd.shutdown()
        self.httpd.server_close()

    # ------------------------------------------------------------ §7 checks
    def verify(self, ctx: str, raw: bytes, ctype: str):
        if "application/json" not in ctype or len(raw) > 32 * 1024:
            return None, (400, {"error": "bad_request"})
        try:
            env = json.loads(raw)
            assert isinstance(env, dict) and set(env) == {"pk", "body", "sig"}
            pk, body, sig = unb64u(env["pk"]), env["body"], unb64u(env["sig"])
        except Exception:
            return None, (400, {"error": "bad_request"})
        if len(pk) != 32:
            return None, (401, {"error": "bad_signature"})
        try:
            Ed25519PublicKey.from_public_bytes(pk).verify(sig, f"{ctx}\n{body}".encode("ascii"))
            inner = json.loads(unb64u(body).decode("utf-8"))
        except (InvalidSignature, ValueError, UnicodeDecodeError):
            return None, (401, {"error": "bad_signature"})
        if not isinstance(inner, dict) or inner.get("channel") != channel_id(pk):
            return None, (401, {"error": "bad_signature"})
        if abs(inner.get("ts", 0) - time.time()) > 300:
            return None, (401, {"error": "stale"})
        t = inner.get("t")
        extra = set(inner) - KEYS.get(t, set())
        if (inner.get("v") != 1 or t not in KEYS or not KEYS[t] <= set(inner) or not extra <= (OPTIONAL_014 if self.server_014 else OPTIONAL).get(t, set())
                or CONTEXTS[PATH_OF.get(t, f"/v1/host/{t}")] != ctx):
            return None, (400, {"error": "bad_request"})
        return inner, None

    def host_of(self, channel: str) -> str:
        return self.seat_host

    def handle(self, path: str, inner: dict):
        with self.lock:
            if path == "/v1/host/login":
                if self.login_mode == "already_bound":
                    return 409, {"error": "already_bound"}
                lid = base64.urlsafe_b64encode(b"L" * 16).rstrip(b"=").decode()
                self.logins[lid] = {"polls": 0, "last": 0.0, "channel": inner["channel"]}
                return 201, {"login_id": lid, "user_code": "BCDF-2345", "verification_uri": self.url + "/link",
                             "expires_in": 600, "interval": self.interval, "devices": ["ignored"]}
            if path == "/v1/host/poll":
                lg = self.logins.get(inner["login_id"])
                if not lg or lg["channel"] != inner["channel"]:
                    return 404, {"error": "not_found"}
                now = time.monotonic()
                self.poll_times.append(now)
                if lg["last"] and now - lg["last"] < 4:
                    lg["last"] = now
                    return 429, {"error": "slow_down"}
                lg["last"] = now
                lg["polls"] += 1
                if lg["polls"] < self.bound_after:
                    return 200, {"status": "pending"}
                return 200, {"status": "bound", "host_id": "h_1", "tenant": {"slug": "acme-co", "name": "Acme\x1b[2J Co"},
                             **self.bound_extra, **({"agent_name": self.bound_name} if self.bound_name is not None else {})}
            if path == "/v1/host/seat-bind":
                self.seat_binds.append(inner)
                if not (isinstance(inner["token"], str) and SEAT_TOKEN.fullmatch(inner["token"])):
                    return 400, {"error": "bad_request"}
                step = self.seat_script.pop(0) if self.seat_script else None
                answers = {"invalid": (404, {"error": "invalid_setup"}), "payment": (402, {"error": "payment_required"}),
                           "rate": (429, {"error": "rate_limited"}), "already_bound": (409, {"error": "already_bound"}),
                           "bad_name": (400, {"error": "bad_name"}), "garbled": (200, {"status": "bound", "host_id": "!"}),
                           "billing_busy": (409, {"error": "billing_busy"})}
                if step in answers:
                    return answers[step]
                if isinstance(step, int):
                    return step, {"error": "internal"}
                if inner["channel"] in self.seat_channel_bound:
                    prev = self.seat_bound_token.get(inner["channel"])
                    if prev and prev[0] == inner["token"]:      # the same code from the same key: replay of the 200
                        return 200, {"status": "bound", "host_id": "h_seat", "tenant": {"slug": "acme-co", "name": "Acme\x1b[2J Co"},
                                     "agent_name": prev[1]}
                    return 409, {"error": "already_bound"}
                if inner["token"] not in self.seat_tokens:
                    return 404, {"error": "invalid_setup"}
                if step == "taken" or inner["name"].lower() in self.taken:
                    base = inner["name"]
                    return 409, {"error": "name_taken", "suggestions": [f"{base} 2", "bad‮name", f"{base} 3", 7]}
                self.seat_tokens.discard(inner["token"])
                self.seat_channel_bound.add(inner["channel"])
                self.seat_bound_token[inner["channel"]] = (inner["token"], inner["name"])
                self.taken.add(inner["name"].lower())
                return 200, {"status": "bound", "host_id": "h_seat", "tenant": {"slug": "acme-co", "name": "Acme\x1b[2J Co"},
                             "agent_name": inner["name"], **self.bound_extra}
            if path == "/v1/host/seat-transfer":
                self.xfers.append(inner)
                if inner["channel"] not in self.xfer_hosts:
                    return 404, {"error": "not_bound"}
                self.xfer_live[inner["channel"]] = {"status": "issued", "token_hash": inner["token_hash"], "handover": inner["handover"]}
                return 201, {"setup_id": "s_xfer1", "expires_at": int(time.time()) + 86400, "tenant": {"slug": "acme-co", "name": "Acme"}}
            if path == "/v1/host/seat-transfer/cancel":
                x = self.xfer_live.get(inner["channel"])
                if x and x["status"] == "issued":
                    x["status"] = "revoked"
                    return 200, {"status": "cancelled"}
                return 200, {"status": "bound" if x and x["status"] == "bound" else "none"}
            if path == "/v1/host/seat-transfer/status":
                if self.xfer_answer is not None:
                    return 200, self.xfer_answer
                x = self.xfer_live.get(inner["channel"])
                return 200, {"status": x["status"] if x else "none", "expires_at": int(time.time()) + 86400 if x else None}
            if path == "/v1/host/seat-leave":
                self.seat_leaves.append(inner)
                step = self.leave_script.pop(0) if self.leave_script else None
                if step == "rate":
                    return 429, {"error": "rate_limited"}
                if isinstance(step, int):
                    return step, {"error": "internal"}
                if (step == "not_found" or inner["channel"] not in self.seat_channel_bound
                        or inner.get("host", self.host_of(inner["channel"])) != self.host_of(inner["channel"])):
                    if step != "not_found" and inner.get("host") in self.seats_left:   # its own leave, asked again
                        return 200, {"status": "left"}
                    return 404, {"error": "not_found"}
                self.seats_left.add(self.host_of(inner["channel"]))
                self.seat_channel_bound.discard(inner["channel"])
                self.seat_bound_token.pop(inner["channel"], None)
                return 200, {"status": "left"}
            if path == "/v1/host/credential-revoke" and inner["channel"] not in self.seat_channel_bound:
                return 403, {"error": "not_bound"}
            if path == "/v1/host/rename":
                self.renames.append(inner)
                step = self.rename_script.pop(0) if self.rename_script else None
                if step == "unbound":
                    return 403, {"error": "not_bound"}
                if step == "rate":
                    return 429, {"error": "rate_limited"}
                if step == "bad":
                    return 400, {"error": "bad_name"}
                if isinstance(step, int):
                    return step, {"error": "internal"}
                if isinstance(step, tuple) and step[0] == "echo":
                    return 200, {"ok": True, "name": step[1]}
                if step == "taken" or inner["name"].lower() in self.taken:
                    base = inner["name"]
                    return 409, {"error": "name_taken", "suggestions": [f"{base} 2", f"{base} 3", "bad\u202ename", f"{base} 4", 7]}
                self.taken.add(inner["name"].lower())
                return 200, {"ok": True, "name": inner["name"]}
            if path == "/v1/host/sync":
                self.syncs.append(inner)
                self.sync_times.append(time.monotonic())
                if self.unbind_factory:
                    return 200, {"unbind": self.unbind_factory(len(self.syncs))}
                done = {x["id"] for x in inner["results"]}
                self.unbind = [u for u in self.unbind if u["id"] not in done]
                name = {} if self.sync_name is None else {"agent_name": None if self.sync_name == "NULL" else self.sync_name}
                return 200, {"unbind": list(self.unbind), **self.sync_extra, **name}
            if path == "/v1/host/upgrade-auth":
                self.upgrade_auths.append(inner)
                step = self.upgrade_script.pop(0) if self.upgrade_script else None
                if step == "rate":
                    return 429, {"error": "rate_limited"}
                if isinstance(step, int):
                    return step, {"error": "internal"}
                v = self.grants.get(inner["code"])
                if v is None:
                    return 404, {"error": "invalid_authorization"}
                if inner["version"] != v:
                    return 409, {"error": "version_mismatch", "version": v}
                if inner["code"] in self.grant_expired:
                    return 410, {"error": "expired"}
                if (inner["channel"], inner["code"]) in self.spent:
                    return 409, {"error": "already_used"}
                self.spent.add((inner["channel"], inner["code"]))
                return 200, {"ok": True, "version": v, "expires_at": int(time.time() * 1000) + 86_400_000}
            # report
            self.reports.append(inner)
            step = self.script.pop(0) if self.script else None
            if step == "unbound":
                return 403, {"error": "not_bound"}
            if step == "replay":
                return 409, {"error": "replay"}
            if isinstance(step, int):
                return step, {"error": "internal"}
            if isinstance(step, tuple) and step[0] == "hang":
                return "hang", step[1]
            if inner["seq"] <= self.last_seq:
                return 409, {"error": "replay"}
            self.last_seq = inner["seq"]
            out = {"ok": True, "approve": ["EVILEVILEVILEVIL"]}
            if self.account_language is not None:     # A1: last write wins, ties keep the account value
                if (inner.get("language") in ("zh", "en") and isinstance(inner.get("language_at"), int)
                        and inner["language_at"] > self.account_language_at):
                    self.account_language, self.account_language_at = inner["language"], inner["language_at"]
                out.update(language=self.account_language, language_at=self.account_language_at)
            return 200, out
