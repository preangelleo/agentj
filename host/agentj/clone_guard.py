"""clone-guard 1206 (PROTOCOL §2 auth `fp` / `mode`, close 4008): a host identity copied to another computer never takes
the relay channel from the original.

`<state>/machine.json` {"v","fp","src","at","how"} is written at `agentj init` ("init"), by `agentj pair --new-host`
("new_host") and, for a state that predates it, at the first start ("first_start": record only, never refuse). check():
ok · recorded · cloned (same source, other fingerprint) · unknown (no id here, or another source — never refused).
A cloned serve runs serve_cloned(): control socket answers `status` (relay_state "cloned"), nothing else runs, and every
REPORT_EVERY s a report-only relay connection (`mode:"cloned"`, only when the challenge offers `clone1` — an older relay
would take any auth as the host) lets the phones say why. Relay close 4008 = another computer's copy keeps taking the
channel: DUPLICATE_RETRY s between attempts, never the 1 s takeback."""
from __future__ import annotations

import asyncio
import contextlib
import hmac
import json
import os
import re
import secrets
import signal
import time

from . import machine_fp, wire

CLOSE_DUPLICATE = 4008
REPORT_EVERY = 600.0
DUPLICATE_RETRY = 600.0
NEW_HOST = "agentj pair --new-host"
MOVE = ("原来那台不再用了：在原来那台用「转移席位到另一台 Agent J 主机」把席位转给这台，或在原来那台运行 `agentj service uninstall`。",
        "Retiring the original? On it, use “Move this seat to another Agent J host” to move its seat here, or run "
        "`agentj service uninstall` there.")    # st_4RaO ②: what to do on the old computer
TEXT = ("这份 Agent J 是从另一台 Agent J 主机复制来的（比如用迁移助理整机搬过来），不能和原来那台同时使用。请在这台 Agent J 主机上运行 "
        "`agentj pair --new-host` 重新配对成新的 Agent J 主机，或回到原来那台使用。" + MOVE[0],
        "This copy of Agent J was copied from another computer (for example by Migration Assistant) and can't run alongside "
        "the original. On this computer run `agentj pair --new-host` to pair it as a new host, or go back to the original "
        "computer. " + MOVE[1])
DUP_HINT = ("只留一台 Agent J 主机用这个身份；另一台运行 `agentj pair --new-host` 重新配对成新主机 / keep this identity on one computer; "
            "on the other run `agentj pair --new-host` to pair it as a new host")
_NONCE = re.compile(r"[A-Za-z0-9_-]{43}")
_FP = re.compile(r"[0-9a-f]{32}")
SOURCES = ("ioplatformuuid", "machineguid", "wsl-machineguid", "machine-id")
ARCHIVE = "copied-"          # inside the new state root: hidden from the Agent like the rest of it (security F1)
_CUR: dict = {}


class NotCloned(Exception):
    """`agentj pair --new-host` on the computer this identity was paired on: nothing to do."""


def path(st):
    return st.root / "machine.json"


def load(st) -> dict | None:
    try:
        rec = json.loads(path(st).read_text())
    except (OSError, ValueError):
        return None
    ok = isinstance(rec, dict) and isinstance(rec.get("fp"), str) and _FP.fullmatch(rec["fp"]) and rec.get("src") in SOURCES
    return rec if ok else None             # damaged / foreign = no record: never a refusal (security F5)


def _now() -> tuple[str | None, str]:
    fp, src = machine_fp.current()
    _CUR.update(fp=fp, src=src)
    return fp, src


def record(st, how: str, cur=None) -> dict | None:
    fp, src = cur or _now()
    if not fp:
        return None
    from .state import _write_private
    rec = {"v": 1, "fp": fp, "src": src, "at": int(time.time()), "how": how}
    _write_private(path(st), json.dumps(rec).encode())
    return rec


def check(st, *, record_missing: bool = True) -> dict:
    try:
        fp, src = _now()
    except Exception:  # noqa: BLE001 — an unreadable machine id never stops serve / pair (security F5)
        return {"state": "unknown", "src": "error"}
    rec = load(st)
    if rec is None:
        if record_missing and fp:
            with contextlib.suppress(OSError):
                if record(st, "first_start", (fp, src)):
                    return {"state": "recorded", "src": src}
        return {"state": "unknown", "src": src}
    if not fp or rec.get("src") != src:
        return {"state": "unknown", "src": src}
    return {"state": "ok" if hmac.compare_digest(rec["fp"], fp) else "cloned", "src": src, "at": rec.get("at")}


def auth_fields(channel: str, sk) -> dict:
    """The relay auth `fp` of this computer (cached by the last check()), keyed by this identity's own secret so the relay
    cannot match it against machine ids known elsewhere (security F6); {} when unknown."""
    fp = _CUR.get("fp")
    return {"fp": machine_fp.relay_fp(fp, channel, sk.sign(machine_fp.SALT_TAG))} if fp else {}


def recent(d: dict | None) -> dict | None:
    return dict(d) if d and time.time() - d.get("at", 0) <= 2 * DUPLICATE_RETRY else None


async def report_once(st, cfg: dict, sk, cert: str | None) -> str:
    from websockets.asyncio.client import connect
    from websockets.exceptions import ConnectionClosed
    ch = cfg["channel"]
    try:
        async with connect(f"{cfg['relay'].rstrip('/')}/v1/host/{ch}", max_size=2**16, open_timeout=10) as ws:
            msg = json.loads(await asyncio.wait_for(ws.recv(), 10))
            n = msg.get("n") if isinstance(msg, dict) else None
            if msg.get("t") != "challenge" or not isinstance(n, str) or not _NONCE.fullmatch(n):
                return "bad_challenge"
            if "clone1" not in (msg.get("caps") or []):
                return "no_caps"            # never authenticate at an older relay: it would replace the original
            from .serve import auth_sig
            sig = auth_sig(sk, ch, n)
            auth = {"t": "auth", "pk": wire.b64u(st._ed_pub(sk)), "sig": wire.b64u(sig), "mode": "cloned", **auth_fields(ch, sk)}
            if cert:
                auth["cert"] = cert
            await ws.send(json.dumps(auth))
            await asyncio.wait_for(ws.recv(), 10)
            return "answered"
    except ConnectionClosed as e:
        return "noted" if getattr(e.rcvd, "code", None) == CLOSE_DUPLICATE else "closed"
    except Exception:  # noqa: BLE001 — a report is best effort; the next one comes REPORT_EVERY s later
        return "error"


async def report_loop(st, stopping: asyncio.Event, sk, cfg: dict, cert_fn) -> None:
    while not stopping.is_set():
        cert = await asyncio.to_thread(cert_fn)
        st.log("clone_report", result=await report_once(st, cfg, sk, cert))
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(stopping.wait(), REPORT_EVERY * (1 + secrets.randbelow(201) / 1000))


async def serve_cloned(st, seen: dict, *, events: str = "quiet", stopping: asyncio.Event | None = None) -> None:
    """`agentj serve` on a copy: the control socket answers `status`, everything else is refused; no Agent, no bots."""
    from . import __version__, seatcert
    from .serve import claim_control_sock
    if stopping is None:
        stopping = asyncio.Event()
        for sig in (signal.SIGINT, signal.SIGTERM):
            asyncio.get_running_loop().add_signal_handler(sig, stopping.set)
    cfg = st.config()

    async def on_ctl(r, w):
        with contextlib.suppress(Exception):
            while line := await r.readline():
                req = json.loads(line)
                cmd = req.get("cmd") if isinstance(req, dict) else None
                res = ({"ok": True, "version": __version__, "relay_up": False, "relay_state": "cloned", "channel": cfg.get("channel"),
                        "identity_ok": True, "clone": {"src": seen.get("src")}} if cmd == "status"
                       else {"ok": False, "error": "cloned", "why": TEXT[1]})
                w.write((json.dumps(res) + "\n").encode())
                await w.drain()
        w.close()

    sock = st.sock_path
    await claim_control_sock(sock, st.log)
    old = os.umask(0o077)
    try:
        server = await asyncio.start_unix_server(on_ctl, path=str(sock))
    finally:
        os.umask(old)
    os.chmod(sock, 0o600)
    mine = os.lstat(sock).st_ino
    st.log("serve_start", channel=cfg.get("channel"), status="cloned")
    st.log("clone_refused", kind=seen.get("src"))
    print(f"agentj serve {__version__} · {TEXT[0]} / {TEXT[1]}", flush=True)
    try:
        await report_loop(st, stopping, st.signing_key(), cfg, seatcert.SeatCert(st, cfg.get("relay") or "").cert)
    finally:
        server.close()
        with contextlib.suppress(OSError):
            if os.lstat(sock).st_ino == mine:   # never another serve's socket (security F3)
                sock.unlink()


def new_host(st) -> dict:
    """`agentj pair --new-host` on a copy: the copied state is moved whole into `<root>/copied-<stamp>` (nothing is deleted)
    and this computer gets a new host identity; pairing, seat and approvals then follow the ordinary first-run flow.
    The copied keys never leave the state root, which the Agent's fence hides, not even half-way (security r2 N1): a
    failure rolls back inside the root, a kill leaves the copy in the archive."""
    if check(st, record_missing=False)["state"] != "cloned":
        raise NotCloned(TEXT[1])
    import shutil
    from .state import DEFAULT_RELAY, DEFAULT_WEB, State
    old = st.config()
    archive = st.root / f"{ARCHIVE}{time.strftime('%Y%m%dT%H%M%S')}"
    before = set(os.listdir(st.root))
    archive.mkdir(mode=0o700)
    moved: list[str] = []
    try:
        for p in list(st.root.iterdir()):
            if p != archive:
                os.replace(p, archive / p.name)
                moved.append(p.name)
        fresh = State(st.root)
        cfg = fresh.init(relay=old.get("relay") or DEFAULT_RELAY, web=old.get("web") or DEFAULT_WEB)
        if "isolation_default" in old and cfg.get("isolation_default") != old["isolation_default"]:
            cfg["isolation_default"] = old["isolation_default"]      # same computer, same isolation choice
            from .state import _write_private
            _write_private(fresh.config_path, json.dumps(cfg, indent=1).encode())
        record(fresh, "new_host")
    except BaseException:
        for p in list(st.root.iterdir()):
            # only what the failed init just made: a name that is new, or one whose original already sits in the archive;
            # an original not moved yet is never touched (security r3 N5)
            if p != archive and (p.name not in before or p.name in moved) and not os.path.ismount(p):
                if p.is_dir() and not p.is_symlink():
                    shutil.rmtree(p, ignore_errors=True)
                else:
                    with contextlib.suppress(OSError):
                        p.unlink()
        for name in moved:
            os.replace(archive / name, st.root / name)
        with contextlib.suppress(OSError):
            archive.rmdir()
        raise
    fresh.log("clone_new_host", channel=cfg["channel"])
    return {"archive": str(archive), "channel": cfg["channel"]}
