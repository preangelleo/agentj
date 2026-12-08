"""Owner-configured failover of a fenced main conversation.

A switch and a task delivery are separate transactions. Only a host-observed
non-acceptance can send the original task again. Unknown effects stay parked.
"""
from __future__ import annotations

import asyncio
import fcntl
import hashlib
import json
import os
import stat
import time
from types import SimpleNamespace

from cryptography.exceptions import InvalidSignature

from . import accounts, compose, controls, diskq, privacy, provenance, task_resume, wire

RULE = "harness-failover-rule.json"
JOURNAL = "harness-failover.json"
STOP = "harness-failover-stop"
KINDS = ("claude", "codex")
TARGETS = KINDS
AGE = 900
RETURN_AGE = 8 * 86400
DOMAIN = b"agentj:failover:v1\x00"


def rule(value):
    if not isinstance(value, dict) or not value:
        return None
    checks = {
        "quota": lambda v: type(v) is bool,
        "errors": lambda v: type(v) is int and 2 <= v <= 20,
        "timeout_minutes": lambda v: type(v) is int and 1 <= v <= 60,
        "return_on_reset": lambda v: type(v) is bool,
    }
    for kind in KINDS:
        checks[kind + "_backup"] = lambda v: isinstance(v, str) and bool(accounts.ID_RE.fullmatch(v))
        checks[kind + "_to"] = lambda v, k=kind: isinstance(v, str) and v in TARGETS and v != k
    if any(k not in checks or not checks[k](v) for k, v in value.items()):
        return None
    if not any(value.get(k) for k in ("quota", "errors", "timeout_minutes")):
        return None
    if not any(value.get(k + suffix) for k in KINDS for suffix in ("_backup", "_to")):
        return None
    if value.get("return_on_reset") and not value.get("quota"):
        return None
    return dict(value)


def read(st, name):
    try:
        p = st.root / name
        fd = os.open(p, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as f:
            s = os.fstat(f.fileno())
            if s.st_uid != os.getuid() or not stat.S_ISREG(s.st_mode) or s.st_mode & 0o077 or s.st_size > 65536:
                return {}
            value = json.loads(f.read(65537))
            return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _payload(data):
    return DOMAIN + json.dumps(data, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode()


def save(st, plan):
    data = _payload(plan)
    path = st.root / JOURNAL
    diskq.write(path, json.dumps({"plan": plan, "seal": wire.b64u(st.signing_key().sign(data))},
                                 ensure_ascii=True).encode())
    dfd = os.open(st.root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)


def load(st):
    try:
        row = read(st, JOURNAL)
        plan = row["plan"]
        st.signing_key().public_key().verify(wire.unb64u(row["seal"]), _payload(plan))
        return plan if isinstance(plan, dict) else {}
    except (InvalidSignature, KeyError, OSError, TypeError, ValueError):
        return {}


def revision(st):
    result = []
    for path in (st.estop_path, st.root / STOP):
        try:
            s = path.stat()
            result.append([s.st_dev, s.st_ino, s.st_mtime_ns])
        except FileNotFoundError:
            result.append([])
        except OSError:
            return None
    return result


def active_account(st, kind):
    return (accounts.load(st.root)["harness"].get(kind) or {}).get("active")


def auth_stamp(st, kind):
    row = accounts.load(st.root)["harness"].get(kind) or {}
    return [row.get("active"), row.get("switched")]


def eligible_cfg(cfg):
    return (isinstance(cfg, dict) and cfg.get("session_mode", "independent") == "independent"
            and cfg.get("fence") is True and cfg.get("docker") is not True)


def workspace(st):
    cfg = st.agent_config()
    value = task_resume.workspace(SimpleNamespace(agent_cfg=cfg)) if eligible_cfg(cfg) else None
    return value + [cfg.get("approvals"), cfg.get("follow_harness")] if value else None


def still_enabled(st, plan):
    return (rule(read(st, RULE)) == plan.get("rule") and plan.get("stop") is not None
            and revision(st) == plan["stop"] and not controls.estop_state(st).get("on")
            and workspace(st) == plan.get("workspace") and plan.get("workspace") is not None)


def receipt_live(rec):
    from .switch_harness import LIVE
    return rec.get("status") in LIVE and time.time() - rec["at"] < AGE


def job_plan(st, job):
    if not job:
        return None
    plan = load(st)
    if plan.get("job") == job and plan.get("phase") == "switch" and 0 <= time.time() - plan["at"] < AGE:
        return plan
    return None


def controls_request(host, req, trusted):
    if not trusted or set(req) != {"cmd", "rule"}:
        return {"ok": False, "error": "owner_terminal_required"}
    wanted = req["rule"]
    if wanted is None:
        return {"ok": True, "rule": rule(read(host.st, RULE))}
    value = rule(wanted) if wanted != {} else {}
    if value is None:
        return {"ok": False, "error": "bad_rule"}
    for kind in KINDS:
        ref = value.get(kind + "_backup")
        if ref and accounts.find(accounts.load(host.st.root), kind, ref) is None:
            return {"ok": False, "error": "backup_not_found"}
    host.st.write_private(host.st.root / RULE, json.dumps(value).encode())
    host.st.log("harness_failover_rule", result="enabled" if value else "disabled")
    return {"ok": True, "rule": value}


def add_arguments(parser):
    parser.add_argument("--quota", action="store_true", help="failover: switch on exhausted subscription quota")
    parser.add_argument("--errors", type=int, help="failover: threshold of consecutive failed owner turns (2–20)")
    parser.add_argument("--timeout-minutes", type=int, help="failover: minutes without native activity (1–60)")
    parser.add_argument("--return-on-reset", action="store_true", help="failover: return after verified quota reset and idle")
    parser.add_argument("--off", action="store_true", help="failover: disable automatic switching")
    for kind in KINDS:
        parser.add_argument("--" + kind + "-backup", metavar="SLOT", help="failover: ID from agentj account list --json")
        parser.add_argument("--" + kind + "-to", choices=tuple(k for k in TARGETS if k != kind),
                            help="failover: fallback harness when the selected account is unavailable")


def cli(st, args):
    from .names import ServeBusy, ctl_call
    keys = ("quota", "errors", "timeout_minutes", "return_on_reset", "claude_backup", "claude_to",
            "codex_backup", "codex_to")
    value = {k: getattr(args, k) for k in keys if getattr(args, k) is not None and getattr(args, k) is not False}
    if args.off and value:
        return _print({"ok": False, "error": "bad_rule"})
    try:
        result = ctl_call(st, {"cmd": "harness_failover_config", "rule": {} if args.off else value or None}, 10)
    except ServeBusy:
        result = None
    return _print(result or {"ok": False, "error": "not_running"})


def _print(result):
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result.get("ok") else 1


def silent_for(facts, minutes):
    return (bool(minutes) and type(facts.get("idle_s")) is int and facts["idle_s"] >= minutes * 60
            and facts.get("children") == 0 and not facts.get("desktop"))


def _secret_index(directory):
    from .peer_guard import SecretIndex
    index = SecretIndex.build(workdir=directory, fragment_size=8)
    index.require_complete()
    return index


def _safe_task(task, words, progress, directory):
    try:
        index = _secret_index(directory)
    except (OSError, ValueError):
        return {**task, "owner": "", "progress": "", "unsent": False, "next": "verify"}
    def clean(text, limit):
        safe, _ = index.redact(privacy.redact(text, paths=True))
        return safe[:limit]
    unsent = task["unsent"] and not index.hits(words)
    return {**task, "owner": clean(words, 8000), "progress": clean(progress, 4000),
            "unsent": unsent, "next": "resume" if unsent else "verify"}


def safe_steps(prompts, directory):
    if not prompts or any(len(words) > 8000 or privacy.redact(words) != words for words in prompts):
        return False
    try:
        index = _secret_index(directory)
        return not any(index.hits(words) for words in prompts)
    except (OSError, ValueError):
        return False


def prompt(words, lang):
    if lang == "en":
        return ("[Agent J continuation] The previous harness did not execute this request. Perform the concrete next step "
                "now using your normal tools. Skip the introduction; keep all normal phone approvals.\n\nOriginal owner request:\n"
                + words)
    return ("〔Agent J 续做〕上一助手没有执行这条原任务。直接调用正常工具做下一步，跳过自报家门。"
            "发布、付款、删除照常走手机审批。\n\n主人原话\n" + words)


def _task(host, send, unsent):
    from . import upgrade_messages
    phone = getattr(send, "phone_binding", None)
    opening = getattr(send, "goal_plan_request", False) is True
    if (send is None or phone is None or not phone.revision or not phone.still_paired(host)
            or send.source != provenance.phone() or send.device != phone.device
            or getattr(send, "recovery_checkpoint", False)
            or upgrade_messages.reply_page_coordinates(host, send, opening=opening) is None):
        return None
    page = host.hist.get(send.turn)
    words = page["src"]["text"]
    # Keep the complete original words only when the handoff redaction would leave them intact.
    keep = (len(words) <= 8000 and privacy.redact(words) == words
            and not getattr(send, "goal_plan_asked", False) and not getattr(send, "goal_plan_created", False))
    return {"page": page["id"], "ts": page["ts"], "epoch": host.hist.epoch,
            "goal_plan_request": opening,
            "sid": send.sid, "device": phone.device, "pair": phone.revision,
            "pub": wire.b64u(phone.pub), "sign": wire.b64u(phone.sign),
            "unsent": bool(unsent and keep), "digest": hashlib.sha256(words.encode()).hexdigest()}


def _page(host, task):
    if not host.hist.on or host.hist.epoch != task["epoch"] or getattr(host, "_unbinding_all", False):
        return None
    row = host.st.devices().get(task["device"]) or {}
    try:
        pub = wire.unb64u(task["pub"])
        sign = wire.unb64u(task["sign"])
    except (ValueError, TypeError):
        return None
    if (row.get("pair_revision") != task["pair"] or not host.st.is_allowed(pub)
            or host.st.sign_key(task["device"]) != sign):
        return None
    page = host.hist.get(task["page"])
    src = (page or {}).get("src") or {}
    if (not page or page["ts"] != task["ts"] or src.get("dev") != task["device"]
            or not isinstance(src.get("text"), str)
            or hashlib.sha256(src["text"].encode()).hexdigest() != task["digest"]
            or page.get("end") not in ("failed", "stopped")):
        return None
    if any(i > page["id"] and p["src"].get("source_role") == "owner"
           for i, p in host.hist.turns.items()):
        return None
    return page


class Desk:
    def __init__(self, host):
        self.host = host
        self.current = None
        self.pending = None
        self.fails = 0
        self.error_scope = None
        self.busy = False
        self.delivery = None
        self.last_manual_stop = 0.0

    def cancel(self):
        self.current = self.pending = None
        self.last_manual_stop = time.time()
        if rule(read(self.host.st, RULE)):
            try:
                self.host.st.write_private(self.host.st.root / STOP, b"stopped")
            except OSError:
                # The normal Stop must still reach the adapter. This running Desk
                # and the worker's readiness check also reject the stale plan in memory.
                self.host.st.log("harness_failover_stop", result="state_unavailable")

    def start(self, send):
        self.current = None
        host = self.host
        a = host.agent
        cfg = rule(read(host.st, RULE))
        runner = getattr(getattr(host, "goals", None), "steps", None)
        step = bool(cfg and cfg.get("quota") and getattr(send, "goal_step", None)
                    and runner and runner.queued is send)
        if (cfg and a and a.kind in KINDS and eligible_cfg(a.cfg) and a.owns_harness()
                and (cfg.get(a.kind + "_backup") or cfg.get(a.kind + "_to"))
                and (step or _task(host, send, False) is not None)):
            scope = (id(a), auth_stamp(host.st, a.kind), cfg)
            if self.error_scope != scope:
                self.error_scope, self.fails = scope, 0
            self.current = {
                "agent": a, "send": send, "rule": cfg, "step": step,
                "quota": None, "stop": revision(host.st), "at": time.time(),
            }

    def can_handoff_step(self, send):
        turn = self.current
        return bool(turn and turn["step"] and turn["send"] is send and turn["quota"]
                    and not turn["quota"].get("model") and getattr(send, "failover_rejected", False)
                    and turn["rule"] == rule(read(self.host.st, RULE))
                    and turn["stop"] == revision(self.host.st))

    def quota(self, agent, limit):
        if self.current and self.current["agent"] is agent and self.current["send"] is agent.cur_send:
            self.current["quota"] = limit

    def end(self, failed, halted):
        turn, self.current = self.current, None
        if self.delivery:
            plan, send = self.delivery
            if getattr(send, "failover_finished", False):
                self.host._bg(self._end_delivery(plan, send), "harness_failover_delivery")
        if not turn or self.pending or halted:
            return
        cfg, a = turn["rule"], turn["agent"]
        if not failed:
            self.fails = 0
            return
        quota = turn["quota"]
        if turn["step"]:
            if getattr(turn["send"], "goal_failover", None):
                self.pending = (turn, "quota", quota.get("at"))
            return
        self.fails += 1
        if cfg.get("quota") and quota and not quota.get("model"):
            self.pending = (turn, "quota", quota.get("at"))
        elif cfg.get("errors") and self.fails >= cfg["errors"]:
            self.pending = (turn, "errors", None)

    async def tick(self, facts=None):
        if self.busy:
            return False
        self.busy = True
        try:
            return await self._tick(facts or {})
        except (OSError, ValueError, accounts.AccountError):
            self.host.st.log("harness_failover", result="state_unavailable")
            return False
        finally:
            self.busy = False

    async def _tick(self, facts):
        from . import auto_update, switch_harness, upgrade_messages
        host, st = self.host, self.host.st
        saved = load(st)
        rec = switch_harness.read_receipt(st) or {}
        if saved and saved.get("job") == rec.get("job") and rec.get("status") not in switch_harness.LIVE:
            if saved.get("phase") == "claimed":
                await self._finish(saved, rec)
                return False
        if host.stopped() or host.stopping.is_set() or host.seat_refusal() or upgrade_messages.pending(st):
            self.pending = None
            return False
        if not rule(read(st, RULE)):
            self.current = self.pending = None
            return False
        if saved and saved.get("job") == rec.get("job"):
            if receipt_live(rec):
                return False
            if saved.get("phase") == "switch":
                await self._finish(saved, rec)
                return False
            if await self._return(saved, rec):
                return False
        turn = self.current
        waiting = bool(turn and not turn["step"] and self.pending is None and not auto_update._others_busy(host)
                and not receipt_live(rec)
                and not getattr(host, "_phone_say_admissions", 0) and rule(read(st, RULE)) == turn["rule"]
                and revision(st) == turn["stop"] and host.agent is turn["agent"]
                and self.error_scope == (id(host.agent), auth_stamp(st, host.agent.kind), turn["rule"])
                and host.agent.cur_send is turn["send"]
                and turn["rule"].get("timeout_minutes") and facts.get("idle_s") is not None
                and host.agent.status == "working" and host.agent.owns_harness() and host.agent.q.empty())
        if (waiting and silent_for(facts, turn["rule"]["timeout_minutes"])
                and time.monotonic() - getattr(host.agent, "event_at", time.monotonic()) >= turn["rule"]["timeout_minutes"] * 60
                and not getattr(host.agent, "open_items", ())):
            self.pending = (turn, "timeout", None)
            await host.agent.halt(clear_queue=False)
        if self.pending is None or auto_update._others_busy(host):
            return waiting
        a = host.agent
        turn, reason, reset = self.pending
        if (a is not turn["agent"] or not a.q.empty() or receipt_live(rec)
                or turn["send"].state == "cancelled" or revision(st) != turn["stop"]
                or self.error_scope != (id(a), auth_stamp(st, a.kind), turn["rule"])):
            self.pending = None
            return False
        if a.status not in ("idle", "down"):
            return reason == "timeout"
        self.pending = None
        self.fails = 0
        send, cfg = turn["send"], turn["rule"]
        step = getattr(send, "goal_failover", None) if turn["step"] else None
        task = None
        if step is None:
            task = _task(host, send, send.state == "pending" or getattr(send, "failover_rejected", False))
            page = _page(host, task) if task else None
            if page is None:
                return False
            task = await asyncio.to_thread(_safe_task, task, page["src"]["text"], page["reply"]["text"], a.cfg["dir"])
            if (host.agent is not a or revision(st) != turn["stop"] or self.last_manual_stop >= turn["at"]
                    or _page(host, task) is not page):
                return False
        else:
            runner = host.goals.steps
            prompts = runner.switch_prompts(a, step)
            if (not await asyncio.to_thread(safe_steps, prompts, a.cfg["dir"]) or host.agent is not a
                    or revision(st) != turn["stop"] or self.last_manual_stop >= turn["at"]
                    or runner.switch_prompts(a, step) != prompts):
                return False
        current = active_account(st, a.kind)
        account = cfg.get(a.kind + "_backup")
        if account == current or not current:
            account = None
        target = a.kind if account else cfg.get(a.kind + "_to")
        if target is None:
            return False
        from .switch_harness import disabled
        if target != a.kind and target in disabled(getattr(host, "preferences", None)):
            host.st.log("harness_failover", result="target_disabled")   # 0390: the owner turned that harness off
            return False
        plan = {"phase": "switch", "at": time.time(), "rule": cfg, "stop": revision(st),
                "workspace": workspace(st), "source": a.kind, "source_auth": auth_stamp(st, a.kind),
                "target": target, "target_auth": auth_stamp(st, target), "account": account,
                "reason": reason, "reset": reset, "task": task, "step": step,
                "other": cfg.get(a.kind + "_to") if account else None}
        if await self._launch(plan):
            host.quota_resume.drop("main", "failover")
        return reason == "timeout"

    async def _launch(self, plan):
        from . import switch_harness
        if not await diskq.aflush() or self.last_manual_stop >= plan["at"] or not still_enabled(self.host.st, plan):
            return False
        result = await asyncio.to_thread(switch_harness.host_job, self.host.st,
                    {"kind": "switch", "target": plan["target"], "force": True}, auto=plan)
        if not result.get("ok"):
            self.host.st.log("harness_failover", result="launch_refused")
        return result.get("ok") is True

    async def _finish(self, plan, rec):
        host = self.host
        from . import auto_update
        if rec.get("status") == "ok" and host.agent and host.agent.status not in ("idle", "down"):
            return
        if plan.get("step") and (rec.get("status") == "ok" or plan["phase"] == "claimed"):
            await self._finish_step(plan)
            return
        if plan["phase"] == "claimed":
            if self.delivery is not None:
                _, send = self.delivery
                if send.state == "cancelled" and getattr(host.agent, "cur_send", None) is not send:
                    await self._end_delivery(plan, send)
                return
            task = plan["task"]
            page = host.hist.get(task["page"]) if host.hist.epoch == task["epoch"] else None
            if page and page["ts"] == task["ts"] and page["end"] == "open":
                from . import humane
                host.hist_update(page["id"], end="failed", text=humane.of(host, "say.restart_lost"), card={})
            if not self._was_notified(plan):
                self._notify(plan, "uncertain")
            await asyncio.to_thread(save, host.st, {**plan, "phase": "done"})
            return
        if rec.get("status") != "ok":
            if (plan.get("other") and rec.get("reason") in ("backup_unavailable", "backup_failed")
                    and active_account(host.st, plan["source"]) == plan["source_auth"][0]):
                other = plan["other"]
                next_plan = {**plan, "at": time.time(), "target": other, "account": None, "other": None,
                             "source_auth": auth_stamp(host.st, plan["source"]), "target_auth": auth_stamp(host.st, other)}
                if await self._launch(next_plan):
                    return
            self._notify(plan, "failed")
            await asyncio.to_thread(save, host.st, {**plan, "phase": "done"})
            return
        task = plan.get("task")
        page = (_page(host, task) if task and task["unsent"] and self._live(plan)
                and 0 <= time.time() - plan["at"] < AGE else None)
        if not page:
            self._notify(plan, "checkpoint" if task else "returned")
            await asyncio.to_thread(save, host.st, {**plan, "phase": "done"})
            return
        if auto_update._others_busy(host) or not host.agent.q.empty():
            return
        a = host.agent
        words = page["src"]["text"]
        if not (await asyncio.to_thread(_safe_task, task, words, "", a.cfg["dir"]))["unsent"]:
            self._notify(plan, "checkpoint")
            await asyncio.to_thread(save, host.st, {**plan, "phase": "done"})
            return
        claim = {**plan, "phase": "claimed"}
        await asyncio.to_thread(save, host.st, claim)
        if not self._live(plan) or host.agent is not a or _page(host, task) is not page or auto_update._others_busy(host):
            return
        old_send = host.sends.get(task["device"], task["sid"])
        if old_send is not None and old_send.state == "cancelled":
            return
        # This is the original accepted page and SID. The new adapter still performs all tool approvals.
        # No progress prose from the previous adapter is inserted into the owner-authorized request.
        from . import goal, goal_steps, slash
        goal_words = goal_steps.request_words(words, slash.parse(words)) if task.get("goal_plan_request") is True else None
        text = (goal.agent_words(goal_words, host.lang) + goal.start_note(goal_words, host.lang)
                if goal_words else prompt(words, host.lang))
        send = compose.Send(task["device"], task["sid"], task["page"], text=text, by="Agent J", source=provenance.phone())
        send.goal_plan_request = bool(goal_words)
        from . import approval_review
        send.approval_origin = approval_review.remember(host, page, send.source)
        remote = next((s for s in host.sessions.values() if s.device == send.device and host._paired_live(s)), None)
        send.phone_binding = getattr(remote, "login_phone", None)
        send.recovery_checkpoint = True
        send.failover_job = plan["job"]
        send.delivery_allowed = lambda: (host.agent is a and self._live(plan) and host.hist.get(task["page"]) is page
                                         and page["end"] == "open" and not self._newer_owner(task))

        async def completed():
            send.failover_finished = True

        send.completed = completed
        if not host.sends.add(send):
            return
        host.hist_update(task["page"], end="open", text="", card={})
        if goal_words:
            from . import upgrade_messages
            upgrade_messages.bind_reply_page(host, send, page, opening=True)
        self.delivery = (claim, send)
        a.submit(send)
        self._notify(plan, "queued")

    async def _finish_step(self, plan):
        from . import auto_update
        host = self.host
        if plan["phase"] == "claimed":
            self._notify(plan, "uncertain")
        elif not auto_update._others_busy(host) and host.agent and host.agent.q.empty():
            agent = host.agent
            checkpoint = {"workspace": plan["workspace"][:-2],
                          "transition": ["switch", plan["job"], plan["source"], plan["target"]]}

            runner = host.goals.steps
            prompts = runner.switch_prompts(agent, plan["step"])
            safe = await asyncio.to_thread(safe_steps, prompts, agent.cfg["dir"])
            if auto_update._others_busy(host) or not agent.q.empty():
                return

            def guard():
                return (host.agent is agent and self._live(plan) and task_resume.permits(host, checkpoint)
                        and 0 <= time.time() - plan["at"] < AGE
                        and not getattr(host, "_phone_say_admissions", 0))

            # Claim before enqueueing. A restart after the claim cannot issue another retry.
            await asyncio.to_thread(save, host.st, {**plan, "phase": "claimed"})
            resumed = (safe and runner.switch_prompts(agent, plan["step"]) == prompts
                       and runner.switch_resume(agent, plan["step"], guard))
            host.st.log("harness_failover_delivery", result="step_queued" if resumed else "step_held")
            self._notify(plan, "step_queued" if resumed else "step_checkpoint")
        else:
            return
        await asyncio.to_thread(save, host.st, {**plan, "phase": "done"})

    async def _end_delivery(self, plan, send):
        if self.delivery is None or self.delivery[1] is not send:
            return
        page = self.host.hist.get(send.turn)
        if page and page["end"] == "open":
            from . import humane
            self.host.hist_update(send.turn, end="failed", text=humane.of(self.host, "say.restart_lost"), card={})
        try:
            await asyncio.to_thread(save, self.host.st, {**plan, "phase": "done"})
        finally:
            self.delivery = None

    def _was_notified(self, plan):
        return any(p["src"].get("failover_job") == plan["job"] for p in self.host.hist.turns.values())

    def _newer_owner(self, task):
        return any(i > task["page"] and p["src"].get("source_role") == "owner" for i, p in self.host.hist.turns.items())

    def _live(self, plan):
        host = self.host
        task = plan.get("task")
        a = host.agent
        if (not a or a.kind != plan["target"] or not eligible_cfg(a.cfg) or not still_enabled(host.st, plan)
                or host.stopped() or host.stopping.is_set() or host.seat_refusal()
                or self.last_manual_stop >= plan["at"]):
            return False
        if task:
            row = host.st.devices().get(task["device"]) or {}
            if (row.get("pair_revision") != task["pair"] or not host.st.is_allowed(wire.unb64u(task["pub"]))
                    or host.st.sign_key(task["device"]) != wire.unb64u(task["sign"])):
                return False
        return (auth_stamp(host.st, a.kind) == plan.get("verified_auth", plan["target_auth"])
                and ("verified_cfg" not in plan or raw_digest(host.st) == plan["verified_cfg"]))

    async def _return(self, plan, rec):
        from . import auto_update
        host = self.host
        reset = plan.get("reset")
        if (rec.get("status") != "ok" or plan["reason"] != "quota" or not plan["rule"].get("return_on_reset")
                or type(reset) not in (int, float) or not reset + 30 <= time.time() <= plan["at"] + RETURN_AGE
                or auto_update.busy(host) or not self._live(plan)):
            return False
        old, kind = plan["source"], plan["target"]
        account = plan["source_auth"][0] if old == kind else None
        if old != kind and auth_stamp(host.st, old) != plan["source_auth"]:
            return False
        back = {**plan, "phase": "switch", "at": time.time(), "source": kind, "source_auth": auth_stamp(host.st, kind),
                "target": old, "target_auth": auth_stamp(host.st, old), "account": account,
                "other": None, "task": None, "step": None, "reason": "recovered", "reset": None}
        return await self._launch(back)

    def _notify(self, plan, outcome):
        h = self.host
        old, kind = (accounts.LABEL.get(k, k) for k in (plan["source"], plan["target"]))
        zh, en = {
            "quota": ("额度用完", "quota exhausted"),
            "errors": ("连续报错", "repeated errors"),
            "timeout": ("长时间没有响应", "no response within your limit"),
            "recovered": ("原助手恢复可用", "original assistant responds again"),
        }[plan["reason"]]
        if old == kind:
            if plan["reason"] == "recovered":
                kind += " 的原账号" if h.lang != "en" else " original account"
            else:
                kind += " 的备用账号" if h.lang != "en" else " backup account"
        suffix = {
            "queued": ("正在把原任务交给备用助手。", "Sending the original task to the backup."),
            "step_queued": ("备用助手将从当前步骤续做。", "The backup will continue from the current step."),
            "step_checkpoint": ("已保留计划。请核对当前步骤后再继续。", "Your plan is saved. Check the current step before continuing."),
            "checkpoint": ("已保留原任务交接。上一步结果未确认，请先核对原消息。", "The handoff is saved. Check the original task before repeating its uncertain last step."),
            "returned": ("继续使用原助手。", "Back on your original assistant."),
            "failed": ("备用助手没接上，请打开原任务查看。", "The backup could not take over. Check the original task."),
            "uncertain": ("上一次交接的送达结果未确认，请打开原任务查看。", "Delivery was unconfirmed. Check the original task."),
        }[outcome][h.lang == "en"]
        text = ((f"Automatic switch from {old} to {kind} ({en}). " if outcome != "failed" else f"Automatic switch to {kind} failed ({en}). ")
                if h.lang == "en" else
                (f"{zh}，已从 {old} 自动切到 {kind}。" if outcome != "failed" else f"{zh}，自动切到 {kind} 失败。"))
        if self._was_notified(plan):
            return
        src = {"k": "sys", "text": "", "failover_job": plan["job"]}
        task = plan.get("task")
        if task and (page := h.hist.get(task["page"])) and page["ts"] == task["ts"] and h.hist.epoch == task["epoch"]:
            excerpt = " ".join(task["owner"].split())[:80] or ("Original task" if h.lang == "en" else "原任务")
            src["quote"] = compose.quote_info(page, excerpt, h.lang)
        if plan.get("step"):
            from . import goal, upgrade_messages
            d = goal.load(h.st) or {}
            link = (d.get("opening") or {}).get("request_page")
            if d.get("id") == plan["step"][0] and isinstance(link, list) and len(link) == 4:
                turn, epoch, stamp, device = link
                page = h.hist.get(turn)
                if (page and h.hist.epoch == epoch and page["ts"] == stamp
                        and upgrade_messages.ordinary_phone_page(page, device, opening=True)):
                    src["quote"] = compose.quote_info(page, "Original plan" if h.lang == "en" else "原开工计划", h.lang)
        h.hist_add(src, text + suffix, "done", card={"switch": "failed" if outcome == "failed" else "switched"})
        h.push_notify("reply")


def allowed_request(host, *, child=None):
    from . import claude_children
    child = child or claude_children.request(host)
    bound = (type(child) is claude_children.Request and child.roster.agent.host is host
             and child.child is not None and type(child.launch) is claude_children.Launch)
    if bound and not child.live():
        return False
    send = child.launch.send if bound else getattr(getattr(host, "agent", None), "cur_send", None)
    if not getattr(send, "failover_job", None):
        return True
    delivery = getattr(getattr(host, "failover", None), "delivery", None)
    return ((not bound and provenance._paired_source() is not provenance._UNSET)
            or (delivery is not None and delivery[1] is send and send.delivery_allowed()))


def pending_quota(st):
    from . import switch_harness
    plan = load(st)
    rec = switch_harness.read_receipt(st) or {}
    return (plan and plan.get("job") == rec.get("job") and plan["reason"] == "quota"
            and plan["phase"] in ("switch", "claimed") and 0 <= time.time() - plan["at"] < AGE)


def ready(host, job):
    from .auto_update import _others_busy
    plan = job_plan(host.st, job)
    a = host.agent
    return bool(plan and a and a.kind == plan["source"] and a.owns_harness() and eligible_cfg(a.cfg)
                and host.failover.last_manual_stop < plan["at"]
                and still_enabled(host.st, plan) and not host.stopped() and not host.stopping.is_set()
                and not host.seat_refusal() and not getattr(host, "_phone_say_admissions", 0)
                and not _others_busy(host) and a.q.empty() and a.status in ("idle", "down"))


def raw_digest(st):
    from .switch_harness import _raw_agent
    return hashlib.sha256(json.dumps(_raw_agent(st), sort_keys=True).encode()).hexdigest()


def worker(st, target, job, **options):
    from . import switch_harness
    path = st.root / "harness-failover-worker.lock"
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 1
        rec = switch_harness.read_receipt(st) or {}
        if rec.get("job") != job or rec.get("status") != "probing" or rec.get("auto") is not True:
            return 1
        return _worker(st, target, job, **options)
    finally:
        os.close(fd)


def _worker(st, target, job, *, ctl, restart, probe, status, ready_override, sleep, clock, start):
    """Use the same probes, service restart, hello and verified rollback as a manual switch."""
    from . import service, switch_harness as switch
    plan = job_plan(st, job)
    if not plan or plan["target"] != target:
        return 1
    old = plan["source"]
    account = plan.get("account")
    raw = switch._raw_agent(st)
    cfg = st.agent_config()
    result = {"job": job, "target": target, "from": old, "auto": True}

    def done(status, reason=None):
        switch.write_receipt(st, {**result, "status": status, **({"reason": reason} if reason else {})})
        st.log("harness_failover", result=status, reason=reason, frm=old, to=target)
        return {"ok": 0, "rolled_back": 2}.get(status, 1)

    def current():
        return (still_enabled(st, plan) and switch._raw_agent(st) == raw
                and auth_stamp(st, old) == plan["source_auth"]
                and auth_stamp(st, target) == plan["target_auth"])

    if not raw or not cfg or cfg.get("kind") != old or not current():
        return done("failed", "context_changed")
    try:
        svc = (status or service.status)()
        if not svc.get("installed") or svc.get("active") != "active":
            return done("failed", "no_service")
    except (OSError, ValueError, service.ServiceError):
        return done("failed", "no_service")
    saved = switch._saved(st)
    mine = saved.get(target, {})
    model = cfg.get("model") if account else mine.get("model")
    if not account:
        g = switch.gate(target, model, probe)
        if not g["ok"]:
            return done("failed", g["reason"])
        checked = start(st, target, {**cfg, "kind": target, "model": model})
        if checked and checked.get("reason"):
            return done("failed", checked["reason"])
    switch.write_receipt(st, {**result, "status": "waiting"})
    if ready_override:
        idle = ready_override(st, limit=switch.READY_LIMIT) == "idle"
    else:
        end = clock() + switch.READY_LIMIT
        while current():
            if (ctl({"cmd": "harness_failover_ready", "job": job}) or {}).get("ready") is True:
                break
            if clock() >= end:
                return done("failed", "not_idle")
            sleep(switch.POLL)
        idle = (ctl({"cmd": "harness_failover_ready", "job": job}) or {}).get("ready") is True
    if not idle or not current():
        return done("failed", "context_changed")

    switched = None
    if account:
        try:
            switched = accounts.switch_sync(st.root, old, account, expected=plan["source_auth"])
        except (OSError, accounts.AccountError):
            return done("failed", "account_state_uncertain")
        if not switched.get("ok"):
            # Conflicts and storage failures can be ambiguous. A missing slot is safe to fall through.
            return done("failed", "backup_unavailable" if switched.get("why") == "not_found" else "account_state_uncertain")
        if not still_enabled(st, plan):
            reason = "context_changed"
        else:
            g = switch.gate(target, model, probe)
            reason = None if g["ok"] else "backup_failed"
        applied = None
        target_auth = auth_stamp(st, old)
    else:
        saved[old] = {"model": raw.get("model"), "effort": raw.get("effort")}
        st.write_private(st.root / switch.SAVED, json.dumps(saved).encode())
        try:
            switch._apply(st, target, cfg["dir"], model, mine.get("effort"), raw, expect_current=True)
        except (OSError, ValueError):
            return done("failed", "config_write_failed")
        applied = switch._raw_agent(st)
        target_auth = plan["target_auth"]
        reason = None
    switch.write_receipt(st, {**result, "status": "switching"})

    def verified():
        if not still_enabled(st, plan) or not switch._reads_back(st, target) or auth_stamp(st, target) != target_auth:
            return False
        return active_account(st, target) == account if account else switch._raw_agent(st) == applied

    if reason is None:
        try:
            restart()
            # The tool-free model gate and native start probe already verified the target.
            # Do not spend its first conversation turn on an intro or a speculative tool call.
            reason = switch._wait_up(ctl, target, sleep, clock, verify=verified)
        except (OSError, ValueError, service.ServiceError):
            reason = "restart_failed"
    if reason is None and verified():
        try:
            save(st, {**plan, "verified_auth": target_auth, "verified_cfg": raw_digest(st)})
            if not account:
                switch._remember(st, raw, target)
        except OSError:
            reason = "state_unavailable"
        else:
            return done("ok")

    # Restore only this job's change. A concurrent human configuration wins.
    try:
        if account and auth_stamp(st, old) == target_auth:
            back = accounts.switch_sync(st.root, old, plan["source_auth"][0], expected=target_auth)
            if not back.get("ok"):
                return done("failed", "rollback_failed")
        elif not account and switch._raw_agent(st) == applied:
            switch._restore(st, raw, expected=applied)
        else:
            return done("failed", "context_changed")
        restart()
        if switch._wait_up(ctl, old, sleep, clock, verify=lambda: switch._reads_back(st, old)) is not None:
            return done("failed", "rollback_failed")
    except (OSError, ValueError, service.ServiceError, accounts.AccountError):
        return done("failed", "rollback_failed")
    return done("rolled_back", "backup_failed" if account else reason or "context_changed")
