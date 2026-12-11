"""R-0101: build agentj/cloudflare_commands.txt (shipped) from the pinned cf bundle (never shipped).

  python tests/cf_commands_gen.py extract <cf>/dist > tests/fixtures/cf-1.0.0-methods.json   # once per pinned cf
  python tests/cf_commands_gen.py write                                                     # fixture → shipped table

The table is a command tree, one word per line, one space of indent per level, then the codes of a runnable command:
r read · s change (POST / PUT / PATCH / unknown) · d delete · $ spends money · k touches a token, key or secret ·
x refused by `agentj cf` (stores credentials, updates cf itself, or runs a project folder's code with the token)."""
from __future__ import annotations

import glob
import json
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
FIXTURE = HERE / "fixtures/cf-1.0.0-methods.json"
TABLE = HERE.parent / "agentj/cloudflare_commands.txt"
HEADER = "# cf 1.0.0 command tree (tests/cf_commands_gen.py); codes: r read s change d delete $ spend k credentials x refused\n"
# cf's own commands that call no generated API endpoint (src-*.mjs root registry, auth / cli / docs files)
NATIVE = {"auth login": "x", "auth logout": "x", "auth create": "x", "auth activate": "x", "auth deactivate": "x",
          "auth delete": "x", "auth list": "r", "auth whoami": "r", "auth scopes": "r", "login": "x", "whoami": "r",
          "build": "x", "deploy": "x", "dev": "x", "init": "x", "migrate": "x", "self-update": "x", "self-upgrade": "x",
          "update": "x", "complete": "r", "schema": "r", "tools": "r", "docs search": "r", "cli search": "r",
          "cli telemetry enable": "r", "cli telemetry disable": "r", "cli telemetry status": "r",
          # generated commands without a fixed HTTP method: project-folder ones are refused, the rest judged by name
          "previews deploy": "x", "containers build": "x", "containers push": "x", "workers versions create": "x",
          "workers triggers deploy": "x", "d1 migrations apply": "x", "d1 migrations create": "x",
          "d1 migrations list": "r", "observability tail": "r", "workers types": "r", "workers delete": "d",
          "containers images delete": "d", "pages deploy": "x", "containers ssh": "x", "ai run": "s",
          "durable-objects export": "s", "registrar registrations create": "$",
          # run cloudflared on this computer (it would inherit the token): use cloudflared itself
          **{f"access {w}": "x" for w in ("curl", "login", "ssh-config", "ssh-gen", "tcp", "ssh", "rdp", "smb", "token")},
          **{f"tunnels {w}": "x" for w in ("diag", "login", "quick-start", "ready", "run", "tail")}}
SPEND = {"accounts billing pay-invoice", "registrar registrations transfer-in", "accounts subscriptions create",
         "accounts subscriptions update", "zones subscriptions create", "zones subscriptions update",
         "user subscriptions update", "pay-per-use deals accept", "pay-per-use deals create",
         "billing profiles create-payment-intent", "accounts billing payment-methods create",
         "accounts billing payment-methods set-default", "accounts billing payment-methods update"}
SECRET_READS = {"tunnels token get", "mesh nodes token get", "images keys list"}     # GETs whose answer is a credential
SECRET_WORDS = {"token", "tokens", "psk", "credential", "credentials", "secret", "secrets", "key", "keys", "certificate",
                "certificates", "seed"}
NOT_SECRET = ("kv ", "tags ", "leaked-credential-checks ", "cloudforce-one credential-monitor ", "radar ")


def extract(dist: str) -> dict:
    cmd = re.compile(r"command:`([a-z0-9][a-z0-9 \-]*)`,(?:classification|recordArgs):")
    meth = re.compile(r"method:`([A-Z]+)`")
    out: dict = {}
    for f in sorted(glob.glob(dist + "/*.mjs")):
        s = pathlib.Path(f).read_text(encoding="utf-8")
        ms = list(cmd.finditer(s))
        for i, m in enumerate(ms):
            mm = meth.search(s, m.end(), ms[i + 1].start() if i + 1 < len(ms) else len(s))
            out.setdefault(m.group(1), set()).add(mm.group(1) if mm else "?")
    for k in NATIVE:
        out.setdefault(k, {"?"})
    groups = {" ".join(k.split()[:n]) for k in out for n in range(1, len(k.split()))}
    out = {k: v for k, v in out.items() if k not in groups}        # `auth`, `cli`, `docs`: groups, not commands
    bad = [k for k, v in out.items() if len(v) != 1]
    if bad:
        raise SystemExit(f"several methods for {bad[:5]}")
    return {k: next(iter(v)) for k, v in sorted(out.items())}


def code(path: str, method: str) -> str:
    if path in NATIVE:
        c = NATIVE[path]
    elif method == "?":
        raise SystemExit(f"no method and no NATIVE rule: {path}")
    else:
        c = {"GET": "r", "DELETE": "d"}.get(method, "s")
    if path in SPEND:
        c = "$" if c == "s" else c + "$"
    secret = method != "GET" and not path.startswith(NOT_SECRET) and any(
        set(w.split("-")) & SECRET_WORDS for w in path.split())
    if path in SECRET_READS:
        c = "k"
    elif secret and c != "x":
        c = ("" if c == "s" else c) + "k"
    return c


def table(methods: dict) -> str:
    tree: dict = {}
    for path, method in methods.items():
        node = tree
        for w in path.split():
            node = node.setdefault(w, {})
        node[""] = code(path, method)
    lines = []

    def walk(node, depth):
        for w in sorted(k for k in node if k):
            lines.append(" " * depth + w + (" " + node[w][""] if "" in node[w] else ""))
            walk(node[w], depth + 1)
    walk(tree, 0)
    return HEADER + "\n".join(lines) + "\n"


if __name__ == "__main__":
    if sys.argv[1:2] == ["extract"]:
        json.dump(extract(sys.argv[2]), sys.stdout, indent=0, sort_keys=True)
        sys.stdout.write("\n")
    elif sys.argv[1:2] == ["write"]:
        TABLE.write_text(table(json.loads(FIXTURE.read_text())))
    else:
        raise SystemExit(__doc__)
