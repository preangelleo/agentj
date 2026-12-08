"""Static audit of a plaza package (P426 #181-2) — deterministic rules, zero model.

One rule table, `plaza_audit_rules.json` next to this file, shared with the Dashboard (dashboard/src/plaza_audit.ts has its own
matcher over the same JSON). Every file of the package and every manifest string is matched line by line; a file that is not
valid UTF-8 is still scanned (bytes that do not decode become U+FFFD — one stray 0xFF must not hide a whole script, security
review S2), and a program-like file (under scripts/ cli/ tools/ bin/, a script extension, or starting with #!) that does not
decode is itself a block (`undecodable-script`), and so is an audit that runs out of its time limit (`review-incomplete`, 0313);
both are built in here and in plaza_audit.ts, not in the table. Two levels:
  block — refused: `agentj plaza publish` does not send it, the Dashboard upload rejects it, the operator does not certify it,
          `agentj plaza install` does not install it (Jarvis ruling 3, P426: a valid Agent J signature does not exempt it — the
          owner may still allow that one install with a signed phone card that lists every block finding);
  warn  — shown in the publish receipt and the install preview; the owner decides.
What it catches: remote code run straight from the network (curl … | sh, iex(irm …)), decode-and-run, reading SSH keys / cloud
credentials / the keychain / browser cookies, sending all environment variables or local files out, wiping the home folder,
and words written to steer the AI (中英). It reads text, never runs anything; a determined author can still hide behaviour in
code it cannot read — the audit raises the bar, the owner's yes and the sandboxed install.verify stay.

Standard library only (the operator tools load this file by path).
"""
from __future__ import annotations

import importlib.util
import json
import pathlib
import re
import time

RULES_FILE = pathlib.Path(__file__).resolve().with_name("plaza_audit_rules.json")
MAX_FINDINGS = 200
EXCERPT = 80
_rules = None
_flow = None
_flow_path = None
LEVELS = ("block", "risk", "warn")
# security review S2: a program the reviewer cannot read is refused (mirrors plaza_perms.EXEC_DIRS / SCRIPT_EXT; this file loads
# by path, so no imports from the package)
EXEC_DIRS = frozenset(("scripts", "cli", "tools", "bin"))
SCRIPT_EXT = (".sh", ".bash", ".zsh", ".py", ".js", ".mjs", ".cjs", ".ts", ".rb", ".pl", ".ps1", ".php", ".lua")
UNDECODABLE = {"rule": "undecodable-script", "level": "block",
               "zh": "这是一个会被运行的脚本 / 程序，但它不是正常的 UTF-8 文本，人和审计都读不全它，所以不收",
               "en": "a script / program that would be run, but it is not valid UTF-8 text, so neither a person nor the audit can "
                     "read all of it: refused"}
INCOMPLETE = {"rule": "review-incomplete", "level": "block",
              "zh": "这个包审核在限定时间内读不完（太大或故意拖慢审核），审核没有结论的包不收",
              "en": "the review could not finish reading this package in its time limit (too large, or built to stall the "
                    "review); a package without a verdict is refused"}
BUILTIN = {r["rule"]: r for r in (UNDECODABLE, INCOMPLETE)}
BUDGET = 60.0


class _Late(Exception):
    pass


def program_like(path: str, data: bytes) -> bool:
    """A file meant to be run: under scripts/ cli/ tools/ bin/ (top level or scaffold/<dir>/), a script extension, or #!."""
    segs = path.split("/")
    return (segs[0] in EXEC_DIRS or (segs[0] == "scaffold" and len(segs) > 2 and segs[1] in EXEC_DIRS)
            or path.lower().endswith(SCRIPT_EXT) or data[:2] == b"#!")


def load_rules(path=None) -> list[dict]:
    """[{id, level, zh, en, rx: [compiled]}] in table order (cached for the default file)."""
    global _rules
    if path is None and _rules is not None:
        return _rules
    d = json.loads(pathlib.Path(path or RULES_FILE).read_text(encoding="utf-8"))
    out = []
    for r in d["rules"]:
        flags = re.I if "i" in r.get("flags", "") else 0
        out.append({"id": r["id"], "level": r["level"], "zh": r["zh"], "en": r["en"], "scope": r.get("scope"),
                    "rx": [re.compile(p, flags) for p in r["patterns"]], "mask": [re.compile(p, flags) for p in r.get("mask", [])]})
    if path is None:
        _rules = out
    return out


def cases(path=None) -> list[dict]:
    return json.loads(pathlib.Path(path or RULES_FILE).read_text(encoding="utf-8"))["cases"]


def _masked(r: dict, line: str) -> str:
    for mx in r.get("mask") or ():
        if not any(q in line for q in "「“\""):
            continue
        line = mx.sub(lambda m: " " * len(m.group(0)), line)
    return line


def first_hit(text: str, rules=None) -> str | None:
    """The id of the first rule (table order) any line of `text` matches, or None (the vector semantics)."""
    for r in rules or load_rules():
        for line in text.split("\n"):
            if any(rx.search(_masked(r, line)) for rx in r["rx"]):
                return r["id"]
    return None


def _manifest_strings(m, path="manifest.json"):
    if isinstance(m, str):
        yield path, m
    elif isinstance(m, list):
        for i, x in enumerate(m):
            yield from _manifest_strings(x, f"{path}[{i}]")
    elif isinstance(m, dict):
        for k, v in m.items():
            if path == "manifest.json" and k == "files":
                continue
            yield from _manifest_strings(v, f"{path}.{k}" if path != "manifest.json" else f"manifest.json:{k}")


LONG = 4096


def _windows(line: str):
    if len(line) <= LONG:
        yield 0, line
    else:
        line = re.sub(r"\s{2,}", " ", line)       # padding cannot push a match across a window edge (security r2 N5)
        for i in range(0, len(line), LONG - 512):
            yield i, line[i:i + LONG]


def _scan(where: str, text: str, rules, out: list, late=lambda: None) -> None:
    quoted = next((r for r in load_rules() if r["id"] == "quoted-injection"), None)
    rules = [r for r in rules if r["rx"]]
    for n, line in enumerate(text.split("\n"), 1):
        late()
        for r in rules:
            hit = None
            for off, w in _windows(line):
                late()
                ml = _masked(r, w)
                m = next((m for rx in r["rx"] for m in [rx.search(ml)] if m), None)
                if m is not None:
                    hit = (r, off + m.start())
                    break
                if quoted and ml != w and any(rx.search(w) for rx in r["rx"]):
                    hit = hit or (quoted, off)
            if hit is not None:
                a = max(0, hit[1] - 20)
                out.append({"rule": hit[0]["id"], "level": hit[0]["level"], "path": where, "line": n, "zh": hit[0]["zh"],
                            "en": hit[0]["en"], "excerpt": line[a:a + EXCERPT].strip()})


def use_flow(path) -> None:
    """Load the data-flow analyser (agentjarvis/tools/plaza_flow.py). Only the operator's tools do: hosts ship the line table and
    show the server's stored verdict (0313, P118 core)."""
    global _flow, _flow_path
    spec = importlib.util.spec_from_file_location("aj_plaza_flow", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    _flow, _flow_path = mod, pathlib.Path(path)


def audit(files: dict, manifest: dict | None = None, rules=None, budget: float = BUDGET) -> list[dict]:
    """Every finding: {rule, level, path, line, zh, en, excerpt} — block, risk, warn, then by path / line; ≤ MAX_FINDINGS."""
    rules = rules or load_rules()
    by_id = {r["id"]: r for r in rules}
    out: list = []
    texts: dict = {}
    seen: set = set()

    def emit(rule, path, line, excerpt=None):
        r = by_id.get(rule)
        if r is None or (rule, path, line) in seen:
            return
        seen.add((rule, path, line))
        if excerpt is None:
            ln = texts.get(path, ["", ""])
            excerpt = ln[line - 1].strip()[:EXCERPT] if 0 < line <= len(ln) else ""
        out.append({"rule": rule, "level": r["level"], "path": path, "line": line, "zh": r["zh"], "en": r["en"], "excerpt": excerpt})
    end, at = time.monotonic() + budget, ["manifest.json"]

    def late():
        if time.monotonic() > end:
            raise _Late

    try:
        for where, text in _manifest_strings(manifest or {}):
            _scan(where, text, rules, out, late)
        for p in sorted(files, key=lambda x: x.encode()):
            data = files[p]
            if not isinstance(data, (bytes, bytearray)):
                continue
            at[0] = p
            try:
                text = data.decode("utf-8")
            except UnicodeDecodeError as e:
                if program_like(p, bytes(data)):
                    out.append({**UNDECODABLE, "path": p, "line": data.count(b"\n", 0, e.start) + 1, "excerpt": ""})
                text = data.decode("utf-8", "replace")
            texts[p] = text.split("\n")
            _scan(p, text, rules, out, late)
        if _flow is not None:
            _flow.analyze({p: d for p, d in files.items() if isinstance(d, (bytes, bytearray))}, manifest, program_like, emit, late)
        late()
    except _Late:
        out.append({**INCOMPLETE, "path": at[0], "line": 1, "excerpt": ""})
    out.sort(key=lambda f: (LEVELS.index(f["level"]) if f["level"] in LEVELS else 3, f["path"].encode(), f["line"]))
    return out[:MAX_FINDINGS]


def rule_text(rule_id: str):
    """(zh, en) of a rule id from the table (or the built-in undecodable one); None = not a rule we know."""
    if rule_id in BUILTIN:
        return BUILTIN[rule_id]["zh"], BUILTIN[rule_id]["en"]
    r = next((r for r in load_rules() if r["id"] == rule_id), None)
    return (r["zh"], r["en"]) if r else None


def blocked(findings: list) -> list:
    return [f for f in findings if f["level"] == "block"]


def risky(findings: list) -> list:
    return [f for f in findings if f["level"] == "risk"]


def verdict(findings: list) -> str:
    return "reject" if blocked(findings) else "risk" if risky(findings) else "pass"


def rules_version() -> str:
    import hashlib
    h = hashlib.sha256(RULES_FILE.read_bytes() + b"\0" + (_flow_path.read_bytes() if _flow_path else b""))
    return h.hexdigest()[:16]


def lines(findings: list, limit: int = 30) -> list[str]:
    """One plain line per finding, author text kept out of the sentence (the excerpt is printed by the caller, fenced)."""
    out = []
    for f in findings[:limit]:
        tag = {"block": "拒绝 BLOCK", "risk": "风险 RISK"}.get(f["level"], "注意 WARN")
        out.append(f"[{tag}] {f['path']} 第 {f['line']} 行 line {f['line']}：{f['zh']} / {f['en']}")
    if len(findings) > limit:
        out.append(f"……还有 {len(findings) - limit} 处 / {len(findings) - limit} more")
    return out
