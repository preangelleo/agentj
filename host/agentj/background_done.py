"""P262. Wake the main session on completion, independently of heartbeat."""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
import secrets
import time
from pathlib import Path

from . import diskq, owner_lineage, preference_values as preferences, privacy, provenance
from .compose import Send
from .state import _write_private

WINDOW = 60
NATIVE_EXIT_WAIT = 12     # allow one serve transcript-reconciliation cycle after a terminal status
HOLD = 300
PENDING_MAX = 256         # past this the oldest results that need no notice go (told, or the owner had notices off); untold ones never do
TAIL_FULL = 64            # newest untold results that keep their whole log tail; older ones keep the last TAIL_OLD characters
TAIL_OLD = 200
VERDICT_MAX = 200
VERDICT_FILE_MAX = 256 * 1024
HARNESS_ENDS = ("task_updated", "task_notification", "stop_hook", "task_stop")   # Claude itself tells the main Agent
_FILLERS = frozenset("\u115f\u1160\u3164\uffa0")


def one_line(text) -> str:
    """Flatten controls, format characters, separators and invisible fillers."""
    import unicodedata
    marked = "".join("\x00" if c in _FILLERS or unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp") else c for c in str(text or ""))
    return re.sub("\x00+", " ", marked).strip()


def shows_tail(value):
    """The one notice that quotes the log: unfinished, for another reason than a missing report."""
    return value.get("delivery") == "unfinished" and value.get("delivery_reason") != "report_missing_or_empty"


def needs_no_notice(value):
    """No notice will ever be made of it: the main Agent was told, or it ended while the owner had notices turned off."""
    return bool(value.get("notice_readback") or value.get("notice_suppressed"))


def status_only(value, archived):
    # Retry only the fact of completion after an ambiguous write. A registered
    # job's receipt is also enough for this narrow notice while recovery is full.
    if value.get("delivery_reason") in ("dispatch_ticket", "predecessor_query", "queue_timeout", "review_failed") and value.get("foreign") is True:
        return True
    return value.get("notice_attempted") is True or (
        not archived and re.fullmatch(r"run:[a-f0-9]{12}", value.get("task_id") or "") is not None
        and type(value.get("exit_code")) is int)


def verdict(path, since):
    """R-0098: `VERDICT: …` on the last non-empty line of this job's own report (see busy.report_tail), else None."""
    import os
    from .busy import report_tail
    if not isinstance(path, str) or not os.path.isabs(os.path.expanduser(path.strip())):
        return None
    m = re.match(r"VERDICT\s*[:：]\s*(\S.*)", report_tail(path, VERDICT_FILE_MAX, since=since, width=VERDICT_MAX) or "")
    return one_line(m.group(1)) if m else None


class CompletionSend(Send):
    def __init__(self, turn, text, ids):
        super().__init__("background_done", secrets.token_urlsafe(16), turn, text=text, by="background_done")
        self.source = provenance.system()
        self.background_done_ids = ids


class Notifier:
    def __init__(self, host):
        self.host = host
        from .completion_recovery import Book
        self.recovery = Book(host)
        self.path = Path(host.st.root) / "busy" / "completion.json"
        self.pending = {}
        self.seen = []
        self.last_sent = 0
        self.starts = {}
        self.inflight = None
        self.stalls = {}
        self._relay_notice_at = 0
        self.harness = {}
        try:
            d = json.loads(self.path.read_text())
            if not isinstance(d, dict):
                raise ValueError("invalid completion state")
            pending, seen, last = d.get("pending", {}), d.get("seen", []), d.get("last_sent", 0)
            if not isinstance(pending, dict) or not isinstance(seen, list) or not isinstance(last, (int, float)):
                raise ValueError("invalid completion state")
            self.stalls = d.get("stalls", {}) if isinstance(d.get("stalls"), dict) else {}
            self.pending = pending
            self.seen = seen[-512:]
            self.last_sent = last
            self.starts = d.get("starts", {}) if isinstance(d.get("starts", {}), dict) else {}
            self.harness = d.get("harness", {}) if isinstance(d.get("harness"), dict) else {}
        except (OSError, ValueError, TypeError):
            pass

    def _shrink(self):
        """Bound the queue in place (vr-cloud-host-loop-stall-1222: 1674 rows, 4 MB, most of it log tails)."""
        changed = False
        full = 0
        for value in reversed(self.pending.values()):
            if not isinstance(value, dict) or not (tail := value.get("log_tail")):
                continue
            if needs_no_notice(value) or not shows_tail(value):
                value.pop("log_tail")
                changed = True
                continue
            full += 1
            if full > TAIL_FULL and len(tail) > TAIL_OLD:
                value["log_tail"] = tail[-TAIL_OLD:]
                changed = True
        if (over := len(self.pending) - PENDING_MAX) > 0:
            # One the recovery book also holds leaves in collect(), which settles both sides together.
            gone = [k for k, v in self.pending.items() if isinstance(v, dict) and needs_no_notice(v) and k not in self.recovery.rows][:over]
            for key in gone:
                del self.pending[key]
            changed = changed or bool(gone)
        return changed

    def save(self):
        self._unsaved = True               # until the write is done: a failed one is tried again by the next poll
        self._version = version = self.__dict__.get("_version", 0) + 1
        self._shrink()
        self.harness = dict(list(self.harness.items())[-128:])
        body = json.dumps({"pending": self.pending, "seen": self.seen[-512:],
                           "last_sent": self.last_sent, "starts": self.starts, "stalls": self.stalls,
                           "harness": self.harness}, ensure_ascii=False).encode()

        def landed(path, data):
            _write_private(path, data)
            if self._version == version:
                self._unsaved = False
        # Memory is the truth; a busy disk never holds serve's loop (every 2 s poll may come here).
        return diskq.save(self.path, body, write=landed)

    def enabled(self):
        return preferences.get(getattr(self.host, "preferences", {}) or {}, "background_done.enabled", True) is not False

    def collect_stalls(self):
        """Record stalled work without stopping or replaying it."""
        board = self.host.busy
        launch = getattr(board, "launch", None)
        if launch is None:
            return
        live, notices = {}, []
        ended = {v.get("key") for v in board.finished}
        for row in list(board.outside):
            key = row.get("key")
            if key in ended or not isinstance(key, str) or not key.startswith("run:") or not launch.ok(key):
                continue
            fields = launch.fields(key)
            chain = fields.get("chain")
            if not chain or not launch.chain(chain):
                continue
            current = launch.current_chain()
            with launch.lock:
                active = launch.open is not None
            if active and current != chain:
                continue
            if row.get("status") != "stalled":
                continue
            episode = row.get("stalled_at")
            if type(episode) not in (int, float):
                continue
            live[key] = episode
            if self.stalls.get(key) == episode:
                continue
            ident = hashlib.sha256(f"stall:{key}:{episode}".encode()).hexdigest()
            label = one_line(privacy.redact(fields.get("label") or "busy", paths=True))[:160]
            notices.append((key, label))
            self.pending[ident] = {"kind": "stall", "label": label, "task_id": key,
                "since": row.get("since", episode), "ended": episode, "exit_code": None,
                "foreign": False, "report": "", "report_path": "", "lineage": fields.get("lineage")}
        removed = False
        for ident, pending in list(self.pending.items()):
            if pending.get('kind') == 'stall' and pending.get('task_id') not in live:
                self.pending.pop(ident)
                removed = True
        if live != self.stalls or removed:
            self.stalls = live
            self.save()
        if notices:
            self.host.agent_notice(
                "后台任务十分钟没有可核对的进展，请核对；不会自动重跑或终止。 / Background work has no verified progress for ten minutes; inspect it; no automatic replay or termination.",
                card={"busy_stalled": [{"key": key, "label": label} for key, label in notices[:16]]})

    @staticmethod
    def _texts(v):
        """The redacted texts of one finished job: (label, report, report_path, task_id, log_tail)."""
        report, tail = v.get("report") or "", ""
        if shows_tail(v):
            tail = privacy.redact(v.get("log_tail") or "", paths=True)[-2048:]
        return (privacy.redact(v.get("label") or v.get("who") or "后台活", paths=True), privacy.redact(report, paths=True),
                report if privacy.owner_text(report) == report else "", privacy.owner_text(v["key"]), tail)

    @staticmethod
    def _texts_of(v):
        return tuple(repr(v.get(k)) for k in ("label", "who", "report", "key", "log_tail", "delivery", "delivery_reason"))

    def _redact_ahead(self):
        """In a worker thread: many jobs ending together are seconds of redaction, which collect() must not do on the loop."""
        ready = {}
        for v in list(self.host.busy.finished):
            if not (v.get("fg") or v.get("exit_backfill")):
                ready[self._texts_of(v)] = self._texts(v)
        self._ready = ready

    def collect(self):
        board = self.host.busy
        self.collect_stalls()
        ready = self.__dict__.pop("_ready", {})
        changed = self._shrink() or self.__dict__.get("_unsaved", False)     # also the file an older version let grow: small from the first poll on
        # Both running entries and receipts record starts: a replacement can finish between polls.
        events = board.drain_finished()
        for v in list(board.outside) + list(getattr(board, "units", [])) + events:
            if not str(v.get("key", "")).startswith(("run:", "unit:")):
                continue
            launch = getattr(board, "launch", None)
            if launch is not None:
                known = launch.ok(v["key"])
                if known:
                    v = {k: x for k, x in v.items() if k not in ("restart_label", "unit", "started")}
                v = {**v, **launch.fields(v["key"]), "foreign": not known}
            identity = {**self.restart_identity(v), "foreign": v.get("foreign")}
            if identity and self.starts.get(v["key"]) != identity:
                self.starts[v["key"]] = identity
                changed = True
        if len(self.starts) > 512:
            self.starts = dict(sorted(self.starts.items(), key=lambda x: x[1].get("started", 0))[-512:])
            changed = True
        receipts = []
        for v in events:
            if (t := native_task(v)) and v.get("end_reason") in HARNESS_ENDS:
                self.harness[t] = v.get("ended")
                changed = True
            key = hashlib.sha256(f"{v['key']}:{v.get('generation') or v['since']}".encode()).hexdigest()
            if pending := self.pending.get(key):
                if (pending.get("native") and pending.get("exit_code") is None and not pending.get("notice_attempted")
                        and v.get("end_reason") in ("task_updated", "task_notification", "stop_hook")
                        and type(v.get("exit_code")) is int):
                    pending.update(exit_code=v["exit_code"], **ending(v))
                    changed = True
            if v.get("exit_backfill"):
                continue
            receipts.append(v['key'])
            if key in self.seen or key in self.pending:
                continue
            self.seen.append(key)
            self.seen = self.seen[-512:]
            changed = True
            L = getattr(board, "launch", None)
            if (self.enabled() and not v.get("fg") and L is not None and str(v["key"]).startswith("run:") and L.ok(v["key"])
                    and (path := (first := L.fields(v["key"])).get("report")) and path == v.get("report")
                    and not any(o.get("report") == path for o in list(board.outside) + events if o.get("key") != v["key"])):
                self.__dict__.setdefault("_verdicts", []).append((v["key"], path, v["since"], first.get("label") or first.get("who") or ""))
            if (self.enabled() or v.get("foreign") is not False) and not v.get("fg"):
                label, report, report_path, task_id, tail = ready.get(self._texts_of(v)) or self._texts(v)
                self.pending[key] = {
                    "label": label,
                    **({"todo": v["todo"]} if isinstance(v.get("todo"), str) and re.fullmatch(r"t[1-9][0-9]{0,17}", v["todo"]) else {}),
                    "since": v["since"], "ended": v["ended"], "exit_code": v.get("exit_code"),
                    "report": report, "foreign": v.get("foreign"),
                    **({"delivery": v["delivery"], "delivery_reason": v.get("delivery_reason"),
                        **({"log_tail": tail} if tail else {})}
                       if v.get("delivery") in ("unfinished", "delivered") else {}),
                    "report_path": report_path, "task_id": task_id, "generation": v.get("generation"), "ended": v["ended"],
                    **self.restart_identity(v), **ending(v),
                    **({"completion_source": v["completion_source"]} if v.get("completion_source") in ("inspect", "dispatch-ceo") else {}),
                    **({"notice_suppressed": True} if not self.enabled() else {}),
                    **({"agent": True} if v.get("agent") else {}),
                    **({"stop_reason": "oomd"} if v.get("stop_reason") == "oomd" and v.get("exit_code") == -9 else {}),
                    **({"stop_reason": "sigterm"} if v.get("stop_reason") == "sigterm" and (v.get("exit_code") in (-15, 143, None) or (v.get("exit_code") == 0 and v.get("stop_signal") == 15)) else {}),
                    **({"chain": str(v["chain"])[:32]} if v.get("foreign") is False and v.get("chain") else {}),
                    **({"lineage": known} if v.get("foreign") is False and (known := self._lineage(v)) is not None else {}),
                    **(end_meta(v) if str(v["key"]).startswith("run:") else
                       {"harness_task": native_task(v), "native": True} if native_task(v) else {}),
                }
        changed |= self.merge()
        for key, value in list(self.pending.items()):
            if (value.get("notice_readback") or value.get("notice_suppressed")) and key in self.recovery.rows:
                self.pending.pop(key)
                changed = True
            elif value.get("stop_reason") == "sigterm" and self.restarted(value):
                self.pending.pop(key)
                self.host.st.log("background_done_restarted", task_id=value.get("task_id"))
                changed = True
        if not self.enabled() and self.inflight is not None and self.inflight.state == "pending":
            dropped = getattr(self.host, "queue_dropped", None)
            if callable(dropped):
                dropped(self.inflight)  # close the history page as well as cancelling the unsent prompt
            else:
                self.inflight.state = "cancelled"
        before = self.pending
        if not self.enabled() and self.pending:
            for key, value in self.pending.items():
                if not self.recovery.capture_due():
                    break
                if value.get("foreign") is not False:
                    self.recovery.capture(key, value, snapshot=False)
            self.pending = {k:{**v, "notice_suppressed": True} for k,v in self.pending.items()
                            if v.get("foreign") is not False and k not in self.recovery.rows}
            changed |= self.pending != before          # an idle poll writes nothing
        if changed or receipts:
            self.save()
        # Receipts remain until durable dedup/pending state exists (short jobs need no live scan).
        from .busy import items_dir, _safe
        gone = [items_dir(self.host.st.root) / "finished" / (_safe(key) + ".json") for key in receipts]

        def forget():
            if not self._unsaved:
                for p in gone:
                    p.unlink(missing_ok=True)
        if gone:
            diskq.later("file:" + str(self.path), forget)       # behind the save above

    def _lineage(self, v):
        """Whose request the job goes back to: a `run:` job only as the host recorded it at launch, never from its item."""
        if str(v.get("key", "")).startswith("run:"):
            launch = getattr(self.host.busy, "launch", None)
            return launch.fields(v["key"]).get("lineage") if launch is not None else None
        return v.get("lineage") if native_task(v) or v.get("native") else None

    def merge(self):
        """Fold duplicate native and busy receipts only for verified launches."""
        outside = {v.get("harness_task") for v in self._owner_runs()}     # security M1: a foreign run folds nothing
        runs = {v["harness_task"] for v in self.pending.values()
                if not v.get("native") and v.get("harness_task") and v.get("foreign") is False}
        gone = []
        for key, v in self.pending.items():
            t = v.get("harness_task")
            if not t or v.get("notice_attempted"):
                continue
            # the harness's end must be this job's end (a task Claude stopped while busy run lived on told only that)
            if t in self.harness and (t in outside | runs if v.get("native")
                                      else (self.harness[t] or 0) >= (v.get("ended") or 0) - 2):
                gone.append((key, t, "harness"))
            elif v.get("native") and t in runs:
                gone.append((key, t, "run"))
        for key, t, into in gone:
            self.host.st.log("background_done_merged", task_id=self.pending.pop(key).get("task_id"), into=into)
        return bool(gone)

    def _owner_runs(self):
        L, board = getattr(self.host.busy, "launch", None), self.host.busy
        return [v for v in board.outside if str(v.get("key")).startswith("run:") and L is not None and L.ok(v["key"])]

    def held(self, v):
        """ADR-0313: a busy run receipt whose Claude task still runs, or a native task whose busy run is still listed."""
        t = v.get("harness_task")
        if not t or v.get("notice_attempted") or time.time() - (v.get("ended") or 0) > HOLD:
            return False
        if v.get("native"):
            return any(x.get("harness_task") == t for x in self._owner_runs())
        return any(native_task({**x, "key": k}) == t for k, x in list(self.host.busy.mem.items()))

    @staticmethod
    def restart_identity(v):
        from .busy import restart_meta
        meta = restart_meta(v)
        if str(v.get("key", "")).startswith("unit:"):
            meta["unit"] = v["key"][5:]
        meta.pop("stop_reason", None)
        meta.pop("stop_signal", None)
        if "started" not in meta:
            meta["started"] = v.get("since", 0)
        return meta

    def restarted(self, value):
        if not (value.get("restart_label") or value.get("unit")):
            return False
        for key, other in self.starts.items():
            if key == value.get("task_id") and other.get("started") == value.get("started"):
                continue
            if value.get("foreign") is False and other.get("foreign") is not False:
                continue
            at = other.get("started", 0)
            if not 0 <= at - value["ended"] <= WINDOW:
                continue
            if ((value.get("restart_label") and value["restart_label"] == other.get("restart_label"))
                    or (value.get("unit") and value["unit"] == other.get("unit"))):
                return True
        return False

    @staticmethod
    def eligible(value, now):
        if (value.get("native") and value.get("end_reason") in ("stop_hook", "task_updated", "not_listed")
                and value.get("exit_code") is None and now < value["ended"] + NATIVE_EXIT_WAIT):
            return False
        return value.get("stop_reason") != "sigterm" or now >= value["ended"] + WINDOW

    async def prepare(self):
        import asyncio
        if getattr(getattr(self.host, "busy", None), "finished", None):
            await asyncio.to_thread(self._redact_ahead)
        self.collect()
        for key, path, since, label in self.__dict__.pop("_verdicts", []):
            if line := await asyncio.to_thread(verdict, path, since):
                label = one_line(privacy.redact(label, paths=True))[:80] or key
                self.host.task_notice(f"后台活『{label}』已结束，报告结论：{line}" if getattr(self.host, "lang", "zh") == "zh"
                                      else f"Background job '{label}' ended. Report verdict: {line}")   # sys page + push
                self.host.st.log("background_verdict", task_id=key)
        for key, value in list(self.pending.items()):
            if not self.recovery.capture_due():
                break
            if value.get("foreign") is not False and self.eligible(value, time.time()) and not self.held(value):
                await asyncio.to_thread(self.recovery.capture, key, value)
                report_data = await asyncio.to_thread(self.recovery.reconcile_local, key)
                if report_data:
                    self.__dict__.setdefault('_reconciled_reports', {})[key] = one_line(report_data)[:4096]

    def complete(self, send):
        return self._complete(send.background_done_ids)

    def _complete(self, keys):
        ids = [k for k in keys if k in self.pending and not self.pending[k].get("notice_readback")]
        if not ids:
            return 0
        previous = self.pending
        self.pending = previous.copy()
        for key in ids:
            value = previous[key]
            if value.get("foreign") is False or key in self.recovery.rows:
                self.pending.pop(key)
            else:
                self.pending[key] = {**value, "notice_readback": True}   # keep overflow for reconciliation
        try:
            self.save()
        except OSError:
            self.pending = previous
            raise
        for key in ids:
            self.__dict__.get('_reconciled_reports', {}).pop(key, None)
        return len(ids)

    def reconcile_visible_replies(self):
        hist = getattr(self.host, "hist", None)
        if hist is None:
            return
        keys = []
        for key, value in self.pending.items():
            location = value.get("notice_page")
            if not isinstance(location, list) or len(location) != 2 or location[0] != hist.epoch:
                continue
            page = hist.get(location[1])
            if page and page["src"].get("_background_replied") is True:
                keys.append(key)
        self._complete(keys)

    def ready(self):
        h = self.host
        a = getattr(h, "agent", None)
        if a is None or h.stopped():
            return False
        if self.inflight is not None and self.inflight.state in ("pending", "delivering"):
            return False
        if a.status != "idle" or not a.q.empty() or getattr(a, "cur_send", None) or getattr(a, "cur_cmd", None):
            return False
        if getattr(h, "desktop_turn", None) is not None:
            return False
        if a.is_down():
            return False
        nb = getattr(a, "native_busy", None)
        if callable(nb) and nb():
            return False
        if any(not x.fut.done() for x in getattr(h, "asks", {}).values()) or h._open_question():
            return False
        if getattr(getattr(h, "elevate", None), "cards", None):
            return False
        if getattr(getattr(h, "scheduler", None), "current_id", None):
            return False
        return True

    def tick(self, now=None):
        self.collect()
        self.reconcile_visible_replies()
        now = time.time() if now is None else now
        a = getattr(self.host, "agent", None)
        if (waiting := self.__dict__.get("_waiting")) is not None and not waiting.done():
            return None                     # a busy disk still holds this notice's record: it has not been handed over yet
        if (self.inflight is not None and self.inflight.state == "pending" and a is not None
                and a.status == "idle" and a.q.empty() and getattr(a, "cur_send", None) is None):
            self.inflight.state = "failed"  # adapter returned before a native write: keep evidence and retry
        if not self.enabled() or not self.pending or not self.ready():
            return None
        if self.last_sent and now < self.last_sent + WINDOW:
            return None
        # Bound each prompt; any remainder goes in the next minute's batch.
        for key, value in self.pending.items():
            if not self.recovery.capture_due():
                break
            if value.get("foreign") is not False and key not in self.recovery.rows and self.eligible(value, now) and not self.held(value):
                self.recovery.capture(key, value, snapshot=False)
        # A shared task can already have been delivered by Claude. Recovery
        # and the retry queue survive restarts independently. A quiet archive
        # or another generation of the same task is not a delivery receipt.
        settled = [key for key, value in self.pending.items()
                   if native_readback(value, self.recovery.rows.get(key))]
        if settled:
            self._complete(settled)
            self.host.st.log("background_done_merged", count=len(settled), into="native_readback")
        # Only the live Host-private controller identifies Relay failures. Neither
        # receipt/report text nor persisted pending fields can claim this label.
        relay_rows = getattr(self.host, '_relay_runtime', {}).get('rows', {})
        def relay_failure(v):
            return relay_rows.get(v.get('task_id'), {}).get('status') in ('unknown', 'failed', 'refused')
        eligible = [(k, v) for k, v in self.pending.items() if self.eligible(v, now) and not self.held(v)
                    and not (v.get("notice_readback") or v.get("notice_suppressed"))
                    and (not relay_failure(v) or now >= self._relay_notice_at + 600)]
        autonomous, known, unknown, statuses = [], [], [], []
        for key, value in eligible:
            archived = key in self.recovery.rows
            if status_only(value, archived or value.get("foreign") is False):
                statuses.append((key, value))
            elif value.get("foreign") is False:
                target = autonomous if (value.get("kind") != "stall" and not relay_failure(value)
                                        and (chain := owner_chain(self.host, [(key, value)]))
                                        and _grantable(self.host, chain)) else known
                target.append((key, value))
            elif archived:
                unknown.append((key, value))
        # Keep independently verified siblings eligible even when another job's launch proof is missing.
        if autonomous:
            cid = autonomous[0][1]["chain"]
            autonomous = [(key, value) for key, value in autonomous if value["chain"] == cid]
        pool = autonomous or known or unknown or statuses
        # The owner's own jobs go first and by themselves: one job nobody can trace would take their turn's sandbox away.
        pool = [(key, value) for key, value in pool if owner_lineage.live(self.host, value.get("lineage"))] or pool
        batch = pool[:16]
        minimal = bool(batch and not (autonomous or known or unknown))
        if not batch:
            return None
        zh = getattr(self.host, "lang", "zh") == "zh"
        lines = ["〔Agent J 系统提示〕" if zh else "[Agent J system notice]"]
        for _, v in batch:
            if minimal:
                lines.append(status_line(v, zh))
                continue
            if v.get("kind") == "stall":
                lines.append("后台任务十分钟无进展；核对状态，不自动重放、不盲目终止。任务：" + one_line(v["task_id"]) if zh else
                             "Background work has no progress for ten minutes; inspect status, never replay or blindly terminate. Task: " + one_line(v["task_id"]))
                continue
            if relay_failure(v):
                lines.append("Relay 派单失败或结果未知；不自动重放、不自动付款，请核对状态。任务：" + one_line(v['task_id']) if zh else
                             "Relay dispatch failed or outcome is unknown; never replay or pay automatically. Inspect task: " + one_line(v['task_id']))
                todo = v.get('todo')
                if isinstance(todo, str) and re.fullmatch(r't[1-9][0-9]{0,17}', todo):
                    lines.append(('关联待办 ' + todo + '：先验收证据，通过后再标完成；退出码不等于验收。') if zh else
                                 ('Linked to-do ' + todo + ': verify evidence before marking done; exit code is not acceptance.'))
                continue
            seconds = max(0, int(v["ended"] - v["since"]))
            label = one_line(v["label"])
            if v["exit_code"] is None and v.get("outcome") != "completed":
                lines.extend(unknown_lines(label, seconds, v, zh, autonomous=bool(autonomous)))
            else:
                lines.append(ended_text(v, zh, seconds, f"『{label}』" if zh else f" '{label}'"))
            if v.get("stop_reason") == "oomd":
                lines.append(_oom_notice(zh))
            todo = v.get("todo")
            if isinstance(todo, str) and re.fullmatch(r"t[1-9][0-9]{0,17}", todo):
                lines.append((f"关联待办 {todo}：只在获准验收且可写的回合，验收通过后才用 agentj card todo done --entry {todo} --note '<验收结论>' 标完成；"
                              "否则保留待办。退出码不等于验收。") if zh else
                             (f"Linked to-do {todo}: only in a turn authorized to verify and write, after acceptance use "
                              f"agentj card todo done --entry {todo} --note '<acceptance result>'; otherwise leave it open."))
            if v.get("delivery") == "unfinished" and v.get("delivery_reason") == "report_missing_or_empty":
                # security A1: only the owner_text-checked path, redacted — never the raw job field in the host's words
                where = one_line(privacy.redact(v.get("report_path") or "", paths=True))
                lines.append((f"约定的报告没有生成或为空{'：' + where if where else ''}。未交付；先核对退出原因与日志，不自动重放未知结果任务。") if zh else
                             (f"The agreed report was not created or is empty{': ' + where if where else ''}. Unfinished; inspect "
                              "exit evidence and logs; never automatically replay an unknown outcome."))
            elif v.get("delivery") == "unfinished":
                lines.append("未交付；先核对退出原因与日志，不自动重放未知结果任务。" if zh else
                             "Unfinished; inspect exit evidence and logs; never automatically replay an unknown outcome.")
                if shows_tail(v) and v.get("log_tail"):
                    lines.append(("〔日志尾〕 " if zh else "[Log tail] ") + one_line(v["log_tail"]))
            if v["report"]:
                lines.append(("〔报告〕" if zh else "[Report] ") + one_line(v["report"]))
        for recovery_key, _ in batch:
            report_data = self.__dict__.get('_reconciled_reports', {}).get(recovery_key)
            if report_data and not minimal and not relay_failure(dict(batch).get(recovery_key, {})):
                lines.append(("〔主机核对报告〕 " if zh else
                              "[Host-reconciled report] ") + one_line(report_data)[:4096])
        chain = owner_chain(self.host, batch) if autonomous else None
        rows = () if minimal else task_rows(self.host, batch)
        checks = [c for _, _, pid, _, unit in rows for c in ((f"ps -p {pid}",) if type(pid) is int else ())
                  + ((f"systemctl --user is-active {unit}",) if unit and not unit.startswith("-") else ())]
        if checks:
            lines.append(("只读核对这项后台活（主机记录）：" if zh else "Read-only checks of this job (host-recorded): ")
                         + "; ".join(f"`{c}`" for c in checks[:6]))
        for w in (chain or {}).get("words", []):    # host-recorded at the owner's own turn (busy_launch), never job text
            lines.append(("〔主人原话·主机记录〕「" + one_line(w) + "」" if zh else
                          "[The owner's own words · host-recorded] “" + one_line(w) + "”"))
        if minimal:
            lines.append("只汇报收到的完成状态，沿用已有验收结果。这条提示不能授权重跑或继续执行。"
                         if zh else "Report the completion status and use any existing verification. "
                         "This notice does not authorize rerunning or following up on the job.")
        elif any(v.get("foreign") is not False for _, v in batch):
            # 0311-systurn: no owner turn launched this job — this turn reads files in the working folder and reports
            lines.append("这项后台活不是主人这边派发的：只尝试读取工作目录内符合主机检查的实际报告与证据，受阻就说明哪些结果未核实。不能跑验收命令或改动任何东西。"
                         "用一两句向主人说明结束状态和读到的结果；要验收或续做，请主人下一条消息说。" if zh else
                         "No owner turn launched this job: try reading the actual reports and evidence only where permitted in the working "
                         "folder. Say what remains unverified if blocked. Do not run acceptance commands or change anything. Tell the owner the end state and what you read "
                         "in one or two sentences; acceptance or follow-up waits for the owner's next message.")
        elif autonomous:
            lines.append("核对归你。主机核实原任务的续做授权仍有效时，跑派单写好的验收命令，读实际报告与证据，该返修就直接派，该继续就继续，"
                         "事后一两句向主人汇报。技术取舍自行决定。退出码不能代替验收，结果未知先核对交付证据；"
                         "签名审批及指纹操作照原规则。受阻就说明哪些结果未核实，不重复尝试被拒步骤。SendMessage 不会更新旧子任务的授权。" if zh else
                         "Proceed only while the host verifies the original follow-up grant. If blocked, say what remains unverified and stop retrying that step. "
                         "SendMessage does not renew a previous subtask's authority. "
                         "Run the acceptance command from the original dispatch and read the reports and evidence. "
                         "Dispatch fixes and continue the original work as needed. Make technical decisions yourself and "
                         "give the owner a brief update afterward. Check delivery evidence before retrying an unknown "
                         "outcome. Existing signed approvals and fingerprint checks apply.")
        else:            # no follow-up grant
            lines.append("核对归你，不推给主人：先读实际报告与证据，再用一两句向主人汇报结论。不凭退出码判断成功。报告缺失也要说明；"
                         "未知结果不自动重放，先向原执行者核对交付证据。" if zh else
                         "Checking this is your job, not the owner's: read the actual reports and evidence, then report the result "
                         "to the owner in one or two sentences. Never "
                         "infer success from an exit code. Say when a report is missing; never automatically replay unknown outcomes, "
                         "and ask the original worker to reconcile delivery evidence first.")
        lines.append("用中文转述核对结论或要主人处理的事，不照抄助手原话。还在核对或尝试下一步时，过程留在内部。" if zh else
                     "Summarize the verified result or what the owner needs to do in English, in your own words. "
                     "Keep checks and attempts in progress internal.")
        # Presentation-only: use Board receipts, never label/report prose. Unknown outcomes need inspection too.
        attention = any(v.get("kind") == "stall" or relay_failure(v) or v.get("delivery") == "unfinished"
                        or (v.get("exit_code") not in (None, 0, *v.get("ok_exit", ())))
                        or (v.get("exit_code") is None and v.get("outcome") != "completed") for _, v in batch)
        page = self.host.hist_add({"k": "agent", "via": "background_done", "text": privacy.owner_text("\n".join(lines))}, "", "open",
                                  **({"card": {"activity_failure": True}} if attention else {}))
        send = CompletionSend(page["id"], "\n".join(lines), [k for k, _ in batch])
        # The host composed this notice. The task source below still controls
        # escaping and authority, even for an unverified batch.
        send.host_notification = True
        owner_lineage.stamp(send, owner_lineage.union([v.get("lineage") for _, v in batch]))
        send.background_status_only = minimal
        send.tasks = rows
        send.report_paths = [] if minimal else [v["report_path"] for _, v in batch if v.get("report_path")]   # #450: own_report scope
        if chain:
            send.owner_chain = chain
        send.owner_launched = any(v.get("chain") for _, v in batch)   # even when the chain has expired
        if minimal or any(v.get("foreign") is not False for _, v in batch):
            send.source = provenance.normalize(None)
        for _, value in batch:
            if (hist := getattr(self.host, "hist", None)) is not None:
                value["notice_page"] = [hist.epoch, page["id"]]
            if value.get("kind") != "stall":
                value["notice_attempted"] = True
        self.last_sent = now
        saved = self.save()       # record potentially exposed instructions before the adapter can run
        self.inflight = send
        if saved.done():
            self.host.agent.submit(send)
        else:
            self._waiting = asyncio.ensure_future(self._submit_saved(saved, send))
        if any(relay_failure(v) for _, v in batch):
            self._relay_notice_at = now
        self.host.st.log("background_done_queued", count=len(batch), id=send.turn)
        return send


    async def _submit_saved(self, saved, send):
        """The disk is busy: the notice goes to the Agent once its record is there. A failed one is sent by a later tick."""
        try:
            await asyncio.wrap_future(saved)
        except OSError:
            self.host.st.log("background_done_unsaved", id=send.turn)
            if send.state == "pending":
                if callable(dropped := getattr(self.host, "queue_dropped", None)):
                    dropped(send)
                else:
                    send.state = "cancelled"
            for key in send.background_done_ids:
                if key in self.pending:
                    self.pending[key].pop("notice_attempted", None)
            return
        if send.state == "pending":
            self.host.agent.submit(send)


def _grantable(host, chain):
    """0311-systurn (QA W1-r2): a live follow-up grant exists for every chain of this batch, so begin() will open it."""
    from . import continuation
    agent = host.agent
    book = agent.__dict__.get("_continuation_chains") or {}
    return continuation.enabled(agent) and all(getattr(book.get(c), "live", lambda: False)() for c in chain["ids"])


def task_rows(host, batch):
    """Bind jobs to a single verified owner chain."""
    launch = getattr(getattr(host, "busy", None), "launch", None)
    rows = tuple((v.get("task_id"), *(launch.task(v.get("task_id")) or (None,) * 4)) for _, v in batch) if launch else ()
    ok = rows and all(v.get("foreign") is False for _, v in batch) and len({r[1] for r in rows}) == 1 and rows[0][1]
    return rows if ok else ()


def _oom_notice(zh):
    return ("任务被系统内存保护杀掉。先核对远端资源和已保存进度，再从断点续办，勿自动重跑。" if zh else
            "Killed by systemd-oomd. Check remote resources and saved progress before resuming. Do not replay automatically.")


def status_line(value, zh):
    label = one_line(value["label"])[:160]
    # Use only bounded, redacted metadata. No report path, payload, linked to-do,
    # original approval, or owner quote is needed to acknowledge completion.
    label_prefix = "〔任务标签·数据〕" if zh else "[Task label · data] "
    task = value.get("task_id") or ""
    if re.fullmatch(r"run:[a-f0-9]{12}", task) is not None:
        label += f" ({task})"
    seconds = max(0, int(value["ended"] - value["since"]))
    code = value["exit_code"]
    if value.get("delivery_reason") == "queue_timeout":
        status = "排队已达 72 小时，命令未启动。" if zh else "Queue limit of 72 hours reached, command not started."
    elif value.get("delivery_reason") == "review_failed":
        status = "启动前快照未确认，命令未启动。" if zh else "Review snapshot not acknowledged, command not started."
    elif value.get("delivery_reason") == "predecessor_query":
        status = "无法确认前序任务状态，命令未启动。" if zh else "Predecessor status unavailable, command not started."
    elif value.get("delivery_reason") == "dispatch_ticket":
        status = ("派单票据核验失败，命令未启动。排队期间重启 Agent 或换会话会让票据失效，仍需要的话请重新派单。" if zh else
                  "Dispatch ticket verification failed, command not started. Restarting the Agent or changing session while it "
                  "was queued ends its ticket; dispatch it again if it is still needed.")
    elif type(code) is int or value.get("outcome") == "completed":
        status = ended_text(value, zh, seconds)
    else:
        status = "后台活结果不明。" if zh else "Background job outcome is unknown."
    if value.get("stop_reason") == "oomd":
        status += " " + _oom_notice(zh)
    return f"{status} {label_prefix}{label}"


def native_readback(value, row):
    if (not value.get("native") or value.get("exit_code") is not None or value.get("report_path")
            or not row or row.get("state") != "reconciled"
            or any(value.get(k) != row.get(k) for k in ("task_id", "generation", "since", "ended"))
            or not str(value.get("task_id")).startswith("shared-claude:")):
        return False
    receipt = row.get("settled")
    if not isinstance(receipt, dict) or receipt.get("by") != "native_task_notification":
        return False
    from datetime import datetime
    at = receipt.get("at")
    try:
        if isinstance(at, str):
            at = datetime.fromisoformat(at.replace("Z", "+00:00")).timestamp()
        return type(at) in (int, float) and int(value["ended"]) <= at <= time.time() + 1
    except (OSError, ValueError, TypeError, OverflowError):
        return False


def native_task(v):
    """ADR-0313: the Claude background task id of a native board entry (own:task:<id>, <scope>:<sid>:<id>), else None."""
    key = str(v.get("key") or "")
    if v.get("native") and v.get("harness") == "claude" and ":tu:" not in key:
        t = key.rsplit(":", 1)[-1]
        return t if re.fullmatch(r"[A-Za-z0-9_-]{4,80}", t) else None
    return None


def end_meta(v):
    from .busy import end_meta
    return end_meta(v)


def ended_text(v, zh, seconds, label=""):
    code = code_text(v, zh)
    if v["exit_code"] is None and v.get("agent"):
        return f"后台活{label}已完成，{code}（用时 {seconds} 秒）。" if zh else f"Background job{label} completed; {code} ({seconds}s)."
    return (f"后台活{label}已结束（用时 {seconds} 秒，退出码 {code}）。" if zh else
            f"Background job{label} ended ({seconds}s, exit code {code}).")


def code_text(v, zh):
    """The exit code as the notice writes it; a code declared at dispatch (--ok-exit) says so."""
    code = v.get("exit_code")
    if code is None:
        if v.get("agent"):
            return "此类任务没有退出码" if zh else "this kind of task has no exit code"
        return "未知（完成事件没带退出码）" if zh else "unknown (its completion event carried none)"
    if code and code in v.get("ok_exit", ()):
        return f"{code}（派活时声明为预期）" if zh else f"{code} (declared expected at dispatch)"
    return str(code)


def ending(v) -> dict:
    """ADR-0305: the Board's outcome / end_reason (host-made codes, never job text) and the harness it ran in."""
    from .busy import OUTCOMES, _REASON
    return {**({"outcome": v["outcome"]} if v.get("outcome") in OUTCOMES else {}),
            **({"end_reason": v["end_reason"]} if isinstance(v.get("end_reason"), str) and _REASON.fullmatch(v["end_reason"]) else {}),
            **({"harness": v["harness"]} if v.get("harness") in ("codex", "claude", "opencode") else {})}


def unknown_lines(label, seconds, v, zh, *, autonomous=False) -> list:
    """ADR-0305 (customer M1): an ending without an exit code or a completion event is 「结果不明」, plus the next step."""
    why, outcome = v.get("end_reason"), v.get("outcome")
    who = "Codex" if v.get("harness") == "codex" else "Agent"
    if why == "process_ended":
        zh_r, en_r = f"它所在的 {who} 进程已结束，没有收到它的完成事件", f"the {who} process it ran in has ended without its completion event"
    elif why == "no_receipt":
        zh_r, en_r = ("它的 busy run 包装没留下结束回执（被强制结束，或回执读不到），拿不到真实退出码",
                      "its busy run wrapper left no end receipt (killed, or the receipt was unreadable), so the real exit code is lost")
    elif why == "thread_idle":
        zh_r, en_r = "它已停止运行，但没有收到完成事件", "it stopped running, but no completion event arrived"
    elif outcome == "interrupted":
        zh_r, en_r = "它被中断了", "it was interrupted"
    elif outcome == "failed":
        zh_r, en_r = "它报告失败", "it reported a failure"
    else:
        zh_r, en_r = "没有收到它的完成事件", "no completion event arrived for it"
    code = code_text(v, zh) if v.get("agent") else "退出码未知" if zh else "exit code unknown"
    if zh:
        return [f"后台活『{label}』结果不明（用时 {seconds} 秒，{code}）：{zh_r}。不要当作完成，也不会自动重放。",
                ("先核对原派单约定的报告或产物，以及原执行者留下的交付证据，再决定返修或改打法。" if autonomous else
                 "下一步：先只读核对派单约定的报告或产物；不存在就告诉主人「未交付」并说明缺什么，由主人决定是否重派；"
                 "需要立即交付的小事在主线程前台做完。")]
    return [f"Background job '{label}' has an unknown result ({seconds}s, {code}): {en_r}. Do not treat it as "
            "done; it will not be replayed automatically.",
            ("Check the agreed report or output and the original worker's delivery evidence before choosing a repair or "
             "another approach." if autonomous else
             "Next: first check, read-only, the report or output the dispatch agreed on; if it is missing, tell the owner it "
             "was not delivered and what is missing, and let the owner decide whether to dispatch it again; a small thing "
             "needed right away is done in the foreground on the main thread.")]


def owner_chain(host, batch) -> dict | None:
    """Reject mixed, expired or unverified chains."""
    launch = getattr(getattr(host, "busy", None), "launch", None)
    if launch is None or not batch or any(v.get("foreign") is not False or not v.get("chain") for _, v in batch):
        return None
    ids = list(dict.fromkeys(v["chain"] for _, v in batch))
    if len(ids) > 3:
        return None
    recs = [launch.chain(c) for c in ids]
    if any(r is None for r in recs):
        return None
    return {"ids": ids, "words": [privacy.redact(r[1]) for r in recs], "at": min(r[0] for r in recs)}


def chain_turn(agent) -> dict | None:
    """Require live Host launch evidence for unattended follow-up."""
    send = getattr(agent, "cur_send", None)
    ch = getattr(send, "owner_chain", None)
    if not isinstance(ch, dict) or provenance.unattended_turn(agent) != "system" \
            or provenance.normalize(getattr(send, "source", None))["kind"] != "system":
        return None
    from .busy_launch import CHAIN_TTL
    at = ch.get("at")
    return ch if isinstance(at, (int, float)) and 0 <= time.time() - at <= CHAIN_TTL else None


RETRY = ("后台任务已结束。这次通知没有权限读取报告。你可以另发一条消息查看结果。\n\n[看结果](reply:看结果)",
         "The background job finished. This notice cannot read the report. You can ask for the result in a new message."
         "\n\n[Show the result](reply:Show the result)")


def retry_notice(agent, message, *, reason=None, tool=None, inp=None):
    """One fixed reply shortcut per completion. The model still receives each refusal."""
    send = getattr(agent, "cur_send", None)
    if not isinstance(send, CompletionSend):
        return None
    if reason == "off_list_write_unknown":
        # Presentation only. Never turn a shell expression, a write or a sensitive refusal into a retry.
        if not isinstance(inp, dict):
            return None
        if tool == "Bash":
            command = inp.get("command")
            match = isinstance(command, str) and re.fullmatch(r"cat +([^ ]+)", command)
            path = match and match[1]
        elif tool == "Read":
            path = inp.get("file_path")
        else:
            return None
        if not isinstance(path, str) or not re.fullmatch(r"(?:[\w-]+/)*[\w-]+[.](?:md|txt|log|json|csv)", path):
            return None
    elif reason is not None or "cannot request owner approval" not in str(message):
        return None
    if getattr(send, "retry_told", False):
        return ""
    send.retry_told = True
    from .text import pick
    return pick(getattr(agent.host, "lang", "zh"), *RETRY)
