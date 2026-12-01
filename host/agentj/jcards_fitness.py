"""Fitness plans, self-reported records and reminders scoped to one paired remote."""
from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta
import hashlib
import json
import os
from pathlib import Path
import re
import secrets

from . import jcards, notify, privacy
from .jcards_learning import DEVICE_ID, _json, _private_dir, _save_private, _text, _unique_fields, sample_in
from .state import State

CARD_ID = jcards.FITNESS_ID
DIRECTORY = "cards-fitness"
SCENES = ("weekday", "weekend", "travel")
DEFAULT_DAYS = {2: [2, 6], 3: [2, 4, 6]}
DEFAULT_TIME = "19:00"
MAX_RECORDS = 512
MAX_EXCEPTIONS = 256
MAX_REMINDERS = MAX_EXCEPTIONS + 56  # moved sessions plus recent routine dates and week reviews
STATE_BYTES = 1024 * 1024
PROJECT_LIMIT = 80
NOTE_LIMIT = 300
MINUTES_LIMIT = 1440
DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
TIME = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")
STAMP = re.compile(rf"{DATE.pattern}T{TIME.pattern}")
KEY = re.compile(r"[0-9a-f]{24}")
READ = os.O_RDONLY | jcards._NOFOLLOW | getattr(os, "O_NONBLOCK", 0)


def local_now() -> datetime:
    return datetime.now()


def _matches(value, pattern) -> bool:
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _date(value) -> bool:
    if not _matches(value, DATE):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _stamp(value) -> bool:
    return _matches(value, STAMP) and _date(value[:10])


def _valid_reminder(key, receipt) -> bool:
    kind, _, day = key.partition(":")
    return (kind in ("workout", "week") and _date(day)
            and isinstance(receipt, dict) and set(receipt) == {"day", "token"}
            and _date(receipt["day"]) and _matches(receipt["token"], KEY))


def _clock(value: datetime) -> str:
    return value.isoformat(timespec="minutes")


def _monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


def _scene(day: date) -> str:
    return "weekend" if day.isoweekday() >= 6 else "weekday"


def _quantity(value, maximum) -> bool:
    return type(value) is int and 1 <= value <= maximum


def _goal(value) -> bool:
    return type(value) is int and value in DEFAULT_DAYS


def _safe_text(value, limit, *, public=False, multiline=False) -> bool:
    if not _text(value, limit, multiline=multiline):
        return False
    if privacy.owner_text(value, mask_access_codes=True) != value:
        return False
    return not public or privacy.redact(value) == value


def _valid_template(template, *, bundled=False) -> bool:
    if (not isinstance(template, dict) or set(template) != {"schemaVersion", "goal", "scenes"}
            or type(template["schemaVersion"]) is not int or template["schemaVersion"] != 1
            or not _goal(template["goal"])):
        return False
    scenes = template["scenes"]
    if not isinstance(scenes, list) or len(scenes) != len(SCENES):
        return False
    for scene in scenes:
        if (not isinstance(scene, dict) or set(scene) != {"id", "minutes", "project"}
                or scene["id"] not in SCENES or not _quantity(scene["minutes"], MINUTES_LIMIT)):
            return False
        project = scene["project"]
        if bundled and isinstance(project, dict) and set(project) == {"zh", "en"}:
            if not all(_safe_text(label, PROJECT_LIMIT, public=True) for label in project.values()):
                return False
        elif not _safe_text(project, PROJECT_LIMIT, public=True):
            return False
    return len({scene["id"] for scene in scenes}) == len(SCENES)


def read_sample(doc, folder):
    raw = sample_in(Path(folder), doc)
    if raw is None or len(raw) > doc["data"].get("maxBytes", jcards.DATA_DEFAULT):
        raise ValueError("missing fitness sample")
    template = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_fields)
    if not _valid_template(template, bundled=True):
        raise ValueError("invalid fitness sample")
    return hashlib.sha256(raw).hexdigest(), template


def _blank(defaults) -> dict:
    goal = defaults["goal"]
    return {"revision": "", "plan": {"goal": goal, "days": DEFAULT_DAYS[goal], "time": DEFAULT_TIME,
                                    "reminders": False, "confirmed": False},
            "from": None, "template": None, "slots": {}, "records": {}, "reminded": {}}


def _valid_plan(plan) -> bool:
    if not isinstance(plan, dict) or set(plan) != {"goal", "days", "time", "reminders", "confirmed"}:
        return False
    days = plan["days"]
    return (_goal(plan["goal"]) and isinstance(days, list) and len(days) == plan["goal"]
            and all(_quantity(day, 7) for day in days) and len(set(days)) == len(days)
            and _matches(plan["time"], TIME) and type(plan["reminders"]) is bool
            and type(plan["confirmed"]) is bool and (plan["confirmed"] or not plan["reminders"]))


def _valid_slot(key, slot) -> bool:
    return (isinstance(slot, dict) and set(slot) == {"at", "scene", "status", "startedAt", "rescheduled"}
            and (_date(key) or _matches(key, KEY)) and _stamp(slot["at"]) and slot["scene"] in SCENES
            and slot["status"] in ("planned", "started", "skipped", "logged") and type(slot["rescheduled"]) is bool
            and (slot["startedAt"] is None or _stamp(slot["startedAt"])))


def _valid_record(key, record) -> bool:
    return (isinstance(record, dict)
            and set(record) == {"project", "minutes", "note", "scene", "recordedAt", "startedAt", "slot", "target"}
            and _matches(key, KEY) and _text(record["project"], PROJECT_LIMIT)
            and (record["note"] == "" or _text(record["note"], NOTE_LIMIT, multiline=True))
            and _quantity(record["minutes"], MINUTES_LIMIT) and _quantity(record["target"], MINUTES_LIMIT)
            and record["scene"] in SCENES and _stamp(record["recordedAt"])
            and (record["startedAt"] is None or _stamp(record["startedAt"]))
            and (record["slot"] is None or _date(record["slot"])))


def _read(root, name, defaults) -> dict:
    blank = _blank(defaults)
    try:
        with _private_dir(root, DIRECTORY) as fd:
            raw, cut = jcards._read_fd(os.open(name, READ, dir_fd=fd), STATE_BYTES)
    except FileNotFoundError:
        return blank
    if cut or raw is None:
        raise ValueError("unreadable fitness state")
    state = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_fields)
    if not isinstance(state, dict) or set(state) != set(blank):
        raise ValueError("invalid fitness state")
    slots, records, reminders = state["slots"], state["records"], state["reminded"]
    if (not _matches(state["revision"], KEY) or not _valid_plan(state["plan"])
            or (state["from"] is not None and not _date(state["from"]))
            or state["plan"]["confirmed"] != (state["from"] is not None)
            or (state["template"] is not None and not _valid_template(state["template"]))
            or not isinstance(slots, dict) or len(slots) > MAX_EXCEPTIONS
            or not all(_valid_slot(key, slot) for key, slot in slots.items())
            or not isinstance(records, dict) or len(records) > MAX_RECORDS
            or not all(_valid_record(key, record) for key, record in records.items())
            or not isinstance(reminders, dict) or len(reminders) > MAX_REMINDERS
            or not all(_valid_reminder(key, receipt) for key, receipt in reminders.items())):
        raise ValueError("invalid fitness state")
    return state


def _revision(fingerprint, state, day):
    # A stale card left open overnight cannot act on a different date's session.
    return hashlib.sha256(f"{fingerprint}:{state['revision']}:{day}".encode()).hexdigest()


def _name(device):
    return f"{CARD_ID}.{device}.json"


def _save(root, name, state):
    _save_private(root, DIRECTORY, name, _json(state))


def _roll_window(state, day):
    oldest = (day - timedelta(days=35)).isoformat()
    state["slots"] = {key: slot for key, slot in state["slots"].items()
                      if max(key if _matches(key, DATE) else "", slot["at"][:10]) >= oldest}
    state["reminded"] = {key: receipt for key, receipt in state["reminded"].items()
                         if receipt["day"] >= oldest or (key.startswith("workout:") and key[8:] in state["slots"])}


def _slots(state, day) -> dict:
    slots = dict(state["slots"])
    monday = _monday(day)
    if state["plan"]["confirmed"]:
        for weekday in state["plan"]["days"]:
            planned = monday + timedelta(days=weekday - 1)
            key = planned.isoformat()
            if key >= state["from"]:
                slots.setdefault(key, {"at": f"{key}T{state['plan']['time']}", "scene": _scene(planned),
                                       "status": "planned", "startedAt": None, "rescheduled": False})
    return slots


def _current(slots, day):
    return min(((key, slot) for key, slot in slots.items()
                if slot["at"][:10] == day and slot["status"] in ("started", "planned")),
               default=(None, None), key=lambda pair: (pair[1]["status"] != "started", pair[1]["at"], pair[0]))


def _due(state, slots, now):
    if not state["plan"]["reminders"]:
        return None
    stamp = _clock(now)
    today = stamp[:10]
    for key, slot in sorted(slots.items(), key=lambda item: item[1]["at"]):
        notice = f"workout:{key}"
        if (_matches(key, DATE) and slot["status"] == "planned" and slot["at"][:10] == today
                and slot["at"] <= stamp and notice not in state["reminded"]):
            return "session", notice, slot["at"]
    weekly = f"week:{_monday(now.date()).isoformat()}"
    if (now.isoweekday() == 7 and stamp[11:] >= state["plan"]["time"]
            and weekly not in state["reminded"]):
        return "weekly", weekly, f"{today}T{state['plan']['time']}"
    return None


def _week(state, slots, now):
    monday = _monday(now.date())
    first, last = monday.isoformat(), (monday + timedelta(days=6)).isoformat()
    tracked = {key for key, slot in slots.items() if _matches(key, DATE) and first <= slot["at"][:10] <= last
               and slot["at"] <= _clock(now)}
    records = [row for row in state["records"].values() if first <= row["recordedAt"][:10] <= last]
    met = {row["slot"] for row in state["records"].values() if row["minutes"] >= row["target"]}
    return {"planned": state["plan"]["goal"], "recorded": len(records),
            "rescheduled": sum(first <= key <= last and slot["rescheduled"]
                               for key, slot in state["slots"].items() if _matches(key, DATE)),
            "minutes": sum(row["minutes"] for row in records),
            "rate": round(100 * len(met & tracked) / len(tracked)) if tracked else None}


def _public_template(defaults, state, lang):
    template = state["template"] or defaults
    scenes = [{**scene, "project": jcards._pick(scene["project"], lang)} for scene in template["scenes"]]
    return {"schemaVersion": 1, "goal": state["plan"]["goal"], "scenes": scenes}


def _snapshot(fingerprint, defaults, state, now, lang):
    slots = _slots(state, now.date())
    today = now.date().isoformat()
    key, slot = _current(slots, today)
    due = _due(state, slots, now)
    template = _public_template(defaults, state, lang)
    records = [{"id": key, "date": record["recordedAt"][:10], "minutes": record["minutes"],
                "scene": record["scene"], "project": privacy.owner_text(record["project"], mask_access_codes=True),
                "note": privacy.owner_text(record["note"], mask_access_codes=True)}
               for key, record in sorted(state["records"].items(), key=lambda item: item[1]["recordedAt"], reverse=True)]
    return {"ok": True, "id": CARD_ID, "template": "fitness",
            "fitness": {"revision": _revision(fingerprint, state, today), "plan": state["plan"], "scenes": template["scenes"],
                        "today": today,
                        "current": {"id": key, "at": slot["at"], "scene": slot["scene"], "status": slot["status"]} if slot else None,
                        "week": _week(state, slots, now), "records": records,
                        "due": due[0] if due else None, "publicTemplate": template}}


def _fail(why):
    return {"ok": False, "id": CARD_ID, "why": why}


def view(root, card, device, *, lang="zh") -> dict:
    if not _matches(device, DEVICE_ID):
        return _fail("bad_request")
    try:
        fingerprint, defaults = read_sample(card["doc"], card["dir"])
    except (OSError, ValueError, RecursionError):
        return _fail("bad_data")
    try:
        state = _read(root, _name(device), defaults)
        return _snapshot(fingerprint, defaults, state, local_now(), lang)
    except (OSError, ValueError, RecursionError):
        return _fail("unreadable")


def _update(state, defaults, obj, now, lang):
    op = obj.get("op")
    day = now.date()
    today, stamp = day.isoformat(), _clock(now)
    _roll_window(state, day)
    if op == "plan":
        plan = {key: obj.get(key) for key in ("goal", "days", "time", "reminders")} | {"confirmed": True}
        if not _valid_plan(plan):
            return "bad_request"
        state["from"] = state["from"] or today
        state["plan"] = {**plan, "days": sorted(plan["days"])}
        return None
    if op == "import":
        template = obj.get("template")
        if not _valid_template(template):
            return "bad_request"
        settled = {key: slot for key, slot in state["slots"].items() if slot["status"] in ("logged", "skipped")}
        state.update(plan=_blank(template)["plan"], template=template, slots=settled, **{"from": None})
        return None
    if op == "reset":
        state.update(_blank(defaults))
        return None
    if op == "delete":
        key = obj.get("entry")
        if not _matches(key, KEY) or key not in state["records"]:
            return "bad_request"
        del state["records"][key]
        return None

    slots = _slots(state, day)
    key, slot = _current(slots, today)
    scene = obj.get("scene")
    if len(state["slots"]) >= MAX_EXCEPTIONS and key not in state["slots"]:
        return "capacity"
    if op == "start" and scene in SCENES:
        if slot and slot["status"] == "started":
            return "bad_request"
        state["slots"][key or secrets.token_hex(12)] = {
            **(slot or {"at": stamp, "rescheduled": False}), "scene": scene, "status": "started", "startedAt": stamp
        }
        return None
    if op == "skip" and slot:
        if _matches(key, KEY):
            state["slots"].pop(key, None)
        else:
            state["slots"][key] = {**slot, "status": "skipped"}
        return None
    if op == "reschedule" and slot and slot["status"] == "planned":
        when = obj.get("at")
        if not _stamp(when) or not stamp < when or when == slot["at"]:
            return "bad_request"
        if any(other_key != key and other["at"] == when and other["status"] in ("planned", "started")
               for other_key, other in _slots(state, date.fromisoformat(when[:10])).items()):
            return "bad_request"
        state["slots"][key] = {**slot, "at": when, "scene": _scene(date.fromisoformat(when[:10])), "rescheduled": True}
        return None
    if op == "record" and scene in SCENES:
        project, minutes, note = obj.get("project"), obj.get("minutes"), obj.get("note", "")
        if (not _safe_text(project, PROJECT_LIMIT) or not _quantity(minutes, MINUTES_LIMIT)
                or not (note == "" or _safe_text(note, NOTE_LIMIT, multiline=True))):
            return "bad_request"
        if len(state["records"]) >= MAX_RECORDS:
            return "capacity"
        target = next(item["minutes"] for item in _public_template(defaults, state, lang)["scenes"] if item["id"] == scene)
        planned = key if _matches(key, DATE) else None
        if planned:
            state["slots"][planned] = {**slot, "scene": scene, "status": "logged"}
        elif key:
            state["slots"].pop(key, None)
        state["records"][secrets.token_hex(12)] = {"project": project.strip(), "minutes": minutes, "note": note.strip(),
                                                  "scene": scene, "recordedAt": stamp,
                                                  "startedAt": slot["startedAt"] if slot else None,
                                                  "slot": planned, "target": target}
        return None
    return "bad_request"


def change(root, cid, device, obj, *, eligible=None, lang="zh") -> dict:
    if cid != CARD_ID or not _matches(device, DEVICE_ID):
        return _fail("bad_request")
    try:
        with State(Path(root)).file_lock("card-fitness"):
            if eligible is not None and not eligible():
                return _fail("stopped")
            card = jcards.find(root, CARD_ID)
            if not card or not card["on"]:
                return _fail("off")
            try:
                fingerprint, defaults = read_sample(card["doc"], card["dir"])
            except (OSError, ValueError, RecursionError):
                return _fail("bad_data")
            name = _name(device)
            state = _read(root, name, defaults)
            now = local_now()
            if obj.get("revision") != _revision(fingerprint, state, now.date().isoformat()):
                return _fail("conflict")
            why = _update(state, defaults, obj, now, lang)
            if why:
                return _fail(why)
            if (eligible is not None and not eligible()) or not jcards.switches(root).get(CARD_ID, False):
                return _fail("stopped")
            state["revision"] = secrets.token_hex(12)
            _save(root, name, state)
            return _snapshot(fingerprint, defaults, state, now, lang)
    except (OSError, ValueError, OverflowError, RecursionError):
        return _fail("unreadable")


def _paired_live(host, session):
    return (not host.stopped() and host.sessions.get(session.cid) is session and session.state == "ready"
            and session.fitness_cards and _matches(session.device, DEVICE_ID) and host.st.is_allowed(session.pub))


def foreground_live(host, session):
    return (session.fg and notify.enabled(getattr(host, "preferences", {}))
            and _paired_live(host, session))


async def phone(host, session, kind, obj, lang):
    """Always derive the subject from the ready Noise session, including on reads."""
    def eligible():
        return _paired_live(host, session)

    if not eligible():
        return _fail("stopped")
    if kind == "jcard_get":
        result = await asyncio.to_thread(jcards.phone_get, host.st.root, CARD_ID, lang, fitness_device=session.device)
    else:
        result = await asyncio.to_thread(change, host.st.root, obj.get("id"), session.device, obj,
                                         eligible=eligible, lang=lang)
    return result if eligible() else _fail("stopped")


def _claim(host, session, defaults):
    root = host.st.root
    try:
        with State(Path(root)).file_lock("card-fitness"):
            if not foreground_live(host, session) or not jcards.switches(root).get(CARD_ID, False):
                return None
            now = local_now()
            name = _name(session.device)
            state = _read(root, name, defaults)
            _roll_window(state, now.date())
            due = _due(state, _slots(state, now.date()), now)
            if (due and len(state["reminded"]) < MAX_REMINDERS and foreground_live(host, session)
                    and jcards.switches(root).get(CARD_ID, False)):
                _, key, _ = due
                receipt = {"day": now.date().isoformat(), "token": secrets.token_hex(12)}
                state["reminded"][key] = receipt
                _save(root, name, state)
                return due, receipt
    except (OSError, ValueError, OverflowError, RecursionError) as exc:
        host.st.log("fitness_reminder_state_failed", reason=type(exc).__name__)
    return None


def notice_live(host, session, claimed, defaults):
    """Recheck after the send lock is acquired. The claim never travels on the wire."""
    if not foreground_live(host, session) or not jcards.switches(host.st.root).get(CARD_ID, False):
        return False
    try:
        now = local_now()
        state = _read(host.st.root, _name(session.device), defaults)
        event, receipt = claimed
        _, key, _ = event
        if receipt["day"] != now.date().isoformat() or state["reminded"].pop(key, None) != receipt:
            return False
        return _due(state, _slots(state, now.date()), now) == event
    except (OSError, ValueError, OverflowError, RecursionError):
        return False


def _release_unsent(host, device, claimed, defaults):
    """Roll back just this attempt after a definite failure to send."""
    root = host.st.root
    event, receipt = claimed
    _, key, _ = event
    try:
        with State(Path(root)).file_lock("card-fitness"):
            name = _name(device)
            state = _read(root, name, defaults)
            if state["reminded"].get(key) == receipt:
                del state["reminded"][key]
                _save(root, name, state)
    except (OSError, ValueError, OverflowError, RecursionError) as exc:
        host.st.log("fitness_reminder_state_failed", reason=type(exc).__name__)


async def reminder_tick(host):
    """One private card notice per occurrence, over the active paired screen."""
    sessions = {s.device: s for s in list(host.sessions.values()) if foreground_live(host, s)}
    if not sessions:
        return
    card = await asyncio.to_thread(jcards.find, host.st.root, CARD_ID)
    if not card or not card["on"]:
        return
    try:
        _, defaults = await asyncio.to_thread(read_sample, card["doc"], card["dir"])
    except (OSError, ValueError, RecursionError) as exc:
        host.st.log("fitness_reminder_sample_failed", reason=type(exc).__name__)
        return
    for session in sessions.values():
        claimed = await asyncio.to_thread(_claim, host, session, defaults)
        if not claimed:
            continue
        event, _ = claimed
        sent = False
        if foreground_live(host, session):
            sent = await host.send_app(session, {"t": "jcard_fitness_notice", "id": CARD_ID, "kind": event[0]},
                                       _fitness_notice=(claimed, defaults))
        if sent is False:  # An exception may follow a write. Keep its claim for deduplication.
            await asyncio.to_thread(_release_unsent, host, session.device, claimed, defaults)
