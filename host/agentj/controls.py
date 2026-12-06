"""Phone controls (PROMPT-26 item 3; ADR-A50 – A54; PROTOCOL §8 "phone controls"): signed write commands from a paired phone
and the stop-everything switch.

Every write a phone asks for — delete a memory item, undo it, stop everything, resume, enable / disable a scheduled task — is
decided exactly like an approval: only a ready session of a device on the allowlist that has an approval key, and only with a
valid Ed25519 signature over

    "agentjarvis-control-v1\\n" + channel + "\\n" + device id + "\\n" + action + "\\n" + nonce + "\\n" + ts + "\\n"
    + hex(SHA-256(UTF-8 object))

where `object` is the action's target, spelled out per action in `object_text()` (it carries the content hash the phone saw,
so a signature cannot be re-pointed at another item). `ts` (ms) must be within ±120 s of the host's clock and each nonce is
taken once. Signature wrong → nothing happens; every accepted or refused command is one line in `controls.log` (0600, hashes
only — like approvals.log) and, when the activity log is on, a readable line in activity.log.

The stop switch (`estop.json`, 0600) survives restarts: while it is on, serve interrupts and does not run the Agent, denies
every permission request, ends every batch grant and runs no scheduled task. Only a signed `resume` from a phone or
`agentj resume` at the terminal (remote pairing password) turns it off.
"""
from __future__ import annotations

import hashlib
import json
import re
import time

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from . import wire, passkey

CONTEXT = "agentjarvis-control-v1"
ACTIONS = ("mem_rm", "mem_undo", "estop", "resume", "task_on", "task_off",
           # P71 (PROTOCOL §17.7): the friends page's signed writes
           "fr_set", "pg_set", "pg_del", "fr_add", "fr_discoverable", "fr_card",
           "fr_ctx")                   # P73 (ADR-A176): a friend's 「补充设定」 — the owner's own setting, never a message
FRIEND_ACTIONS = ACTIONS[6:]
ACTIONS += ("update", "bots_write", "setup_mark")   # P115: the first-run checklist card (first_run.py)
ACTIONS += ("pair_new",)                             # P153: a paired remote opens a pairing for another one (§3.3)
ACTIONS += ("security_begin", "security_verify", "security_retire")
ACTIONS += ("dev_name", "dev_unbind", "dev_add", "dev_confirm")   # P171 (§24): the phone's 遥控器管理 page (remotes.py)
ACTIONS += ("agent_name",)          # P181 (§22.2): long-press the Agent's name in the reply card header → rename (names.py)
ACTIONS += ("cards_get",)           # P203 (§29.1): the signed read of every open card (a snapshot, changes nothing)
ACTIONS += ("mail_allow",)          # P207 (§25): the address book adds an address to the e-mail channel's allowlist (P170)
ACTIONS += ("reset", "rescue_do")    # P332 (§33): 紧急修复 — ① reset the connection · a whitelisted repair action (reset.py)
ACTIONS += ("event_write",)  # fixed subscription scope, reviewed/enabled and acknowledgment set
ACTIONS += ("heartbeat_write",)  # P537: paired owner prompt edits
ACTIONS += ("approval_set",)        # P336 (§8): the approval level / goal-without-card switch (approval_level.py)
ACTIONS += ("cmd_run",)             # P361 (§34): Settings 「执行」 — one whitelisted command name (cmdrun.RUN_CMDS)
ACTIONS += ("term_open", "term_line", "term_sudo", "term_forget")   # P408 (§38): the web terminal (terminal.py)
ACTIONS += ("elev_stop",)           # P406 (§11.2): 「停止」 on a running sudo command's strip (elevate.py)
ACTIONS += ("elev_watch",)          # P406 F1 (§11.2): show / stop showing that command's masked output on this phone
ACTIONS += ("vault_share",)         # P414 (§37.11): let this remote use the stored computer password (term_vshare.py)
ACTIONS += ("fr_gsay",)             # P426 #170 (§17.7): a message in 「我的设备」, the owner's own Same owner devices
ACTIONS += ("skill_archive", "skill_restore")   # P426 #181-3 (§39): 「归档」/「恢复」 on the 技能 page (skill_usage.py)
ACTIONS += ("fr_report_reply", "fr_report_remark")  # P498 trusted owner controls
ACTIONS += ("files_write",)   # P478: paired phone local-file scopes
ACTIONS += ("wechat",)  # P501: fixed channel setup/unbind/verification controls
ACTIONS += ("host_write",)  # P503d: mail settings/test only
ACTIONS += ("seat_transfer", "seat_transfer_cancel")   # P547: move the seat to another host (+ Face ID) · revoke that code
ACTIONS += ("task_migrate",)        # P570c: 「重新迁移」 on the 定时任务 page (sysmigrate.phone)
ACTIONS += ("forward_set",)         # P554: the forward button's destination (ui.forward_destination), shared by every remote
ACTIONS += ("keys_op",)
ACTIONS += ("assist_grant", "assist_revoke", "assist_term_grant")   # 0269-w2-assist (§41): official remote assist grant (+ Face ID) · revoke (assist.py)
ACTIONS += ("budget_set",)          # 0269-w3-policy (§42): the owner's day / month budget — raising needs Face ID (budget.py)
ACTIONS += ("auth_rescue",)         # 0269-login: 「重新登录」 under a reply — login / code / cancel (login_flow.py)
ACTIONS += ("mail_fwd", "private_file_get", "private_file_revoke", "main_thread_interrupt")  # #324: explicit owner forward, all original parameters signed
ACTIONS += ("owner_hosts_set",)  # feedback400: paired owner SSH table, every change + UV
ACTIONS += ("isolation_set",)  # 0386: the main harness isolation setting, both directions + UV
ACTIONS += ("setup_run", "setup_cancel")  # isolated fixed-schema installation namespace
ACTIONS += ("native_scheduler_control", "upgrade_decision", "browser_grant", "browser_grant_revoke")
ACTIONS += ("browser_profile_decide",)
TS_SKEW_MS = 120_000
NONCE_KEEP_S = 600
_NONCE = re.compile(r"[0-9a-f]{32}")


_SURROGATE = re.compile(r"[\ud800-\udfff]")     # raw: the source holds no surrogate (static string scans)


def _js_number(x) -> str:
    """0.30.5 (ADR-0305): a number exactly as JavaScript's JSON.stringify writes it (ECMA-262 Number::toString), so a float
    the host stored (mail triage usd_per_day 0.0) hashes like the page's copy after JSON.parse ("0"). Python writes 0.0 /
    1e-05 / 1e+21 / -0.0. Values the page cannot hold exactly are refused (ValueError -> check() "shape"), never hashed
    to a digest the page would not produce: NaN / ±Infinity, and an int whose JS spelling differs from its digits."""
    if isinstance(x, bool):
        return "true" if x else "false"
    if isinstance(x, int):
        s = str(int(x))
        if abs(x) > 2 ** 53:        # beyond 2^53 JS reads a nearby double: keep only ints it reads AND writes back exactly
            try:
                exact = float(x) == x and _js_number(float(x)) == s
            except OverflowError:
                exact = False
            if not exact:
                raise ValueError("integer not exactly representable in JavaScript")
        return s
    if x != x or x in (float("inf"), float("-inf")):
        raise ValueError("non-finite number")
    if x == 0:
        return "0"
    m = re.fullmatch(r"(-?)(\d+)(?:\.(\d+))?(?:e([+-]\d+))?", repr(float(x)))
    sign, ip, fp, e = m.group(1), m.group(2), m.group(3) or "", int(m.group(4) or 0)
    digits = (ip + fp).lstrip("0")
    point = len(ip) + e - (len(ip + fp) - len(digits))   # value = 0.digits × 10^point
    digits = digits.rstrip("0")
    k = len(digits)
    if k <= point <= 21:
        return sign + digits + "0" * (point - k)
    if 0 < point <= 21:
        return sign + digits[:point] + "." + digits[point:]
    if -6 < point <= 0:
        return sign + "0." + "0" * -point + digits
    exp = point - 1
    return sign + digits[0] + ("." + digits[1:] if k > 1 else "") + "e" + ("+" if exp >= 0 else "-") + str(abs(exp))


def _js_string(s: str) -> str:
    if _SURROGATE.search(s):       # JS writes a lone surrogate as \udXXX, Python cannot UTF-8 it: refuse, don't diverge
        raise ValueError("lone surrogate")
    return json.dumps(s, ensure_ascii=False)


def canonical_json(o) -> str:
    """wire.js canonicalJson, byte for byte (ADR-0305): keys sorted by UTF-16 code units, no spaces, UTF-8, JS number
    spelling. TypeError for a non-JSON value / non-string key, ValueError for a value the page cannot reproduce."""
    if isinstance(o, dict):
        if not all(isinstance(k, str) for k in o):
            raise TypeError("not JSON: non-string key")
        return "{" + ",".join(_js_string(k) + ":" + canonical_json(o[k])
                              for k in sorted(o, key=lambda k: k.encode("utf-16-be", "surrogatepass"))) + "}"
    if isinstance(o, (list, tuple)):
        return "[" + ",".join(canonical_json(v) for v in o) + "]"
    if isinstance(o, str):
        return _js_string(o)
    if o is None:
        return "null"
    if isinstance(o, (bool, int, float)):
        return _js_number(o)
    raise TypeError("not JSON")


def object_text(action: str, obj: dict) -> str:
    """The exact text whose SHA-256 the phone signs for each action (the phone builds the same string from what it shows).

    mem_rm   : source id \\n file name ("" for a single-file source) \\n file SHA-256 \\n item id
    mem_undo : trash id
    estop / resume : "all"
    task_on / task_off / task_migrate : task id \\n contract SHA-256 (task.json + its prompt file, tasks.contract_sha)
    fr_set   : friend id \\n op (group | block | unblock | delete) \\n value (the group id; "" otherwise)
    pg_set   : the group's canonical JSON (sorted keys, no spaces, UTF-8 — wire.js canonicalJson)
    pg_del   : group id
    fr_add   : Agent ID \\n note
    fr_discoverable : "on" | "off"
    fr_card  : owner \\n intro
    fr_ctx   : friend id \\n text (the whole new 「补充设定」; "" clears it)
    dev_name : device id \\n new name          (P171, §24)
    dev_unbind : device id
    dev_add  : "new" · P190 (§27) a reverse pairing: "rv" \n the scanned code's rendezvous channel
    dev_confirm : device id \\n the 6-digit code the new device shows
    agent_name : the new Agent name as typed (P181, §22.2)
    cards_get : "cards" (P203, §29.1)
    mail_allow : address as sent \n role (owner | guest)  (P207, §25)
    reset    : the `what` ("connection")                  (P332, §33)
    rescue_do : the action name (help | report | reconnect | restart | linger | rollback | new_session)
    approval_set : key (approval.level | approval.goal_nocard) \n value (safe | standard | full | harness | true | false)  (P336, P551)
    term_open : the mode ("line")          term_line : terminal id \n the line          (P408, §38)
    term_sudo : terminal id \n sudo request id          term_forget : "forget"
    elev_stop : the running sudo card's id   (P406, §11.2)      elev_watch : card id \n on | off
    vault_share : "share" (P414, §37.11; object {})
    fr_gsay  : "devices" \n the message text   (P426, §17.7: the 「我的设备」 group)
    skill_archive / skill_restore : op (archive | restore) \\n skill name   (P426 #181-3, §39)
    seat_transfer : "transfer"          seat_transfer_cancel : "cancel"          (P547; object {})
    forward_set : share | wx | tg, plus "\nmigrate" for a remote's own earlier local choice   (P554)
    auth_rescue : "login\\n" agent · "code\\n" the code as sent · "cancel"   (0269-login; controls.log never keeps a code's hash)
    assist_grant : minutes \n pinned assist key id \n seat id          assist_revoke : "revoke"   (0269-w2-assist, §41)
    (a missing / null text field is "", as wire.js `?? ''`)
    """
    if action == "native_scheduler_control":
        return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    if action == "fr_report_reply":
        return ("resend\n" if obj.get("resend") is True else "") + f"{obj['id']}\n{obj['text']}"
    if action == "fr_report_remark":
        return f"{obj['friend']}\n{obj['name']}"
    if action in ("host_write", "heartbeat_write", "event_write", "owner_hosts_set", "isolation_set"):
        return canonical_json(obj)      # 0.30.5 ADR-0305: was json.dumps — "0.0" ≠ the page's "0" (bad_signature on mail_set)
    if action in ("bots_write", "mail_fwd", "private_file_get", "private_file_revoke", "main_thread_interrupt"):
        return json.dumps(obj["request"], sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    if action == "setup_cancel":
        return "cancel"
    if action == "setup_run":
        target = {k: obj[k] for k in ("item", "op", "params", "rev")}
        return json.dumps(target, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    if action == "setup_mark":       # item id \n choice (selected | unused | later | start_exit) \n checklist revision
        return f"{obj['item']}\n{obj['choice']}\n{int(obj['rev'])}"
    if action in ("upgrade_decision", "browser_grant", "browser_grant_revoke"):
        return canonical_json(obj)
    if action == "browser_profile_decide":
        return "\n".join(obj[k] for k in ("id", "scope", "decision"))
    if action == "update":
        return "latest"
    if action == "seat_transfer":    # P547: object {} — issue a seat transfer code (+ this remote's Face ID)
        return "transfer"
    if action == "seat_transfer_cancel":
        return "cancel"
    if action == "forward_set":      # P554: the destination \n migrate (only when it moves a remote's local choice)
        return str(obj["dest"]) + ("\nmigrate" if obj.get("migrate") is True else "")
    if action == "cards_get":        # P203: a read; the signature proves the approved device, the object is constant
        return "cards"
    if action == "pair_new":
        return "start"
    if action in ("security_begin", "security_verify", "security_retire"):
        return str(obj["epoch"])+"\n"+"\n".join(sorted(obj["keep"]))
    if action == "dev_name":         # P171: device id \n new name
        return f"{obj['device']}\n{obj['name']}"
    if action == "dev_unbind":
        return str(obj["device"])
    if action == "agent_name":       # P181: the new name exactly as sent (the host normalises after the check)
        return str(obj["name"])
    if action == "mail_allow":       # P207: the address exactly as sent \n role
        return f"{obj['addr']}\n{obj['role']}"
    if action == "reset":            # P332: ① — the object is constant {"what": "connection"}
        return str(obj["what"])
    if action == "rescue_do":        # P332: the whitelisted action's name (reset.RESCUE_ACTIONS); no argument travels
        return str(obj["action"])
    if action == "cmd_run":          # P361: the whitelisted command's name (cmdrun.RUN_CMDS); no argument travels
        return str(obj["cmd"])
    if action == "term_open":        # P408 (§38): object {"mode": "line"} → "line"
        return str(obj["mode"]) + ("\n" + str(obj["resume"]) if "resume" in obj else "")
    if action == "term_line":        # the terminal id \n the line exactly as sent (a confirmed dangerous line)
        return f"{obj['id']}\n{obj['line']}"
    if action == "term_sudo":        # the terminal id \n the host's sudo request id
        return f"{obj['id']}\n{obj['rid']}"
    if action == "term_forget":      # object {} — delete this device's cached computer password
        return "forget"
    if action == "elev_stop":        # P406 (§11.2): the running sudo card's id
        return str(obj["id"])
    if action == "elev_watch":       # P406 F1 (§11.2): the card's id \n on | off
        return f"{obj['id']}\n{'on' if obj['on'] is True else 'off'}"
    if action == "vault_share":      # P414 (§37.11): object {} — let this remote use the stored computer password
        return "share"
    if action == "term_go":          # P414 (§37.13): never signed — controls.log keeps only the SHA-256 of the Agent's line
        return str(obj.get("cmd") or "")
    if action in ("skill_archive", "skill_restore"):   # P426 #181-3 (§39): op \n the skill's name
        return f"{obj['op']}\n{obj['name']}"
    if action == "approval_set":     # P336: key \n value (a boolean as true / false)
        v = obj["value"]
        return f"{obj['key']}\n{('true' if v else 'false') if isinstance(v, bool) else v}"
    if action == "dev_add":
        return f"rv\n{obj['rv']}" if obj.get("rv") else "new"
    if action == "dev_confirm":      # the new device's id \n the 6-digit code its screen shows
        return f"{obj['device']}\n{obj['code']}"
    if action == "files_write":
        return f"{obj['op']}\n{obj['path']}\n{obj['expires']}"
    if action == "mem_rm":
        return f"{obj['src']}\n{obj['file']}\n{obj['fsha']}\n{obj['iid']}"
    if action == "mem_undo":
        return str(obj["id"])
    if action in ("estop", "resume"):
        return "all"
    if action in ("task_on", "task_off", "task_migrate"):
        return f"{obj['id']}\n{obj['tsha']}"
    if action == "fr_set":
        return f"{obj['friend']}\n{obj['op']}\n{_s(obj.get('value'))}"
    if action == "pg_set":
        return json.dumps(obj["group"], sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    if action == "pg_del":
        return str(obj["id"])
    if action == "fr_add":
        return f"{obj['id']}\n{_s(obj.get('note'))}"
    if action == "fr_discoverable":
        return "on" if obj.get("on") else "off"
    if action == "fr_card":
        return f"{_s(obj.get('owner'))}\n{_s(obj.get('intro'))}"
    if action == "fr_ctx":
        return f"{obj['friend']}\n{_s(obj.get('text'))}"
    if action == "fr_gsay":          # P426 #170: the group is fixed ("devices"); the text exactly as sent
        return f"devices\n{obj['text']}"
    if action == "wechat":
        return f"{obj['op']}\n{obj['id']}\n{obj['code']}"
    if action == "keys_op":
        return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    if action == "assist_term_grant":
        return f"{int(obj['minutes'])}\n{obj['key_id']}\n{obj['seat']}\nterminal"
    if action == "assist_grant":     # 0269-w2-assist (§41): minutes \n key id \n seat (key id + seat from the host's step 1)
        return f"{int(obj['minutes'])}\n{obj['key_id']}\n{obj['seat']}"
    if action == "assist_revoke":    # object {} — only narrows (no Face ID)
        return "revoke"
    if action == "budget_set":       # 0269-w3-policy (§42.2): canonical JSON of the fields sent ({day?, month?}, wire.js)
        from .budget import canonical
        return canonical(obj)
    if action == "auth_rescue":      # 0269-login: "login\n<agent>" · "code\n<the code as sent>" · "cancel"
        a = obj["action"]
        return {"login": lambda: f"login\n{obj['agent']}", "code": lambda: f"code\n{obj['code']}",
                "cancel": lambda: "cancel"}[a]()
    raise ValueError("bad action")


def _s(v) -> str:
    return "" if v is None else str(v)


def object_digest(action: str, obj: dict) -> str:
    return hashlib.sha256(object_text(action, obj).encode()).hexdigest()


def signed_message(channel: str, device: str, action: str, nonce: str, ts: int, digest_hex: str) -> bytes:
    if action not in ACTIONS:
        raise ValueError("bad action")
    return f"{CONTEXT}\n{channel}\n{device}\n{action}\n{nonce}\n{ts}\n{digest_hex}".encode()


def verify(sign_pub: bytes, sig: bytes, channel: str, device: str, action: str, nonce: str, ts: int, digest_hex: str) -> bool:
    if len(sign_pub) != 32 or len(sig) != 64:
        return False
    try:
        Ed25519PublicKey.from_public_bytes(sign_pub).verify(sig, signed_message(channel, device, action, nonce, ts, digest_hex))
        return True
    except (InvalidSignature, ValueError):
        return False


class Nonces:
    """Each nonce once, within the ts window (in memory: a Noise session cannot be replayed anyway; this is the second lock)."""

    def __init__(self):
        self.seen: dict[str, float] = {}
        self.mail_offers: dict[str, tuple] = {}

    def issue_mail(self, device, digest):
        import secrets
        now=time.monotonic()
        self.mail_offers={n:v for n,v in self.mail_offers.items() if now-v[2]<120}
        if len(self.mail_offers)>=1000:
            raise ValueError("too_many")
        n=secrets.token_hex(16)
        self.mail_offers[n]=(device,digest,now)
        return n

    def take(self, n: str, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        for k in [k for k, t in self.seen.items() if now - t > NONCE_KEEP_S]:
            del self.seen[k]
        if n in self.seen or len(self.seen) > 10_000:
            return False
        self.seen[n] = now
        return True


def check(st, nonces: Nonces, channel: str, device: str, obj: dict, action: str, target: dict) -> str | None:
    """None when the command may run, else the refusal reason (shape | stale | replay | no_key | bad_signature)."""
    n, ts, sig = obj.get("n"), obj.get("ts"), obj.get("sig")
    if not isinstance(n, str) or not _NONCE.fullmatch(n) or not isinstance(ts, int) or isinstance(ts, bool) \
            or not isinstance(sig, str) or len(sig) > 100:
        return "shape"
    if abs(time.time() * 1000 - ts) > TS_SKEW_MS:
        return "stale"
    sk = st.sign_key(device)
    if not sk:
        return "no_key"
    try:
        sigb = wire.unb64u(sig)
    except ValueError:
        sigb = b""
    try:
        digest = object_digest(action, target)
    except (KeyError, TypeError, ValueError):
        return "shape"
    if not verify(sk, sigb, channel, device, action, n, ts, digest):
        return "bad_signature"
    count = None
    if action == "host_write":
        if target.get("kind") not in ("mail_set", "mail_test"):
            return "shape"
        offer=nonces.mail_offers.get(n)
        if not offer or offer[:2]!=(device,digest) or not 0<=time.monotonic()-offer[2]<120:
            return "stale"
        from .action_policy import mail_role_downgrade
        if mail_role_downgrade(target):
            if not nonces.take(n):
                return "replay"
            nonces.mail_offers.pop(n, None)
            return None
        pk = st.passkey_of_device(device)
        if not pk:
            return "no_passkey"
        try:
            f = passkey.approval_fields(obj.get("fa"))
            if f["id"] != pk["id"]:
                return "passkey_required"
            ch = passkey.elevate_challenge(channel,device,n,action,n,digest)
            count = passkey.verify_assertion(pk,f,ch)
        except (passkey.PasskeyError,ValueError):
            return "passkey_required"
    if not nonces.take(n):
        return "replay"
    if action == "host_write":
        nonces.mail_offers.pop(n,None)
    if count is not None:
        st.passkey_count(device, pk["id"], count)
    return None


def log(st, *, action: str, device: str | None, result: str, obj: dict | None = None, sig: str | None = None,
        n: str | None = None, ts: int | None = None, extra: dict | None = None) -> None:
    """One line in controls.log (0600): what was asked, by whom, the outcome — the object only as its SHA-256. `extra`
    (P414): ids / counts only (e.g. the approving remote of a `vshare`), never text."""
    rec = {"ts": int(time.time()), "action": action, "device": device, "result": result}
    if extra:
        rec.update({k: v for k, v in extra.items() if k not in rec and isinstance(v, (str, int, bool)) and len(str(v)) <= 80})
    if obj is not None:
        try:
            rec["object_sha256"] = object_digest(action, obj)
        except (KeyError, TypeError, ValueError):
            pass
    if sig:
        rec["n"], rec["sig_ts"], rec["sig"] = n, ts, sig
    st.append_private(st.controls_path, json.dumps(rec, ensure_ascii=False))


# ------------------------------------------------------------------ the stop switch (estop.json)
def estop_state(st) -> dict:
    """{"on": bool, "at": unix s, "by": "phone:<device>" | "terminal"} — a broken file reads as ON (fail closed)."""
    try:
        d = json.loads(st.estop_path.read_text())
    except FileNotFoundError:
        return {"on": False}
    except (OSError, ValueError, UnicodeDecodeError):
        return {"on": True, "at": 0, "by": "unreadable"}
    if not isinstance(d, dict):
        return {"on": True, "at": 0, "by": "unreadable"}
    return {"on": d.get("on") is not False, "at": d.get("at") if isinstance(d.get("at"), int) else 0,
            "by": str(d.get("by", ""))[:80]}


def set_estop(st, on: bool, by: str) -> dict:
    rec = {"on": bool(on), "at": int(time.time()), "by": by[:80]}
    with st.config_lock():
        st.write_private(st.estop_path, json.dumps(rec).encode())
    return rec
