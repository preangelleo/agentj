"""0311 st_Rg9r: 把工作文件夹改成默认并重启 (signed cmd_run + Face ID)."""
import contextlib, hashlib, json, os, stat, time
from pathlib import Path

NAME = "work_root_default"
DEFAULT = "~/coding"   # the product's default work folder (main_identity._BLOCK_CMDS, agentj init)
RECEIPT = "work-root-fix-receipt.json"
PHONE = ("设置 → 紧急修复 →「Agent J 主机上的命令」→「把工作文件夹改成默认并重启」",
         "Settings → Emergency repair → Commands on the Agent J host → 「Use the default work folder & restart」")
NOTICE_EVERY = 600.0


def is_shared(cfg) -> bool:
    return bool(cfg) and cfg.get("session_mode") == "shared" and not cfg.get("_workflow_ceo") and \
        cfg.get("kind") not in ("kimi", "qwen", "dsh", "core")


def block(st, cfg=None) -> str | None:
    from . import main_identity
    cfg = cfg if cfg is not None else st.agent_config()
    if not cfg or is_shared(cfg) or cfg.get("_workflow_ceo"):
        return None
    try:
        why = main_identity.launch_block(cfg, st)
    except Exception:  # noqa: BLE001
        return None
    return why if isinstance(why, str) and why.startswith("root_") else None


def offered(st, cfg=None) -> bool:
    return block(st, cfg) is not None


def target() -> Path:
    return Path(DEFAULT).expanduser()


def _audit(st, device, result, why=None, extra=None, *, sig=None):
    from . import controls
    controls.log(st, action="cmd_run", device=device, result=result, obj={"cmd": NAME},
                 **({"sig": sig.get("sig"), "n": sig.get("n"), "ts": sig.get("ts")} if sig else {}),
                 extra={"cmd": NAME, **({"why": why} if why else {}), **(extra or {})})


def _pre_record(st, device, sig, why) -> bool:
    from . import approvals, controls, wire
    digest = controls.object_digest("cmd_run", {"cmd": NAME})
    try:
        approvals.record(st, rid=sig["rid"], agent="phone", tool="cmd_run",
                         input_sha256=hashlib.sha256(f"{NAME}:{why}->default".encode()).hexdigest(), shown_sha256=digest,
                         decision="allow", reason="device", device=device, sign_pub=st.sign_key(device),
                         sig=wire.unb64u(sig["sig"]), control={"n": sig["n"], "sig_ts": sig["ts"], "object_sha256": digest})
        return True
    except Exception as e:  # noqa: BLE001
        with contextlib.suppress(Exception):
            st.log("cmd_run_audit_failed", device=device, cmd=NAME, err=type(e).__name__[:40])
        return False


def _folder(st, cfg) -> str | None:
    folder = target()
    if folder.is_symlink():
        raise FileExistsError("link")
    folder.mkdir(mode=0o755, exist_ok=True)
    if not stat.S_ISDIR(os.lstat(folder).st_mode):
        raise FileExistsError("link")
    if not os.access(folder, os.R_OK | os.W_OK | os.X_OK):
        raise PermissionError("access")
    from . import main_identity
    return main_identity.launch_block({**cfg, "working_root": DEFAULT, "dir": DEFAULT}, st)


async def apply(h, device: str, sig: dict, *, status=None) -> dict:
    from . import preferences, service
    import asyncio
    st = h.st
    cfg = st.agent_config()
    why = await asyncio.to_thread(block, st, cfg)
    if not _pre_record(st, device, sig, why or "none"):
        _audit(st, device, "refused:audit_failed", why, sig=sig)
        return {"code": 1, "why": "audit_failed", "restart": "none"}
    if why is None:
        _audit(st, device, "refused:not_needed", sig=sig)
        return {"code": 2, "why": "not_needed", "restart": "none"}
    try:
        after = await asyncio.to_thread(_folder, st, cfg)
    except OSError as e:
        _audit(st, device, "failed:mkdir", why, {"err": type(e).__name__[:40]}, sig=sig)
        return {"code": 1, "why": "default_unusable", "restart": "none"}
    if after is not None:
        _audit(st, device, "refused:default_unusable", why, {"after": after}, sig=sig)
        return {"code": 2, "why": "default_unusable", "restart": "none"}

    async def build():
        text = await asyncio.to_thread(lambda: preferences.read()[0])
        return preferences.edit(text, "agent.working_root", DEFAULT)
    try:
        res = await h.apply_preferences(build=build)
    except Exception as e:  # noqa: BLE001
        res = {"ok": False, "error": type(e).__name__}
    if not res.get("ok"):
        _audit(st, device, "failed:write", why, sig=sig)
        return {"code": 1, "why": "write_failed", "restart": "none"}
    try:
        svc = (status or service.status)()
        live = bool(svc.get("installed")) and svc.get("active") == "active"
    except Exception:  # noqa: BLE001
        live = False
    receipt = {"at": int(time.time()), "device": device, "before": why, "rid": sig["rid"], "pid": os.getpid(),
               "restart": "requested" if live else "manual"}
    st.write_private(st.root / RECEIPT, json.dumps(receipt).encode())
    _audit(st, device, "ok", why, {"restart": receipt["restart"]}, sig=sig)
    return {"code": 0, "restart": receipt["restart"], "before": why}


def restart_now(st, device: str, res: dict, *, restart=None) -> None:
    from . import service
    if res.get("restart") != "requested":
        return
    try:
        (restart or service.restart)()
    except Exception as e:  # noqa: BLE001
        res["restart"] = "failed"
        with contextlib.suppress(Exception):
            d = json.loads((st.root / RECEIPT).read_text())
            d["restart"] = "failed"
            st.write_private(st.root / RECEIPT, json.dumps(d).encode())
        _audit(st, device, "restart_failed:" + type(e).__name__[:40])


TEXT = {
    "zh": {"offer": "一键修复：把工作文件夹改成默认的 {d}（没有就新建，里面原有的文件不动），然后重启 Agent J；之后 AI 能读写这个文件夹里的全部文件。只改这一项设置，隔离等其它设置不变；要用 Face ID 确认。",
           "ok": "工作文件夹已改成 {d}，Agent J 已重启。从手机发一句话试试。",
           "manual": "工作文件夹已改成 {d}，但 Agent J 没能自己重启：在 Agent J 主机上运行 `agentj service restart` 后生效。",
           "still": "工作文件夹改过了，但 AI 仍然不能启动：{why}",
           "not_needed": "工作文件夹现在没有问题，没有改动。",
           "default_unusable": "没有改：默认的工作文件夹 {d} 用不了（它是一个文件、一个链接、没有读写权限，或在 Agent J 自己的数据目录里）。请在 Agent J 主机上自己选一个文件夹。",
           "failed": "没有改成：写入设置失败。请在 Agent J 主机上运行 `agentj doctor` 查看。"},
    "en": {"offer": "One-tap fix: use the default work folder {d} (created if missing; files already in it are left alone), then restart Agent J; the AI can then read and write every file in that folder. Only this setting changes; isolation and the rest stay as they are. Confirm with Face ID.",
           "ok": "The work folder is now {d} and Agent J restarted. Send a message from your phone to try it.",
           "manual": "The work folder is now {d}, but Agent J could not restart itself: run `agentj service restart` on the Agent J host for it to take effect.",
           "still": "The work folder was changed, but the AI still cannot start: {why}",
           "not_needed": "The work folder is fine now; nothing was changed.",
           "default_unusable": "Nothing changed: the default work folder {d} cannot be used (it is a file, a link, not readable and writable, or inside Agent J's own data folder). Choose a folder yourself on the Agent J host.",
           "failed": "Nothing changed: the setting could not be written. Run `agentj doctor` on the Agent J host."},
}


def text(lang, key, **kw) -> str:
    return TEXT["en" if lang == "en" else "zh"][key].format(d=DEFAULT, **kw)


def refusal_text(res: dict, lang: str) -> str | None:
    why = {"write_failed": "failed", "audit_failed": "failed"}.get(res.get("why"), res.get("why"))
    return text(lang, why) if why in ("not_needed", "default_unusable", "failed") else None


def offer_notice(h, why: str) -> None:
    now = time.monotonic()
    last = h.__dict__.get("_work_root_offer")
    if last and last[0] == why and now - last[1] < NOTICE_EVERY:
        return
    h._work_root_offer = (why, now)
    h.__dict__.pop("_cmdrun_available", None)
    notice = getattr(h, "local_notice", None)
    if callable(notice):
        notice(text(getattr(h, "lang", "zh"), "offer"), card={"fix": NAME})


def deliver(host) -> bool:
    p = host.st.root / RECEIPT
    try:
        pending = json.loads(p.read_text())
    except FileNotFoundError:
        return False
    except (OSError, ValueError, UnicodeDecodeError):
        pending = None
    if isinstance(pending, dict) and pending.get("restart") == "requested" and pending.get("pid") == os.getpid():
        return False
    with contextlib.suppress(OSError):
        p.unlink()
    rec = pending if isinstance(pending, dict) else {}
    lang = getattr(host, "lang", "zh")
    from . import main_identity
    cfg = host.st.agent_config() or {}
    now = main_identity.launch_block(cfg, host.st) if cfg else None
    if now:
        msg, result = text(lang, "still", why=main_identity.block_notice(now, cfg.get("kind", "claude"), lang)), "receipt:still_" + now
    elif rec.get("restart") in ("manual", "failed"):
        msg, result = text(lang, "manual"), "receipt:manual"
    else:
        msg, result = text(lang, "ok"), "receipt:ok"
    _audit(host.st, rec.get("device") if isinstance(rec.get("device"), str) else None, result)
    host.agent_notice(msg)
    return True
