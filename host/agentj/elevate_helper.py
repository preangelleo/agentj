"""F17 advanced (P46) admin helper — ARCHITECTURE ADR-A155 + ADR-0319-sudo-uv. One password card installs (hash-pinned,
from a root-owned snapshot) a root-owned stdlib helper run as `python3 -I -S`, its allowlist (channel; each phone's Ed25519
and passkey key) and a sudoers line for exactly that helper. The Agent can call it but cannot sign: it runs one command only
with a fresh phone signature AND user-verified passkey assertion over this argv / why / effect (cwd line), ts ±120 s, an
unseen nonce. Wrappers / interpreters need a password card. A removed phone: `agentj sudo-helper sync` or `uninstall`."""
from __future__ import annotations

import hashlib
import json
import os
import pathlib
import platform
import pwd
import shlex
import sys
import tempfile

from . import wire

# Each installed seat owns its helper, allowlist, nonce ledger and sudoers entry.
# Do not remove legacy unsuffixed files: another installed user may still use them.
UID = os.getuid()
HELPER = f"/usr/local/libexec/agentj-elevate-{UID}"
KEYS = f"/etc/agentj/elevate-keys-{UID}.json"
STATE = f"/var/lib/agentj-elevate-{UID}"
SUDOERS = f"/etc/sudoers.d/agentj-elevate-{UID}"
PYTHON = "/usr/bin/python3"
HELPER_CMD = [PYTHON, "-I", "-S", HELPER]

# The helper itself: standalone, standard library only (it runs as root; it must not import anything the user can write).
HELPER_SOURCE = r'''#!/usr/bin/python3 -I -S
"""Agent J admin helper (F17). Runs ONE command as root when a paired phone signed it. Installed by `agentj sudo-helper`.
stdin: {"channel","device","id","n","ts","argv","why","effect","cwd","sig","fa"} → the command's stdout / stderr / exit status."""
import base64, fcntl, hashlib, json, os, re, shlex, subprocess, sys, time, urllib.parse

KEYS = "/etc/agentj/elevate-keys.json"
STATE = "/var/lib/agentj-elevate"
CONTEXT = "agentjarvis-elevate-v1"
UVLABEL = "agentjarvis/passkey/elevate/v1"
CWD = "\u6267\u884c\u76ee\u5f55 / runs in: "
SAFE_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
# 0319 (026#1, N4): the one list (serve uses it too): these run other programs → password, never approve-only
PW = (r"(?:r?bash|sh|ash|dash|zsh|ksh|mksh|t?csh|fish|busybox|toybox|python[^/]*|pypy[^/]*|node(?:js)?|perl(?:[0-9.]+)?"
      r"|lua(?:jit)?[0-9.]*|ruby[0-9.]*|irb[0-9.]*|php[0-9.]*|tclsh[0-9.]*|wish[0-9.]*|expect|deno|bun|java|jshell|osascript"
      r"|pwsh|mise|asdf|rtx|env|timeout|nice|ionice|nohup|stdbuf|setsid|chrt|taskset|flock|xargs|parallel|watch|time|sudo|sudoedit"
      r"|doas|su|runuser|pkexec|setpriv|capsh|chroot|unshare|nsenter|script|strace|ltrace|gdb|systemd-run|start-stop-daemon"
      r"|run-parts|make|gmake|bmake|[gmn]?awk|git|vim?|nvim|r?view|ex|vimdiff|emacs[^/]*|nano|ed|less|more|man|ssh|scp|sftp|socat)")
# name → (words, long options incl. getopt abbreviations, short letters)
COND = {"find": ("-exec -execdir -ok -okdir", "", ""), "rsync": ("", "--rsh --rsync-path", "e"),
        "systemctl": ("edit link set-environment import-environment", "", ""), "apt-get": ("", "--option --config-file", "oc"),
        "tar": ("", "--checkpoint-action --to-command --use-compress-program --info-script --new-volume-script --rsh-command "
                "--rmt-command", "IF")}
COND.update(apt=COND["apt-get"], gtar=COND["tar"], bsdtar=COND["tar"])

def password_needed(argv, reals=()):
    names = {os.path.basename(argv[0])} | {os.path.basename(r) for r in reals if r}
    if any(re.fullmatch(PW, n) for n in names):
        return True
    for n in names & set(COND):
        words, longs, letters = COND[n][0].split(), COND[n][1].split(), COND[n][2]
        for i, a in enumerate(argv[1:]):
            k = a.split("=", 1)[0]
            short = a[:1] == "-" and a[1:2] != "-" or (i == 0 and n.endswith("tar"))
            if a in words or len(k) > 3 and k[:2] == "--" and any(o.startswith(k) for o in longs) \
                    or short and any(c in a for c in letters) or n == "systemctl" and "/" in a and a[:1] != "-":
                return True
    return False

def resolve(a0):
    for p in ([a0] if os.path.isabs(a0) else [] if "/" in a0 else [os.path.join(d, a0) for d in SAFE_PATH.split(":")]):
        if os.path.isfile(p) and os.access(p, os.X_OK) and root_safe(os.path.dirname(p)):
            return os.path.realpath(p)
    return None

def root_safe(p):
    try:
        while True:
            s = os.stat(p)
            if s.st_uid or s.st_mode & 0o022:
                return False
            if p == os.path.dirname(p):
                return True
            p = os.path.dirname(p)
    except OSError:
        return False

# ---- Ed25519 verification, RFC 8032 §5.1.7 (cofactorless), extended coordinates
P = 2 ** 255 - 19
L = 2 ** 252 + 27742317777372353535851937790883648493
D = -121665 * pow(121666, P - 2, P) % P
SQRT_M1 = pow(2, (P - 1) // 4, P)

def _recover_x(y, sign):
    xx = (y * y - 1) * pow(D * y * y + 1, P - 2, P) % P
    x = pow(xx, (P + 3) // 8, P)
    if (x * x - xx) % P:
        x = x * SQRT_M1 % P
    if (x * x - xx) % P:
        raise ValueError("not on curve")
    if x == 0 and sign:
        raise ValueError("bad sign")
    return P - x if x & 1 != sign else x

def _decode(b):
    if len(b) != 32:
        raise ValueError("length")
    y = int.from_bytes(b, "little")
    sign = y >> 255
    y &= (1 << 255) - 1
    if y >= P:
        raise ValueError("range")
    x = _recover_x(y, sign)
    return (x, y, 1, x * y % P)

def _add(p, q):
    a = (p[1] - p[0]) * (q[1] - q[0]) % P
    b = (p[1] + p[0]) * (q[1] + q[0]) % P
    c = p[3] * 2 * D * q[3] % P
    d = p[2] * 2 * q[2] % P
    e, f, g, h = b - a, d - c, d + c, b + a
    return (e * f % P, g * h % P, f * g % P, e * h % P)

def _mul(s, p):
    q = (0, 1, 1, 0)
    while s:
        if s & 1:
            q = _add(q, p)
        p = _add(p, p)
        s >>= 1
    return q

_BY = 4 * pow(5, P - 2, P) % P
_B = (_recover_x(_BY, 0), _BY, 1, _recover_x(_BY, 0) * _BY % P)

def ed25519_verify(pub, msg, sig):
    try:
        if len(sig) != 64:
            return False
        a, r = _decode(pub), _decode(sig[:32])
        s = int.from_bytes(sig[32:], "little")
        if s >= L:
            return False
        h = int.from_bytes(hashlib.sha512(sig[:32] + pub + msg).digest(), "little") % L
        x, y = _mul(s, _B), _add(r, _mul(h, a))
        return (x[0] * y[2] - y[0] * x[2]) % P == 0 and (x[1] * y[2] - y[1] * x[2]) % P == 0
    except ValueError:
        return False

def unb64u(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))

# ---- P-256 ECDSA, affine (the key is from the root-owned allowlist)
EP = 2 ** 256 - 2 ** 224 + 2 ** 192 + 2 ** 96 - 1
EN = 0xffffffff00000000ffffffffffffffffbce6faada7179e84f3b9cac2fc632551
EG = (0x6b17d1f2e12c4247f8bce6e563a440f277037d812deb33a0f4a13945d898c296,
      0x4fe342e2fe1a7f9b8ee7eb4a7c0f9e162bce33576b315ececbb6406837bf51f5)

def _ea(p, q):
    if p is None or q is None:
        return p or q
    if p[0] == q[0] and (p[1] + q[1]) % EP == 0:
        return None
    m = (3 * p[0] * p[0] - 3) * pow(2 * p[1], EP - 2, EP) if p == q else (q[1] - p[1]) * pow(q[0] - p[0], EP - 2, EP)
    x = (m * m - p[0] - q[0]) % EP
    return x, (m * (p[0] - x) - p[1]) % EP

def _em(k, p):
    r = None
    while k:
        if k & 1:
            r = _ea(r, p)
        p, k = _ea(p, p), k >> 1
    return r

def uv_ok(k, fa, req, digest):
    try:
        cd, ad, sig = (unb64u(fa[x]) for x in ("cd", "ad", "sig"))
        c, m = json.loads(cd), ad + hashlib.sha256(cd).digest()
        ch = hashlib.sha256("\n".join([UVLABEL, req["channel"], req["device"], req["id"], "sudo", "approve", req["n"],
                                       digest]).encode()).digest()
        if (unb64u(fa["id"]) != unb64u(k["id"]) or c["type"] != "webauthn.get" or "topOrigin" in c
                or c["challenge"].rstrip("=") != base64.urlsafe_b64encode(ch).decode().rstrip("=")
                or c.get("crossOrigin", False) is not False or urllib.parse.urlsplit(c["origin"]).hostname != k["rp"]
                or ad[:32] != hashlib.sha256(k["rp"].encode()).digest() or ad[32] & 5 != 5):
            return False
        v, h = k["k"], hashlib.sha256(m).digest()
        if k["alg"] == -8:
            return ed25519_verify(unb64u(v[0]), m, sig)
        if k["alg"] != -7 or sig[0] != 0x30 or sig[1] != len(sig) - 2:
            return False
        rs, i = [], 2
        while i < len(sig):
            if sig[i] != 2:
                return False
            rs.append(int.from_bytes(sig[i + 2:i + 2 + sig[i + 1]], "big"))
            i += 2 + sig[i + 1]
        r, s = rs
        if i != len(sig) or not (0 < r < EN and 0 < s < EN):
            return False
        w = pow(s, EN - 2, EN)
        pt = _ea(_em(int.from_bytes(h, "big") * w % EN, EG), _em(r * w % EN, (int(v[0], 16), int(v[1], 16))))
        return pt is not None and pt[0] % EN == r
    except Exception:
        return False

def _h(s):
    return hashlib.sha256(s.encode()).hexdigest()

def fail(why, code=126):
    sys.stderr.write("agentj-elevate: refused (" + why + ")\n")
    sys.exit(code)

def main():
    if os.geteuid() != 0:
        fail("not root")
    try:
        req = json.loads(sys.stdin.read(70000))
        keys = json.load(open(KEYS))
        argv, why, effect, cwd = req["argv"], req["why"], req.get("effect") or "", req.get("cwd")
        if not (isinstance(argv, list) and argv and all(isinstance(x, str) and x and "\x00" not in x for x in argv)):
            fail("argv")
        real = resolve(argv[0])
        if password_needed(argv, (real,)):
            fail("password_required")
        if not re.fullmatch(r"[0-9a-f]{32}", req["id"]):
            fail("id")
        if not real or not root_safe(real):
            fail("argv0")
        if not (os.path.isabs(cwd) and os.path.realpath(cwd) == cwd and os.path.isdir(cwd)
                and effect.split("\n")[-1] == CWD + cwd and effect.count(CWD) == 1):
            fail("cwd")
        cst = os.stat(cwd)
        if req["channel"] != keys["channel"]:
            fail("channel")
        pub = unb64u(keys["devices"][req["device"]])
        ts, n = int(req["ts"]), str(req["n"])
        if len(n) != 32 or any(c not in "0123456789abcdef" for c in n):
            fail("nonce")
    except (ValueError, KeyError, TypeError, OSError, AttributeError):
        fail("shape")
    if abs(time.time() * 1000 - ts) > 120000:
        fail("stale")
    fields = [shlex.join(argv), why, effect]
    if 'envelope_sha256' in req:
        extra = req['envelope_sha256']
        if not isinstance(extra, str) or not re.fullmatch(r'[0-9a-f]{64}', extra):
            fail('envelope')
        fields.append(extra)
    digest = _h("\n".join([CONTEXT, "sudo"] + [_h(value) for value in fields]))
    msg = "\n".join([CONTEXT, req["channel"], req["device"], req["id"], "sudo", "allow", n, str(ts), digest, "-"]).encode()
    if not ed25519_verify(pub, msg, unb64u(req["sig"])):
        fail("signature")
    if not uv_ok(keys.get("uv", {}).get(req["device"]), req.get("fa"), req, digest):
        fail("uv")
    os.makedirs(STATE, mode=0o700, exist_ok=True)
    with open(os.path.join(STATE, "nonces.lock"), "a+") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        path = os.path.join(STATE, "nonces.json")
        try:
            seen = json.load(open(path))
        except (OSError, ValueError):
            seen = {}
        now = time.time()
        seen = {k: v for k, v in seen.items() if now - v < 600}
        if n in seen:
            fail("replay")
        seen[n] = now
        with open(path + ".tmp", "w") as f:
            json.dump(seen, f)
        os.replace(path + ".tmp", path)
    with open(os.path.join(STATE, "log"), "a") as f:
        f.write(json.dumps({"ts": int(time.time()), "device": req["device"], "id": req["id"],
                            "argv_sha256": hashlib.sha256(json.dumps(argv, ensure_ascii=False).encode()).hexdigest()}) + "\n")
    env = {"PATH": SAFE_PATH, "LC_ALL": "C", "LANG": "C", "HOME": "/root"}
    try:   # review M2: the folder checked before the signature is the one we run in (no swap / symlink in between)
        os.chdir(cwd)
        here = os.stat(".")
        if os.getcwd() != cwd or (here.st_dev, here.st_ino) != (cst.st_dev, cst.st_ino):
            fail("cwd")
    except OSError:
        fail("cwd")
    try:
        sys.exit(subprocess.run(argv, executable=real, env=env, stdin=subprocess.DEVNULL).returncode)
    except OSError as e:
        fail("exec: " + e.__class__.__name__, 127)

if __name__ == "__main__":
    main()
'''


# Bind the standalone source to this installer UID; tests execute these exact bytes.
HELPER_SOURCE = HELPER_SOURCE.replace('KEYS = "/etc/agentj/elevate-keys.json"', f'KEYS = "{KEYS}"').replace('STATE = "/var/lib/agentj-elevate"', f'STATE = "{STATE}"')
# serve decides with the helper's own rules (one source): password_needed / resolve / root_safe / CWD.
RULES = {"__name__": "agentj_elevate_rules"}
exec(compile(HELPER_SOURCE, HELPER, "exec"), RULES)


def is_mac() -> bool:
    return platform.system() == "Darwin"


def sudoers_text(user: str) -> str:
    if not user or not all(c.isalnum() or c in "._-" for c in user):
        raise ValueError("unusual user name")
    return ("# Agent J admin helper (F17) — written by `agentj sudo-helper install`. The helper runs nothing without a fresh\n"
            "# signature from a paired phone. Remove: `agentj sudo-helper uninstall` (or delete this file as root).\n"
            f"{user} ALL=(root) NOPASSWD: {' '.join(HELPER_CMD)}\n")


def _uv_key(pk: dict) -> dict:
    from cryptography.hazmat.primitives import serialization as ser
    from .passkey import load_spki
    k = load_spki(wire.unb64u(pk["spki"]), pk["alg"])       # RS256 passkeys: no helper (password card)
    n = k.public_numbers() if pk["alg"] == -7 else None
    v = [f"{n.x:x}", f"{n.y:x}"] if n else [wire.b64u(k.public_bytes(ser.Encoding.Raw, ser.PublicFormat.Raw))]
    return {"id": pk["id"], "rp": pk["rp"], "alg": pk["alg"], "k": v}


def keys_doc(st) -> dict:
    devs = {did: v["sk"] for did, v in st.devices().items() if v.get("sk")}
    uv = {}
    for did in devs:
        try:
            uv[did] = _uv_key(st.passkey_of_device(did))
        except Exception:  # noqa: BLE001 — no passkey: not a helper phone
            pass
    return {"version": 2, "channel": st.config()["channel"], "devices": devs, "uv": uv}


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def files(st, user: str) -> dict[str, bytes]:
    return {"agentj-elevate": HELPER_SOURCE.encode(), "elevate-keys.json": (json.dumps(keys_doc(st), indent=1) + "\n").encode(),
            "sudoers": sudoers_text(user).encode()}


def install_script(src: str, hashes: dict[str, str], mac: bool | None = None, keys_only: bool = False) -> str:
    """The one shell line the card shows: root-owned snapshot first, then the printed hashes, then install."""
    mac = is_mac() if mac is None else mac
    grp = "wheel" if mac else "root"
    check = "shasum -a 256 -c" if mac else "sha256sum -c"
    stage = STATE + "/stage-" + os.urandom(8).hex()
    q = shlex.quote
    names = ["elevate-keys.json"] if keys_only else ["agentj-elevate", "elevate-keys.json", "sudoers"]
    parts = ["set -eu", f"umask 077", f"rm -rf {stage}", f"install -d -m 0700 -o root -g {grp} {STATE} {stage}"]
    for n in names:
        parts.append(f"install -m 0600 -o root -g {grp} {q(src + '/' + n)} {stage}/{n}")
    parts.append("cd " + stage)
    parts.append("printf '%s\\n' " + " ".join(q(f"{hashes[n]}  {n}") for n in names) + f" | {check} --quiet -")
    parts.append(f"install -d -m 0755 -o root -g {grp} /etc/agentj")
    if not keys_only:
        parts.append(f"install -d -m 0755 -o root -g {grp} /usr/local/libexec")
        parts.append(f"install -m 0755 -o root -g {grp} agentj-elevate {HELPER}")
    parts.append(f"install -m 0644 -o root -g {grp} elevate-keys.json {KEYS}")
    if not keys_only:
        parts.append("visudo -cqf sudoers")
        parts.append(f"install -d -m 0750 -o root -g {grp} /etc/sudoers.d")
        parts.append(f"install -m 0440 -o root -g {grp} sudoers {SUDOERS}")
    parts.append(f"rm -rf {stage}")
    return "; ".join(parts)


def uninstall_script() -> str:
    return f"set -eu; rm -f {SUDOERS} {HELPER} {KEYS}; rm -rf {STATE}"


def status() -> dict:
    """Installed = helper + allowlist root-owned; devices = phones with a passkey in the allowlist."""
    out = {"installed": False, "devices": [], "channel": None}
    try:
        for p in (HELPER, KEYS):
            if os.lstat(p).st_uid != 0:
                return out
        if pathlib.Path(HELPER).read_bytes() != HELPER_SOURCE.encode():
            return {**out, 'why': 'update_required'}
        d = json.loads(pathlib.Path(KEYS).read_text())
        out.update(installed=True, devices=sorted(d.get("uv") or {}), channel=d.get("channel"))
    except (OSError, ValueError):
        pass
    return out


def helper_for(st, device: str) -> bool:
    s = status()
    return s["installed"] and s["channel"] == st.config()["channel"] and device in s["devices"]


def run(req: dict, timeout: int, sudo: str | None = None, helper_cmd: list[str] | None = None, cancel=None) -> dict:
    """serve → `sudo -n <helper>` with the signed request on stdin (no password anywhere)."""
    import subprocess
    from .elevate import sudo_bin, _cap, collect_command
    sudo = sudo or sudo_bin()
    if not sudo:
        return {"result": "no_sudo", "code": None, "stdout": "", "stderr": "", "truncated": False}
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "USER", "LOGNAME", "TZ")}
    env.update(LC_ALL="C", LANG="C")
    try:
        p = subprocess.Popen([sudo, "-n", "--", *(helper_cmd or HELPER_CMD)], stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, cwd="/", start_new_session=True)
        out, err, timed_out, overflow = collect_command(p, timeout, cancel, bytearray(json.dumps(req).encode()))
        if timed_out:
            o, t1 = _cap(out)
            er, t2 = _cap(err)
            return {"result": "timeout", "code": None, "stdout": o, "stderr": er, "truncated": overflow or t1 or t2}
    except OSError:
        return {"result": "no_sudo", "code": None, "stdout": "", "stderr": "", "truncated": False}
    o, t1 = _cap(out)
    er, t2 = _cap(err)
    if p.returncode == 126 and b"agentj-elevate: refused" in err:
        return {"result": "failed", "why": "helper_refused", "code": None, "stdout": "", "stderr": er, "truncated": False}
    if p.returncode == 1 and b"a password is required" in err:
        return {"result": "failed", "why": "helper_missing", "code": None, "stdout": "", "stderr": "", "truncated": False}
    return {"result": "done", "code": p.returncode, "stdout": o, "stderr": er, "truncated": overflow or t1 or t2}


# ---------------------------------------------------------------- CLI: agentj sudo-helper install | sync | uninstall | status
def cmd(a) -> int:
    from .elevate import client_request, EXIT_CARD, _say
    from .state import State
    st = State()
    from .instance import current
    if a.action in ("install", "sync") and current() > 1:
        print("管理员小助手每个系统用户只有一个，归实例 1；第 2 个及以后的席位不能装 / the admin helper belongs to instance 1",
              file=sys.stderr)
        return 2
    if a.action == "status":
        s = status()
        print(json.dumps(s) if a.json else (f"已安装 / installed · {len(s['devices'])} 台手机 / phones" if s["installed"]
                                           else "未安装 / not installed — agentj sudo-helper install"))
        return 0
    if a.action == "uninstall":
        argv, why, effect = ["sh", "-c", uninstall_script()], "卸载 Agent J 管理员小助手 / remove the Agent J admin helper", \
            "删除 sudoers 片段和小助手；之后管理员操作又要输密码 / admin cards need the password again"
    else:
        user = pwd.getpwuid(os.getuid()).pw_name
        fs = files(st, user)
        if not keys_doc(st)["uv"]:
            print("没有设了通行密钥的已配对手机 / no paired phone with a passkey", file=sys.stderr)
            return EXIT_CARD
        st.perm_dir.mkdir(mode=0o700, exist_ok=True)       # visible to serve AND to a fenced Agent (its /tmp is private)
        src = tempfile.mkdtemp(prefix="helper-", dir=st.perm_dir)
        for n, data in fs.items():
            p = pathlib.Path(src) / n
            p.write_bytes(data)
            p.chmod(0o644)
        os.chmod(src, 0o755)
        keys_only = a.action == "sync"
        argv = ["sh", "-c", install_script(src, {n: sha(d) for n, d in fs.items()}, keys_only=keys_only)]
        n = len(keys_doc(st)["uv"])
        why = (f"更新管理员小助手认可的手机（{n} 台）/ update the phones the admin helper accepts ({n})" if keys_only else
               "安装 Agent J 管理员小助手：以后管理员操作在手机上点同意并验证通行密钥 / install the admin helper: later admin cards need Approve + passkey")
        effect = (f"写入 {KEYS}" if keys_only else
                  f"写入 {HELPER}、{KEYS}、{SUDOERS}（只允许这个小助手免密，且它只认已配对手机的签名）")
    try:
        res = client_request(st, {"t": "sudo", "argv": argv, "why": why, "effect": effect, "cwd": "/", "timeout": 120})
    finally:
        if a.action != "uninstall":
            import shutil
            shutil.rmtree(src, ignore_errors=True)
    if a.json:
        print(json.dumps({k: v for k, v in res.items() if k != "stdout"}, ensure_ascii=False))
    elif res.get("result") == "done" and res.get("code") == 0:
        print("SUDO_HELPER: ok — " + ("已卸载 / removed" if a.action == "uninstall" else "已安装 / installed"))
    else:
        sys.stderr.write(res.get("stderr", ""))
        print(f"SUDO_HELPER: {res.get('result')} — {_say(res) if res.get('result') != 'done' else 'exit ' + str(res.get('code'))}",
              file=sys.stderr)
    return 0 if res.get("result") == "done" and res.get("code") == 0 else EXIT_CARD


def add_parser(sub) -> None:
    sp = sub.add_parser("sudo-helper", help="管理员小助手：install 装一次（手机上输一次密码），之后 sudo 卡点同意并验证通行密钥 · sync · uninstall · status / "
                                            "the admin helper: one password card, then sudo cards need Approve + passkey")
    sp.add_argument("action", choices=["install", "sync", "uninstall", "status"])
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(fn=lambda a: sys.exit(cmd(a)))
