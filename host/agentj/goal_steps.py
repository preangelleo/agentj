"""One-off linear goals. The signed plan and workflow checkpoint share one private commit."""
from __future__ import annotations

import asyncio
from pathlib import Path
import secrets
import time

from . import goal, taskspec, wfrun

FILE_LIMIT = 1024 * 1024


def normalize(rows):
    if not isinstance(rows, list) or not 2 <= len(rows) <= taskspec.MAX_STEPS:
        raise goal.GoalError("shape", f"steps: 2–{taskspec.MAX_STEPS} linear steps")
    out, paths = [], set()
    for i, row in enumerate(rows, 1):
        if not isinstance(row, dict) or set(row) != {"title", "acceptance", "output", "contains", "idempotent"}:
            raise goal.GoalError("shape", "step: title, acceptance, output, contains, idempotent")
        output = row["output"]
        if (not isinstance(output, str) or len(output) > 160 or not output.startswith("reports/")
                or any(not part or part.startswith(".") for part in output.split("/"))
                or any(c in output for c in "\\<>\x00\r\n{}*?") or output in paths):
            raise goal.GoalError("shape", "step output: a distinct literal file under reports/")
        if type(row["idempotent"]) is not bool:
            raise goal.GoalError("shape", "step idempotent: true or false")
        paths.add(output)
        out.append({"id": f"s{i:02}", "title": goal._text(row["title"], 120, "step title"),
                    "acceptance": goal._text(row["acceptance"], 160, "step acceptance"),
                    "output": output, "contains": goal._text(row["contains"], 120, "step evidence"),
                    "idempotent": row["idempotent"]})
    return out


def requested(text):
    words = text.strip()
    return words == "拆开执行" or words.startswith(("拆开执行 ", "拆开执行：", "拆开执行:", "拆开执行\n")) \
        or words.endswith(("，拆开执行", "，拆开执行。", " 拆开执行"))


def request_words(text, cmd):
    if cmd and cmd[0] == "goal" and cmd[1] and not goal.host_cmd(cmd[1]):
        return cmd[1]
    if not cmd and requested(text):
        return text
    return None


def intent(send):
    return getattr(send, "goal_plan_request", False) is True


def request_step(host, *, background=None, settings=None, child=None):
    from . import application_ingress, host_turns

    if background is not None or settings is not None or child is not None:
        return None
    send = host_turns._main_send(host)
    if (not getattr(send, "goal_step", None)
            or application_ingress.actor(host) in ("terminal", "paired", "task_local")):
        return None
    return send


def foreign_overlap(agent):
    fn = getattr(agent, "untrusted", None)
    return bool(callable(fn) and fn() and getattr(agent, "untrusted_foreign", True))


def directory(agent):
    return (getattr(agent, "cfg", None) or {}).get("dir")


def root_identity(root):
    try:
        info = Path(root).stat()
        return [info.st_dev, info.st_ino]
    except (OSError, TypeError):
        return None


def evidence(root, step, since_ns):
    return wfrun.file_evidence(root, step["output"], step["contains"], since_ns, FILE_LIMIT)


def intact(root, step, node):
    actual = evidence(root, step, node.get("started_ns", 0))
    return actual is not None and node.get("artifacts") == [actual]


def step_lines(d, en):
    lines = []
    for i, step in enumerate(d["steps"]):
        dep = f" ← {d['steps'][i - 1]['id']}" if i else ""
        repeat = "" if step["idempotent"] else (" · check effects before retry" if en else " · 重试前核对结果")
        lines.extend((f"{step['id']}{dep} · {step['title']}{repeat}",
                      ("Pass when: " if en else "验收：") + step["acceptance"],
                      ("Evidence: " if en else "证据：") + f"{step['output']} " +
                      ("contains " if en else "包含 ") + repr(step["contains"])))
    return lines


def open_state(d, work_root):
    task = {"mode": "normal", "steps": d["steps"]}
    d["checkpoint"] = wfrun.new_record(d["id"], {"id": "goal-" + d["id"], "task": task}, None)
    d["work_root"] = work_root


def todo_rows(d, lang):
    if not d or not d.get("steps") or not d.get("checkpoint"):
        return []
    en = lang == "en"
    items = []
    for i, (step, node) in enumerate(zip(d["steps"], d["checkpoint"]["steps"])):
        state = node["state"]
        status = {"done": "done", "running": "active"}.get(state, "pending")
        if status != "done" and d["state"] != "active":
            status = "cancelled"
        name = f"g-{d['id']}-{step['id']}"
        dep = {"after": items[-1]["id"]} if i else None
        artifact = (node.get("artifacts") or [{}])[0]
        detail = {
            "done": ("Verified " if en else "已验证 ") + artifact.get("sha256", "")[:12],
            "failed": ("Evidence failed" if en else "证据未通过"),
            "invalid": ("Evidence changed" if en else "证据已失效"),
            "running": ("Checking or running" if en else "执行或验收中"),
            "uncertain": ("Check the outcome before retrying" if en else "先核对操作结果，再决定是否重试"),
            "pending": ("Waiting" if en else "待执行"),
        }[state]
        items.append({"id": name, "text": f"{step['id']} · {step['title']}", "owner": "agent", "start": dep,
                      "end": None, "by": "agent", "source": None, "created": None, "finished": None,
                      "status": status, "done": status == "done",
                      "note": f"{detail} · {step['acceptance']} · {step['output']}"})
    return items


class Runner:
    def __init__(self, goals):
        self.goals = goals
        self.queued = None
        self.recover_after = None
        self.opening_verified = None

    @property
    def host(self):
        return self.goals.host

    def _save(self, d, state, index):
        goal.save(self.goals.st, d)
        self.goals.st.log("goal_step", id=d["id"], task=d["steps"][index]["id"], status=state)

    def dropped(self, send):
        if self.queued is send:
            self.queued = self.recover_after = None

    def _opening_live(self, d):
        from . import approval_review, approvals

        grant = d.get("grant") or {}
        opening = d.get("opening") or {}
        envelope = opening.get("envelope")
        if envelope is not None and (not isinstance(envelope, dict) or not isinstance(envelope.get("details"), str)):
            return False
        summary = envelope["details"] if envelope is not None else goal.card_text(d, opening.get("lang"))
        input_hash = approvals.input_digest({"goal": d["id"], "digest": d["digest"], "summary": summary})
        if envelope is not None and envelope.get("input_sha256") != input_hash:
            return False
        shown_hash = approval_review.digest(envelope) if envelope else approvals.shown_digest(goal.TOOL, summary)
        identity = (grant.get("rid"), grant.get("device"), input_hash, shown_hash)
        if self.opening_verified != identity:
            row = next((r for r in reversed(approvals.read_log(self.goals.st)) if r.get("id") == grant.get("rid")), {})
            if (row.get("tool") != goal.TOOL or row.get("reason") != "device" or row.get("decision") != "allow"
                    or row.get("device") != grant.get("device") or row.get("input_sha256") != input_hash
                    or row.get("shown_sha256") != shown_hash or approvals.check_record(self.goals.st, row) != "ok"):
                return False
            self.opening_verified = identity
        return True

    def current(self, agent):
        d = self.goals.current()
        if (not d or not d.get("steps") or agent is None or self.host.agent is not agent
                or self.host.stopped() or self.host.stopping.is_set() or d.get("digest") != goal.digest(d)
                or not self._opening_live(d)):
            return None
        root = root_identity(directory(agent))
        return d if root is not None and d.get("work_root") == root else None

    def recover(self, agent):
        if self.queued is not None:
            if self.running(agent, self.queued):
                self.recover_after = self.queued
            return
        d = self.current(agent)
        # Startup and compact callbacks cannot compete with or replay a claimed failover.
        if d and any(n.get("failover_attempt") and n["state"] != "done" for n in d["checkpoint"]["steps"]):
            return
        self.drive(agent, recover=True)

    def running(self, agent, send):
        if send is None or self.queued is not send or getattr(agent, "cur_send", None) is not send:
            return False
        d = self.current(agent)
        gid, i = send.goal_step
        return bool(d and d["id"] == gid and d["checkpoint"]["steps"][i]["state"] == "running")

    def authorizes(self, agent, send):
        return self.running(agent, send) and not foreign_overlap(agent)

    def _switch_identity(self, d, i):
        grant = d["grant"]
        device = self.goals.st.devices().get(grant["device"]) or {}
        if not device.get("pair_revision"):
            return None
        return [d["id"], i, d["checkpoint"]["steps"][i]["attempts"],
                d["digest"], grant["rid"], device["pair_revision"]]

    def mark_switch(self, agent, send, d, i, node):
        """Fence all ordinary recovery paths before the source adapter can restart."""
        desk = getattr(self.host, "failover", None)
        if (desk is None or not desk.can_handoff_step(send) or not d["steps"][i]["idempotent"]
                or node.get("approval_requested") or node.get("approval_denied")
                or node.get("failover_attempt") or foreign_overlap(agent)):
            return
        token = self._switch_identity(d, i)
        if token is not None:
            node["failover_attempt"] = node["attempts"]
            send.goal_failover = token

    def _switch_goal(self, agent, token):
        d = self.current(agent)
        if not d or self.queued is not None:
            return None
        gid, i, attempt, *_ = token
        nodes = d["checkpoint"]["steps"]
        if (gid != d["id"] or not 0 <= i < len(nodes) or self._switch_identity(d, i) != token
                or nodes[i].get("failover_attempt") != attempt or not d["steps"][i]["idempotent"]
                or nodes[i].get("approval_requested") or nodes[i].get("approval_denied")
                or nodes[i]["state"] not in ("failed", "uncertain")
                or any(n["state"] != "done" or not intact(directory(agent), step, n)
                       for step, n in zip(d["steps"][:i], nodes[:i]))):
            return None
        return d

    def switch_prompts(self, agent, token):
        d = self._switch_goal(agent, token)
        return tuple(self._message(d, i)[1] for i in range(token[1], len(d["steps"]))) if d else ()

    def switch_resume(self, agent, token, guard):
        d = self._switch_goal(agent, token)
        if not d or not guard():
            return False
        self._queue(agent, d, token[1], switch_guard=guard)
        return True

    def drive(self, agent, *, recover=False, retry=None):
        d = self.current(agent)
        if d is None or self.queued is not None:
            return False
        nodes = d["checkpoint"]["steps"]
        root = directory(agent)
        for i, node in enumerate(nodes):
            step = d["steps"][i]
            if node["state"] == "done" and intact(root, step, node):
                continue
            changed = False
            for later in nodes[i:]:
                if later["state"] in ("done", "running"):
                    later.update(state="invalid" if later["state"] == "done" else "failed", artifacts=[])
                    changed = True
            if (node.get("attempts") and (not step["idempotent"] or node.get("approval_requested")
                                         or node.get("approval_denied") or node.get("failover_attempt"))
                    and retry != (d["id"], i, node["attempts"])):
                if node["state"] != "uncertain":
                    node["state"] = "uncertain"
                    self._save(d, "uncertain", i)
                    self.host.agent_notice(("请先核对这一步的操作结果。只有确认需要重做，才发送 /goal resume。" if self.goals.lang() == "zh"
                                            else "Check what happened in this step. Use /goal resume only after confirming it needs to run again."))
                return False
            if changed:
                self._save(d, node["state"], i)
            if node["state"] != "pending" and not recover:
                return False
            self._queue(agent, d, i)
            return True
        self.goals.end("achieved", "All step evidence verified." if self.goals.lang() == "en" else "所有步骤的证据已通过验收。", by="host")
        return True

    def _message(self, d, i):
        step = d["steps"][i]
        en = self.goals.lang() == "en"
        title = f'{step["id"]} · {step["title"]}'
        text = (f"Confirmed Agent J plan {d['id']}. Goal: {d['goal']}\n"
                f"Work on this step only: {title}\nAcceptance: {step['acceptance']}\n"
                f"Write the actual evidence to {step['output']}; it must contain {step['contains']!r}. "
                "Agent J verifies the evidence and dispatches the next step. Use ordinary approvals for effects."
                if en else
                f"已确认的 Agent J 计划 {d['id']}。目标：{d['goal']}\n"
                f"本轮只执行 {title}\n验收：{step['acceptance']}\n"
                f"实际证据请写入 {step['output']}，文件必须包含 {step['contains']!r}。"
                "Agent J 验证证据并派发下一步。有副作用的动作照常审批。")
        earlier = d["steps"][:i]
        if earlier:
            text += ("\nVerified evidence: " if en else "\n前序已验收证据：") + ", ".join(s["output"] for s in earlier)
        elif "worry_example" in d:
            text += ("\nAlso pass: " if en else "\n本步同时验收：") + goal.aim_lines(d, en)[-1]
        return title, text

    def _queue(self, agent, d, i, *, switch_guard=None):
        from . import provenance
        from .compose import Send

        step = d["steps"][i]
        en = self.goals.lang() == "en"
        title, text = self._message(d, i)
        page = self.host.hist_add({"k": "agent", "via": "goal", "text": title}, "", "open")
        send = Send("goal", secrets.token_urlsafe(16), page["id"], text=text, by="goal_step")
        send.source = provenance.system()
        send.goal_step = (d["id"], i)
        send.recovery_checkpoint = True
        self.queued = send
        if switch_guard or d.get("failover_continued"):
            from .failover import safe_steps

            async def prepare():
                if await asyncio.to_thread(safe_steps, (send.text,), directory(agent)):
                    return True
                self.host.agent_notice("本机隐私检查暂停了这一步。" if not en
                                       else "The local privacy check held this step.")
                return False

            send.delivery_prepare = prepare
        claimed = prefix_invalid = False

        def claim():
            nonlocal claimed, prefix_invalid
            live = self.current(agent)
            if claimed or agent.halting or not live or self.queued is not send or live["id"] != d["id"]:
                return False
            nodes = live["checkpoint"]["steps"]
            if any(n["state"] != "done" or not intact(directory(agent), s, n)
                   for s, n in zip(live["steps"][:i], nodes[:i])):
                prefix_invalid = True
                return False
            node = nodes[i]
            if switch_guard and (not switch_guard() or self._switch_identity(live, i) != self._switch_identity(d, i)):
                return False
            node.update(state="running", attempts=node["attempts"] + 1, started_ns=time.time_ns(), artifacts=[])
            if switch_guard:
                live["failover_continued"] = True
            node.pop("approval_requested", None)
            node.pop("approval_denied", None)
            self._save(live, "running", i)
            claimed = True
            return True

        async def complete():
            if self.queued is not send:
                return
            self.queued = None
            recover = self.recover_after is send
            self.recover_after = None
            live = self.current(agent)
            if not live or live["id"] != d["id"]:
                return
            if not claimed:
                if prefix_invalid:
                    self.drive(agent, recover=True)
                return
            node = live["checkpoint"]["steps"][i]
            artifact = None
            if (send.state == "delivered" and not agent.halting and not self.host.cur_failed
                    and not node.get("approval_denied") and not foreign_overlap(agent)):
                artifact = evidence(directory(agent), step, node["started_ns"])
            state = "done" if artifact else "failed"
            if not artifact:
                self.mark_switch(agent, send, live, i, node)
            node.update(state=state, artifacts=[artifact] if artifact else [])
            self._save(live, state, i)
            if getattr(send, "goal_failover", None):
                return
            if (recover or artifact or not step["idempotent"] or node.get("approval_requested")
                    or node.get("approval_denied") or node.get("failover_attempt")):
                self.drive(agent, recover=recover or artifact is not None)
            else:
                self.host.agent_notice((f"{step['id']} 的证据未通过。用 /goal resume 继续。" if not en
                                        else f"{step['id']} evidence did not pass. Use /goal resume to continue."))

        send.delivery_allowed = claim
        send.completed = complete
        agent.submit(send)

    def mark_approval(self, agent, send, *, denied=False):
        """Persist that an in-flight step reached a real action card, before handing back any decision."""
        if not self.running(agent, send):
            return
        d = self.current(agent)
        if d is not None and send.goal_step[0] == d["id"]:
            i = send.goal_step[1]
            node = d["checkpoint"]["steps"][i]
            key = "approval_denied" if denied else "approval_requested"
            if not node.get(key):
                node[key] = True
                self._save(d, key, i)

    async def retry(self, agent, *, verify=False):
        d = self.current(agent)
        if not d or self.queued is not None:
            return False
        if not verify:
            self.drive(agent, recover=True)
        d = self.current(agent)
        if not d or self.queued is not None:
            return True
        nodes = d["checkpoint"]["steps"]
        i = next((i for i, n in enumerate(nodes) if n["state"] != "done"), None)
        if i is None or nodes[i]["state"] != "uncertain":
            return False
        node, step = nodes[i], d["steps"][i]
        proof = evidence(directory(agent), step, node["started_ns"])
        en = self.goals.lang() == "en"
        text = ("Retry this step only after checking that the prior operation did not take effect." if en else
                "请先核对上次操作。只有确认它没有生效，才批准重试此步。")
        if verify:
            if not proof:
                return False
            text = ("Confirm after verifying that this operation already took effect. The step will be accepted using the matching evidence."
                    if en else "请先核对操作确已生效。确认后，Agent J 会根据已匹配的证据验收此步。")
        elif proof:
            text += (" The local evidence matches. Verify the actual result before deciding." if en else
                     " 本地证据符合条件，请核对实际结果后再决定。")
        text += f"\n{step['id']} · {step['title']}\n{step['output']}"
        token = (d["id"], i, node["attempts"])
        answer = await self.goals.plan_card(d["id"], d["digest"], text)
        live = self.current(agent)
        info = answer.get("grant_info") or {}
        if (answer.get("behavior") != "allow" or not info.get("sign_pub")
                or self.goals.st.sign_key(info["device"]) != info["sign_pub"] or not live or live["id"] != d["id"]
                or self.queued is not None or live["checkpoint"] != d["checkpoint"]):
            return False
        if not verify:
            return self.drive(agent, recover=True, retry=token)
        if proof != evidence(directory(agent), step, node["started_ns"]):
            return False
        if any(n["state"] != "done" or not intact(directory(agent), s, n)
               for s, n in zip(d["steps"][:i], nodes[:i])):
            return False
        node.update(state="done", artifacts=[proof])
        self._save(d, "reconciled", i)
        self.drive(agent, recover=True)
        return True
