"""Owner-signed phone upgrades; detached from the service being replaced."""
import contextlib
import json
import os
import subprocess
import sys
import time
import uuid
from . import update

RESULT = "phone-update-result.json"
LOCK = "phone-update-running.json"
CRASH_GAP = 300     # s, install to crash: one self-check at most (update.HEALTH_TIMEOUT)

def launch(st):
    return launch_target(st, None)


def launch_target(st, target, job=None):
    if update.market_managed():
        return False
    from . import auto_update, service_recovery
    worker = auto_update.snapshot_worker(st, "phone-lib", "agentj.phone_update", **({"target": target, "job": job} if target else {}))
    service_recovery.launch_job(st, [sys.executable, str(worker)], "update")

LEASE = 1800


def _lease_state(st):
    """Numbered instances share the installed package and its upgrade lease."""
    from . import instance
    from .state import State
    number = instance.current()
    if number > 1 and st.root.resolve() == instance.state_root(number).resolve():
        return State(instance.state_root(1))
    return st


def _unexpired(state):
    try:
        return time.time() - json.loads((state.root / LOCK).read_text())["at"] < LEASE
    except (OSError, ValueError, KeyError, TypeError):
        return False


def busy(st):
    lease = _lease_state(st)
    return _unexpired(lease) or (st.root != lease.root and _unexpired(st))


def lease_end(st):
    """When the reserved lease runs out on the monotonic clock."""
    try:
        at = json.loads((_lease_state(st).root / LOCK).read_text())["at"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not isinstance(at, (int, float)):
        return None
    return time.monotonic() + (at + LEASE - time.time())


def reserve(st, *, holder=None):
    lease = _lease_state(st)
    lease.root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with lease.file_lock("phone-update-lease"):
        if busy(st):
            return False
        row = {"at": time.time(), **({"holder": holder} if holder else {})}
        lease.write_private(lease.root / LOCK, json.dumps(row).encode())
        return True


def holds(st, holder):
    try:
        row = json.loads((_lease_state(st).root / LOCK).read_text())
        return row.get("holder") == holder and time.time() - row["at"] < LEASE
    except (OSError, ValueError, AttributeError, KeyError, TypeError):
        return False


def release(st, *, holder=None):
    lease = _lease_state(st)
    if not lease.root.is_dir():
        return
    with lease.file_lock("phone-update-lease"):
        path = lease.root / LOCK
        try:
            row = json.loads(path.read_text())
        except (OSError, ValueError):
            return
        if isinstance(row, dict) and row.get("holder") == holder:
            path.unlink(missing_ok=True)

def take(st):
    p = st.root / RESULT
    try:
        rec = json.loads(p.read_text())
    except (OSError, ValueError):
        return None
    # Only the newly installed service may consume successful completion.
    from . import __version__
    if rec.get("reason") in ("upgraded", "doctor_failed") and rec.get("to") != __version__:
        return None
    why = str(rec.get("reason"))
    was = rec if why in ("phone_update_crashed", "service_restart_failed") else {}
    if rec == {"result": "failed", "reason": why} and why.isidentifier() and why[0].isupper():     # 0.30.22
        from . import upgrade_diag
        last = upgrade_diag.read(st)
        if last and last["result"] == "ok" and 0 <= p.stat().st_mtime - last["at"] <= CRASH_GAP:
            was = last
    p.unlink()
    if was.get("to") == __version__ != was.get("from"):     # the new version runs
        rec.update(was, result="ok", reason="upgraded")
    if 'uv_repair_doctor' in rec:
        from . import auto_update
        rec['uv_auto_retry'] = auto_update.uv_retry_scheduled(st, rec)
    return rec

def text(rec, lang="zh", web="older", machine=None):
    if rec.get("reason") == "market_managed":
        return update.market_text(lang)
    if rec.get("reason") in ("upgraded", "doctor_failed"):
        return update.completion_text(rec, rec.get("counts"), lang, rec.get("checks"), web, machine)
    if rec.get("reason") == "already_current":
        from . import humane
        return humane.say("update.current", lang, to=rec["to"])
    from . import upgrade_diag
    en = lang == "en"
    reason = rec.get("reason")
    guide = upgrade_diag.UPGRADE_REPAIR_GUIDE
    if reason == "read_only":
        return (f"The host program directory is read-only. Follow the [host upgrade repair guide]({guide}) to keep your pairings."
                if en else f"主机程序目录只读。请按[升级修复步骤]({guide})处理，现有配对可以保留。")
    if reason == "launch_failed":
        # vr-update-air-fnf-1209: say what was missing and at which step; the cause's own text is in host.log
        prog = rec.get("missing_program") if rec.get("missing_program") in upgrade_diag.MISSING_PROGRAMS else None
        if prog:
            status = (f"The host could not find the program the upgrade needs ({prog}); the background upgrade job did not start."
                      if en else f"主机找不到升级要用的程序 {prog}，后台升级任务没有启动。")
        elif rec.get("exception_type") == "FileNotFoundError":
            status = ("The host could not find a file or tool needed to start the upgrade." if en else
                      "主机找不到启动升级所需的文件或工具。")
        else:
            status = "The host could not start the background upgrade job." if en else "主机未能启动后台升级任务。"
        step = {"check": ("checking for the new version", "查新版本"),
                "service": ("starting the background job", "启动后台任务")}.get(rec.get("failure_stage"))
        if step:
            status += f" Failed step: {step[0]}." if en else f"出错的步骤：{step[1]}。"
        if prog == "uv":
            fix = upgrade_diag.UV_MISSING_GUIDE
            return status + (f" Next: ask your Agent to put the upgrade uv in place as [this guide]({fix}) describes, then "
                             f"upgrade again. Your settings and pairings stay as they are." if en else
                             f"下一步：请你的 Agent 按[这份说明]({fix})放好升级用的 uv，然后再升级一次。设置和配对都不受影响。")
        # a fenced Agent cannot read host.log: the original error is for the owner's terminal / support
        return status + (f" Next: follow the [host upgrade repair guide]({guide}); the original error is in host.log "
                         f"(update_launch_failed) on this host." if en else
                         f"下一步：按[升级修复步骤]({guide})处理；原因原文记在这台主机 host.log 的 update_launch_failed 记录里。")
    if reason == "receipt_timeout":
        return (f"The host has not confirmed the upgrade result. Try /update again in a moment. If the problem continues, see the [host upgrade repair guide]({guide})."
                if en else f"主机尚未确认升级结果。请稍后再发 /update。若仍失败，请[查看升级修复步骤]({guide})。")
    if rec.get("tell_owner") or upgrade_diag.resolution_failed(rec):
        return upgrade_diag.owner_sentence(rec, _rep_of(rec), lang)
    # Receipt fields may come from an older updater. Only fixed vocabulary crosses into owner-visible text.
    if reason == "estop":
        return ("Upgrade paused. Turn off Emergency stop on your paired remote, then open Settings → Update." if en else
                "升级已暂停。请在配对遥控器上解除急停，再从设置打开升级。")
    if reason == "unknown":
        why = "could not check the latest version (network unavailable or the release site unreachable)" if en else "暂时查不到新版（网络不通或发布站连不上）"
    elif reason == "download_failed":
        why = upgrade_diag.download_failure_words(rec, lang)
    elif reason == "installer_missing" and upgrade_diag.missing_program_words(rec, lang):
        why = upgrade_diag.missing_program_words(rec, lang)
    else:
        why = upgrade_diag.REASON_WORDS.get(reason, ("升级过程遇到问题", "the upgrade could not finish"))[en]
    import re
    err = rec.get("error")
    if reason != "download_failed" and isinstance(err, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,48}", err):
        why += f" ({err})" if en else f"（{err}）"
    if rec.get("installed") and reason == "service_restart_failed":
        why += (f"; {rec['installed']} is installed, the old version is still running" if en else
                f"；{rec['installed']} 已装好，仍在运行旧版本")
    if upgrade_diag.repair_action(rec) == "upgrade_guide":
        return (f"Upgrade failed: {why}. Follow the [host upgrade repair guide]({guide})." if en else
                f"升级未完成：{why}。请[查看升级修复步骤]({guide})。")
    return (f"Upgrade failed: {why}. Use Repair connection below, or Settings → Emergency repair. If the host is offline, wake that computer first." if en else
            f"升级未完成：{why}。使用下方「修复连接」，或前往设置中的「紧急修复」。主机离线时，请先唤醒 Agent J 主机。")


def receipt(rec, lang="zh", web="older", machine=None):
    from . import slash, upgrade_diag
    kind = "info" if rec.get("reason") == "already_current" else "ok" if rec.get("result") == "ok" else "error"
    return slash.Result(text(rec, lang, web, machine), kind, repair=upgrade_diag.repair_action(rec))

def _rep_of(rec):
    import re
    s = str(rec.get("support") or "")
    m = re.search(r"st_[A-Za-z0-9_-]{22}", s)
    if m:
        return {"status": "already" if s.startswith("already sent") else "sent",
                "thread": m.group(0), "metadata_only": s.endswith(" metadata only")}
    return {"status": "off" if s.startswith("off") else "not_sent" if s else "unknown"}


def _lang(st):
    try:
        from . import preferences
        return "en" if preferences.get(preferences.effective(st), "appearance.language", "zh") == "en" else "zh"
    except Exception:  # noqa: BLE001
        return "zh"


def _restart(rec, quiet, job=None):
    """Hand the restart to the freshly installed CLI (`service install --deferred`): its recovery worker waits for an idle
    serve, restarts the service and reads the live version back. → None, or the real failure reason."""
    from . import service
    argv = update.new_argv(update.install_kind())
    try:
        args = ["service", "install", "--deferred", rec["to"]]
        if job:
            args += ["--peer-upgrade-job", job]
        r = quiet(argv + args, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as e:
        return {"reason": "service_restart_failed", "service_error": type(e).__name__}
    if r.returncode == service.NO_MANAGER_EXIT:
        return {"reason": "service_restart_failed", **update.no_manager(r.stderr or "")}
    if r.returncode:
        from .upgrade_diag import tail
        return {"reason": "service_restart_failed", "stderr_tail": tail(r.stderr or "")}
    return None


def outcome_path(st, job):
    import re
    if not isinstance(job, str) or not re.fullmatch(r"[0-9a-f]{32}", job):
        raise ValueError("invalid upgrade job")
    return st.root / "upgrade-cache" / "peer-results" / (job + ".json")


def record_outcome(st, job, target, outcome):
    path = outcome_path(st, job)
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        st.write_private(path, json.dumps({"job": job, "target": target, "outcome": outcome}).encode())
    except OSError:
        return  # the receiver can only report unconfirmed if the durable outcome is unavailable
    for old in path.parent.glob("*.json"):
        with contextlib.suppress(OSError):
            if old.stat().st_mtime < time.time() - 86400:
                old.unlink()


def read_outcome(st, job, target):
    try:
        item = json.loads(outcome_path(st, job).read_bytes())
        if item.get("job") == job and item.get("target") == target and item.get("outcome") in ("restarted", "failed"):
            return item["outcome"]
    except (OSError, ValueError, AttributeError):
        pass
    return None


def run(st, apply_fn=None, restart_fn=None, *, target=None, job=None):
    if update.market_managed():
        return update.market_result()
    from . import controls, doctor, upgrade_diag

    def not_paused():
        return not controls.estop_state(st).get("on")
    def quiet(argv, **kw):
        kw.pop("capture_output", None)
        return subprocess.run(argv, **{**kw, "stdout": subprocess.PIPE, "stderr": subprocess.PIPE,
                                      "text": True, "timeout": min(kw.get("timeout", 900), 900)})   # 0334: a retry's share
    rec, installed = None, False
    job_outcome = "failed"

    def fail(row):
        st.write_private(st.root / RESULT, json.dumps(row).encode())
        if installed:
            upgrade_diag.remember(st, {**row, "step": "service"})     # apply recorded a success
    try:
        try:
            if not not_paused():
                rec = {"result": "refused", "reason": "estop"}
            else:
                kw = {"lease_end": lease_end(st), "start_allowed": not_paused} if apply_fn is None else {}
                if target is not None:
                    kw["target"] = target
                rec = (apply_fn or update.apply)(st, svc_on=False, run=quiet, **kw)
        except Exception as e:  # noqa: BLE001 — the apply itself broke: its step stays unknown, the type is the reason
            rec = {"result": "failed", "reason": "apply_crashed", "error": type(e).__name__}
        installed = rec.get("reason") in ("upgraded", "doctor_failed")
        if installed:
            try:
                rows = doctor.run(st)
                rec["counts"] = update.doctor_counts(rows)
                rec["checks"] = [{"id": r.get("id"), "status": r.get("status"), **({"session_disconnected": True} if r.get("session_disconnected") is True else {}), **({"summary": "no verified main Agent launch"} if update.benign_waiting(r) else {})} for r in rows]
            except Exception as e:  # noqa: BLE001
                st.log("phone_update_doctor", status="failed", reason=type(e).__name__)
        if rec.get("result") != "ok" and rec.get("reason") != "estop" and (rec.get("step") or rec.get("reason") == "not_owner"):   # #475: not_owner → fix sentence
            with contextlib.suppress(Exception):
                upgrade_diag.after_failure(st, rec, lang=_lang(st))
        st.write_private(st.root / RESULT, json.dumps(rec).encode())
        # The durable result, not the generic marker, owns this phone request.
        (st.root / update.UPGRADED).unlink(missing_ok=True)
        if installed:
            failed = None
            if restart_fn:
                restart_fn()
            else:
                verified = rec.get("result") == "ok" and rec.get("reason") == "upgraded" and rec.get("to") == target
                failed = _restart(rec, quiet, job) if job and verified else _restart(rec, quiet)
            if failed:
                # The new package is on disk but the old service keeps running: say so (never 「升级成功」, never a bare type).
                rec = {**rec, **failed, "result": "failed", "installed": rec.get("to"), "exit": 1}
                st.log("phone_update_restart", status="failed", reason=failed["reason"])
                fail(rec)
            elif rec.get("result") == "ok" and rec.get("reason") == "upgraded" and rec.get("to") == target:
                job_outcome = None  # the deferred recovery job writes the final live-process readback
    except Exception as e:  # noqa: BLE001
        fail({**(rec or {}), "result": "failed", "reason": "phone_update_crashed", "error": type(e).__name__})
    finally:
        if job and job_outcome:
            record_outcome(st, job, target, job_outcome)
        release(st)
        from . import service_recovery
        service_recovery.cleanup_job(st)

if __name__ == "__main__":
    from .state import State
    run(State())
