import json
import re
import time

from .browser_cdp import CDP, CDPError

KINDS = ("text", "url", "selector")
EXIT = {"timeout": 3, "max_steps": 4, "unconfirmed": 5}
GAP = 1.0
_CODE = re.compile(r"[a-z][a-z0-9_]{0,39}")
_EXPR = ("(function(c){try{if(c.url&&location.href.indexOf(c.url)>=0)return'url';if(c.text&&document.body&&"
         "document.body.innerText.indexOf(c.text)>=0)return'text';if(c.selector&&document.querySelector(c.selector))"
         "return'selector'}catch(e){return'bad'}return''})(%s)")
NOTE = {"DONE": "结束本轮 / end the turn", "BLOCKED": "继续或报告卡点 / go on or report the block"}


def code(v):
    return v if isinstance(v, str) and _CODE.fullmatch(v) else None


def _cdp(ws, expr, tab):
    with CDP(ws) as cdp:
        for t in [t for t in cdp.call("Target.getTargets").get("targetInfos", []) if t.get("type") == "page"
                  and str(t.get("url")).startswith(("http://", "https://")) and tab in (None, t.get("targetId"))][:16]:
            s = cdp.attach(t["targetId"])
            try:
                v = cdp.call("Runtime.evaluate", {"expression": expr, "returnByValue": True}, session=s, timeout=5)
            finally:
                cdp.detach(s)
            if (v.get("result") or {}).get("value"):
                return v["result"]["value"], t["targetId"]
    return "", None


def probe(st, req):
    from . import browser_sites as bs
    c, tab = {k: req[k] for k in KINDS if req.get(k) is not None}, req.get("tab")
    if not c or any(type(v) is not str or not 0 < len(v) <= 512 for v in c.values()) \
            or tab is not None and not (type(tab) is str and re.fullmatch(r"[\w-]{1,128}", tab, re.A)):
        return _end(st, req, "shape")
    rt, why = bs.connection(st)
    if not rt or rt.get("adopted") and not tab or rt.get("backend") == "ego-lite":
        return _end(st, req, code(why) or ("not_running" if not rt else "tab_required" if rt.get("adopted") else "ego_browser_cli"))
    try:
        hit, tid = _cdp(rt["ws"], _EXPR % json.dumps(c), tab)
    except (CDPError, OSError, KeyError, TypeError, ValueError):
        return _end(st, req, "browser_unavailable")
    if hit == "bad":
        return _end(st, req, "bad_selector")
    hit = hit if hit in KINDS else None
    return _end(st, req, None, hit, tid if hit else None)


def _end(st, req, err, hit=None, tab=None):
    if err:
        note(st, "wait", "failed", err, None, req.get("step"))
        return {"ok": False, "reason": err}
    why = req.get("why") if req.get("why") in EXIT else "timeout"
    ev = "unconfirmed" if req.get("confirm") else why if req.get("last") else None
    if hit and not req.get("hold") or not hit and ev:
        note(st, "wait", "done" if hit else "blocked", None if hit else ev, hit, req.get("step"))
    return {"ok": True, "hit": hit, "tab": tab}


def note(st, action, result, reason=None, kind=None, steps=None):
    try:
        st.log("browser_cmd", action=code(action), result=result, reason=code(reason), kind=kind, count=steps)
    except OSError:
        pass


def recent(st, n=3):
    out = []
    try:
        with st.log_path.open("rb") as f:
            f.seek(max(0, f.seek(0, 2) - 32768))
            for line in f.read().splitlines():
                try:
                    r = json.loads(line)
                    if r.get("ev") == "browser_cmd" and code(r.get("action")):
                        c = r.get("count")
                        out.append(" ".join([r["action"], code(r.get("result")) or "unknown"] + [f"{k}={r[k]}" for k in
                                            ("reason", "kind") if code(r.get(k)) and (k < "l") == (r[k] in KINDS)]
                                            + ([f"steps={c}"] if type(c) is int and 0 <= c < 10 ** 5 else [])))
                except (ValueError, UnicodeError, RecursionError, AttributeError):
                    pass
    except OSError:
        pass
    return "; ".join(out[-n:])


def cmd(a, ask, sleep=time.sleep, clock=time.monotonic):
    c = {k: getattr(a, "until_" + k) for k in KINDS if getattr(a, "until_" + k)}
    end, step, res = clock() + max(1, min(a.timeout, 600)), 0, {"ok": False, "reason": "no_condition"}
    while c:
        step += 1
        cap = bool(a.max_steps) and step >= a.max_steps
        why, last = ("max_steps", True) if cap else ("timeout", clock() + GAP >= end)
        res = ask({"action": "wait", **c, "tab": a.tab, "step": step, "last": last, "why": why, "hold": a.confirm})
        if not res.get("ok"):
            break
        if res.get("hit"):
            if a.confirm:
                step += 1
                if not ask({"action": "wait", **c, "tab": res.get("tab"), "step": step, "confirm": True}).get("hit"):
                    return _out(a, "BLOCKED", "unconfirmed", step)
            return _out(a, "DONE", res["hit"], step)
        if last:
            return _out(a, "BLOCKED", why, step)
        sleep(GAP)
    return _out(a, "BLOCKED", code(res.get("reason")) or "browser_unavailable", step)


def _out(a, result, what, steps):
    print(json.dumps({"result": result, "hit" if result == "DONE" else "reason": what, "steps": steps}) if a.json
          else f"{result}: {what} steps={steps} — {NOTE[result]}")
    return 0 if result == "DONE" else EXIT.get(what, 2 if what == "no_condition" else 1)
