"""Official Codex app-server adapter; approval and session contracts: ARCHITECTURE ADR-A70."""
from __future__ import annotations

from . import resource_policy

import asyncio
import contextlib
import json
import os
import re
import shlex
import signal
import tempfile
import time

from . import harness_dialog
from . import bg, codex_perm, compactprep, danger, humane, slash, codex_children
from . import agent as _agentmod
from .agent import LINE_LIMIT, Agent, _signal_tree
from .slash import Result
from .text import clean, clean_line, pick
from .policy_registry import harness_tool

START_WAIT = 60          # s for initialize / config / thread answers
CALL_WAIT = 60
TAIL_QUIET = 120
TAIL_TICK = 5
RATE_RETRY_TEXT = ("（Agent J 自动重试：上一次请求被服务方限流打断。请接着完成我上一条消息；已经做完的步骤不要重做。）"
                   "\n(Agent J auto-retry: the last request was cut off by a rate limit. Please finish my previous message; "
                   "do not redo steps already done.)")
_SHELLS = ("bash", "sh", "zsh", "dash")


def primary_environment(base):
    """Refresh only the selected native key names from the shared primary file before launch."""
    from . import keys
    from .peer_session import codex_user_model
    env = dict(base)
    names = set(keys.HARNESS_NAMES["codex"])
    custom = (codex_user_model(env).get("provider_table") or {}).get("env_key")
    if isinstance(custom, str):
        names.add(custom)
    managed = keys.read_env()
    env.update({k: managed[k] for k in names if k in managed})
    return env


def unwrap_shell(cmd: str) -> str:
    """Codex runs `/usr/bin/bash -lc '<command>'`: the phone (and the batch scope) see the command itself."""
    try:
        w = shlex.split(cmd)
    except ValueError:
        return cmd
    if len(w) == 3 and os.path.basename(w[0]) in _SHELLS and w[1] in ("-lc", "-c", "-l -c"):
        return w[2]
    return cmd


def _diff_sides(diff: str) -> tuple[str, str]:
    old, new = [], []
    for ln in (diff or "").splitlines():
        if ln.startswith(("---", "+++", "@@")):
            continue
        if ln.startswith("-"):
            old.append(ln[1:])
        elif ln.startswith("+"):
            new.append(ln[1:])
    return "\n".join(old), "\n".join(new)


def patch_tool(changes) -> tuple[str, dict]:
    ch = [c for c in (changes or []) if isinstance(c, dict) and isinstance(c.get("path"), str)]
    if not ch:
        return "Edit", {"file_path": "?", "old_string": "", "new_string": "（Codex 没给出改动内容）"}

    def kind(c):
        k = c.get("kind")
        return k.get("type") if isinstance(k, dict) else k
    if len(ch) == 1:
        c = ch[0]
        k, diff = kind(c), str(c.get("diff") or "")
        if k == "add":
            return "Write", {"file_path": c["path"], "content": diff}
        if k == "delete":
            return "Delete", {"file_path": c["path"]}
        old, new = _diff_sides(diff)
        mv = (c.get("kind") or {}).get("move_path") if isinstance(c.get("kind"), dict) else None
        return "Edit", {"file_path": c["path"], "old_string": old, "new_string": new + (f"\n（移动到 {mv}）" if mv else "")}
    paths = [c["path"] for c in ch]
    dele = [c["path"] for c in ch if kind(c) == "delete"]
    pick = dele[0] if dele else next((p for p in paths if danger.cred_path(p)), paths[0])
    body = "files: " + ", ".join(f"{p}（{kind(c) or '?'}）" for p, c in zip(paths, ch)) + "\n" + \
        "\n".join(str(c.get("diff") or "")[:600] for c in ch)
    if dele:
        return "Delete", {"file_path": pick, "files": paths, "detail": body[:4000]}
    return "Edit", {"file_path": pick, "old_string": "", "new_string": body[:4000]}


_MCP_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
_MCP_RUN = re.compile(r'to run tool "([^"\n]{1,128})"\?')
MCP_ARGS_MAX = 8000          # the card shows a tool call's arguments whole or not at all (M2: never a truncated detail)
MCP_OPEN_MAX = 64


def _mcp_name(x) -> bool:
    return isinstance(x, str) and bool(_MCP_NAME.fullmatch(x)) and "__" not in x


def mcp_tool_approval(p, calls: dict | None = None) -> tuple[str, dict, str, dict | None] | None:
    p = p if isinstance(p, dict) else {}
    meta = p.get("_meta") if isinstance(p.get("_meta"), dict) else {}
    schema = p.get("requestedSchema")
    if schema is None and p.get("mode") in ("openai/form", "openaiForm"):
        schema = {"type": "object", "properties": {}}
    if meta.get("codex_approval_kind") != "mcp_tool_call" or p.get("mode", "form") not in ("form", "openai/form", "openaiForm") or not isinstance(schema, dict):
        return None
    if schema.get("properties") or schema.get("required"):
        return None                                   # a real field to fill: not a plain approval
    server, m = p.get("serverName"), _MCP_RUN.search(p.get("message") if isinstance(p.get("message"), str) else "")
    named = m.group(1) if m else meta.get("tool_name")
    if isinstance(named, str) and named.startswith(f"mcp__{server}__"):
        named = named[len(f"mcp__{server}__"):]
    if not (_mcp_name(server) and _mcp_name(named)):
        return None
    turn = p.get("turnId")
    for iid, c in list((calls or {}).items()):
        if c.get("used") or c.get("server") != server or c.get("tool") != named:
            continue
        if isinstance(turn, str) and isinstance(c.get("turn"), str) and c["turn"] != turn:
            continue
        c["used"] = True
        args = c.get("arguments")
        from .policy_registry import codex_plugin_bind
        return (f"mcp__{c['server']}__{c['tool']}", (args if isinstance(args, dict) else {}), iid,
                codex_plugin_bind(c.get("plugin"), c["server"]))
    return None


def cu_access_approval(p, calls: dict | None = None) -> tuple[str, dict, dict] | None:
    """#420: the bundled Computer Use plugin asks for app / browser access (getApp / getState on Chrome…) as an empty-form
    elicitation of its own — not Codex's mcp_tool_call approval, so mcp_tool_approval() cannot bind it. It is a plain
    yes / no: a computer.control card, but only while Codex's own record shows an open call of that trusted plugin
    (the binding comes from Codex's mcpToolCall item, never from the server's message). → (tool, card input, bind)."""
    from .policy_registry import CODEX_CU_SCRIPT_OPS, CODEX_CU_SERVER, codex_plugin_bind
    p = p if isinstance(p, dict) else {}
    meta = p.get("_meta") if isinstance(p.get("_meta"), dict) else {}
    schema = p.get("requestedSchema")
    if schema is None and p.get("mode") in ("openai/form", "openaiForm"):
        schema = {"type": "object", "properties": {}}
    if meta.get("codex_approval_kind") == "mcp_tool_call" or p.get("mode", "form") not in ("form", "openai/form", "openaiForm") \
            or not isinstance(schema, dict) or schema.get("properties") or schema.get("required"):
        return None
    if p.get("serverName") != CODEX_CU_SERVER:
        return None
    turn = p.get("turnId")
    for c in reversed(list((calls or {}).values())):
        if c.get("server") != CODEX_CU_SERVER or c.get("tool") not in CODEX_CU_SCRIPT_OPS:
            continue
        if isinstance(turn, str) and isinstance(c.get("turn"), str) and c["turn"] != turn:
            continue
        bind = codex_plugin_bind(c.get("plugin"), c["server"])
        if bind is None:
            continue
        msg = p.get("message") if isinstance(p.get("message"), str) else ""
        return (f"mcp__{CODEX_CU_SERVER}__{c['tool']}", {"access_request": msg}, bind)
    return None


def elicitation_shape(p) -> dict:
    """#420: what to log about a refused elicitation — mode, field count / types, approval kind; never the values."""
    p = p if isinstance(p, dict) else {}
    schema = p.get("requestedSchema") if isinstance(p.get("requestedSchema"), dict) else {}
    props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
    meta = p.get("_meta") if isinstance(p.get("_meta"), dict) else {}
    kind = meta.get("codex_approval_kind")
    server = p.get("serverName")
    return {"mode": str(p.get("mode", "form"))[:40], "count": len(props),
            "types": sorted({str(f.get("type"))[:20] for f in props.values() if isinstance(f, dict)})[:6],
            "kind": kind[:40] if isinstance(kind, str) else None,
            "server": server[:64] if isinstance(server, str) and _mcp_name(server) else None}


MCP_TOO_BIG_WHY = "参数太长，手机卡放不下完整内容"
MCP_TOO_BIG_NOTICE = "Codex 要运行的 MCP 工具参数太长，手机上没法完整确认，已拒绝；需要的话在Agent J 主机上处理"


def mcp_args_too_big(args) -> int:
    """0 = the arguments fit the card whole; else their size (M2: refused, never shown cut)."""
    try:
        n = len(json.dumps(args, ensure_ascii=False))
    except (TypeError, ValueError):
        return 1 << 30
    return 0 if n <= MCP_ARGS_MAX else n


def perm_text(p) -> str:
    """What an `item/permissions/requestApproval` asks for (filesystem / network), for the card."""
    p = p if isinstance(p, dict) else {}
    out = []
    fs = p.get("fileSystem") if isinstance(p.get("fileSystem"), dict) else {}
    for k in ("write", "read"):
        if isinstance(fs.get(k), list) and fs[k]:
            out.append(f"{'写入' if k == 'write' else '读取'}：" + ", ".join(str(x) for x in fs[k][:10]))
    for e in fs.get("entries") or []:
        if isinstance(e, dict):
            out.append(f"{e.get('access')}：{json.dumps(e.get('path'), ensure_ascii=False)[:200]}")
    net = p.get("network") if isinstance(p.get("network"), dict) else {}
    if net.get("enabled"):
        out.append("联网")
    return "；".join(out) or json.dumps(p, ensure_ascii=False)[:400]


FULL = ("dangerFullAccess", "externalSandbox")
NET_CMDS = frozenset({"curl", "wget", "http", "https", "xh", "nc", "ncat", "netcat", "telnet", "ssh", "scp", "sftp", "ftp",
                      "ping", "dig", "nslookup", "host", "whois", "aria2c"})
POLICY_NOTICE = "这一步超出了你 Codex 自己的沙箱设置，已拒绝；要放开请在Agent J 主机上改 Codex 的设置。"
CONFIG_NOTICE = ("（你在 config.toml 顶层写了 sandbox_mode = {mode}。想让 Agent 像在终端里一样直接跑：Agent J 主机上运行 "
                 "`agentj codex-sandbox default`，再 `agentj service restart`；同一段对话也会按新设置。）")
DESKTOP_NOTICE = ("这一步超出了这条 Codex 对话在桌面 App 里设的权限（{mode}），已拒绝；要放开请在 Codex 桌面 App 里把这条对话的权限"
                  "改成「完全访问」（Full access），然后从手机重发。")


def _roots(sb: dict, cwd: str) -> list[str]:
    roots = [cwd] + [r for r in sb.get("writableRoots") or [] if isinstance(r, str)]
    if not sb.get("excludeSlashTmp"):
        roots.append("/tmp")
    if not sb.get("excludeTmpdirEnvVar") and os.environ.get("TMPDIR", "").startswith("/"):
        roots.append(os.environ["TMPDIR"])
    return [os.path.realpath(r) for r in roots]


def _inside(path: str, roots: list[str], cwd: str) -> bool:
    real = os.path.realpath(path if os.path.isabs(path) else os.path.join(cwd, path))
    parts = real.split(os.sep)
    if ".git" in parts or ".codex" in parts or ".agents" in parts:   # Codex keeps these read-only inside writable roots
        return False
    return any(real == r or real.startswith(r.rstrip(os.sep) + os.sep) for r in roots)


def beyond_sandbox(sandbox, method: str, tool: str, inp: dict, params: dict, changes, cwd: str) -> str | None:
    """None when approving this request cannot let Codex do more than its own sandbox lets it do without anyone (the card
    may be shown); else why not (declined without a card). Unknown sandbox = read-only (fail closed)."""
    sb = sandbox if isinstance(sandbox, dict) else {"type": "readOnly"}
    t = sb.get("type")
    if t in FULL:
        return None                                     # the human's Codex may already do everything: an approval adds nothing
    net = bool(sb.get("networkAccess") is True or (isinstance(sb.get("networkAccess"), str) and sb["networkAccess"] == "enabled"))
    if method == "item/permissions/requestApproval":
        return "要求放宽 Codex 的沙箱"
    if method == "item/fileChange/requestApproval":
        if t != "workspaceWrite":
            return "Codex 的沙箱是只读的，不能改文件"
        roots = _roots(sb, cwd)
        paths = [c.get("path") for c in changes or [] if isinstance(c, dict)]
        if not paths or not all(isinstance(x, str) and _inside(x, roots, cwd) for x in paths):
            return "改动的文件不在 Codex 沙箱允许写的目录里"
        return None
    if method == "item/commandExecution/requestApproval":
        if params.get("kind") == "writeStdin":
            return "向正在运行的命令输入（沙箱外）"
        if isinstance(params.get("networkApprovalContext"), dict) or params.get("additionalPermissions"):
            return "要求联网或额外权限"
        cmd = inp.get("command") if isinstance(inp.get("command"), str) else ""
        ok, _ = danger.readonly("Bash", {"command": cmd})
        if not ok:      # an approved command runs outside the sandbox: only one that just reads stays within its power
            return "批准后命令会在 Codex 沙箱外运行，而它不只是读取"
        names: list = []
        danger._bash(cmd, danger._Hits(), collect=names)
        if not net and any(getattr(x, "name", "") in NET_CMDS for x in names):
            return "Codex 的沙箱不允许联网"
        return None
    return "未知请求"


def question_card(qs) -> list | None:
    """Codex `item/tool/requestUserInput` questions → the §10.7 card (single choice each), or None when the phone cannot
    answer it: a secret question, one without options, or anything over the card's limits."""
    from .approvals import norm_questions
    if not isinstance(qs, list) or not qs:
        return None
    raw, ids = [], set()
    for q in qs:
        if not isinstance(q, dict) or q.get("isSecret") or not isinstance(q.get("id"), str) or q["id"] in ids \
                or not isinstance(q.get("options"), list) or not q["options"]:
            return None
        if not all(isinstance(o, dict) for o in q["options"]):
            return None      # P33-X04: never drop an entry — the card's option k must be exactly the request's option k
        ids.add(q["id"])
        raw.append({"question": q.get("question"), "header": q.get("header") or "", "multiSelect": False,
                    "options": [{"label": o.get("label"), "description": o.get("description") or ""} for o in q["options"]]})
    card = norm_questions(raw)
    return card if card is not None and len(card) == len(qs) else None


CODEX_TOOL_ITEMS = {"commandExecution": "Bash", "fileChange": "Edit", "mcpToolCall": "tool", "dynamicToolCall": "tool",
                    "webSearch": "WebSearch", "imageView": "Image"}

CODEX_NOT_OUTPUT = ("userMessage", "reasoning")


def codex_output(method: str, p: dict) -> bool:
    """P230: is this app-server notification (already known to be on our thread) the model's own output? The first
    `item/agentMessage/delta`, or an item started / completed that is not the owner's message or reasoning (agentMessage,
    commandExecution, fileChange, mcpToolCall, webSearch …)."""
    if method == "item/agentMessage/delta":
        return True
    if method in ("item/started", "item/completed"):
        it = p.get("item") if isinstance(p.get("item"), dict) else {}
        return it.get("type") in ("agentMessage", "commandExecution", "fileChange", "mcpToolCall", "dynamicToolCall", "webSearch", "imageView")
    return False


class RPCError(Exception):
    def __init__(self, err):
        super().__init__(json.dumps(err, ensure_ascii=False)[:4000])
        self.err = err if isinstance(err, dict) else {}


def start_probe(st, cfg: dict, limit: float = 150, *, clock=time.monotonic) -> dict | None:
    from . import olares_probe
    if olares_probe.required():
        return olares_probe.run('start', 'codex', cfg.get('model'), limit, cfg=cfg)
    if not os.path.isdir(d := str(cfg.get("dir") or "")):
        return None
    import selectors
    import subprocess
    import tempfile
    from . import fence, preferences, proxy
    from .bots import native
    from .bots.store import BotError
    try:
        argv = [native.executable("codex", os.environ), "app-server"]
        try:
            prefs = preferences.validate(preferences.read()[1])
        except Exception:  # noqa: BLE001
            prefs = preferences.defaults()
        env = proxy.environment(primary_environment(os.environ), prefs)
        if cfg.get("session_mode") != "shared" and cfg.get("fence", True):
            if fence.problem(st, d):
                return None
            argv = fence.wrap(st, argv, d, allow_docker=cfg.get("docker", False))
        elif cfg.get("session_mode") != "shared":
            argv = fence.ro_wrap(st, argv, d, allow_docker=cfg.get("docker", False))
        env = fence.launch_environment(env, cfg.get("docker", False), "codex")
        err = tempfile.TemporaryFile()
        p = subprocess.Popen(argv, cwd=d, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err,
                             start_new_session=True)
    except (BotError, OSError, ValueError):
        return {"secs": 0, "reason": "start_failed"}
    t0, buf, out = clock(), b"", {}
    steps = (("initialize", {"clientInfo": {"name": "agentj", "title": "Agent J", "version": "1"}, "capabilities": {}}),
             ("config/read", {"cwd": d}), ("thread/start", {"cwd": d, "ephemeral": True}))
    try:
        with selectors.DefaultSelector() as sel:
            sel.register(p.stdout, selectors.EVENT_READ)
            for i, (method, params) in enumerate(steps, 1):
                p.stdin.write((json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": params}) + "\n").encode())
                p.stdin.flush()
                answer = None
                while answer is None:
                    left = t0 + limit - clock()
                    if left <= 0:
                        out["reason"] = "start_timeout"
                        return out
                    if sel.select(min(1.0, left)):
                        raw = os.read(p.stdout.fileno(), 65536)
                        if not raw:
                            raise OSError("exited")
                        *lines, buf = (buf + raw).split(b"\n")
                        for line in lines:
                            with contextlib.suppress(ValueError):
                                m = json.loads(line)
                                if isinstance(m, dict) and m.get("id") == i and "method" not in m:
                                    answer = m
                if "error" in answer:
                    if i == 3 and "ephemeral" in json.dumps(answer["error"]).lower():
                        return None
                    raise OSError("refused")
                if i == 1:
                    p.stdin.write(b'{"jsonrpc":"2.0","method":"initialized"}\n')
                    p.stdin.flush()
            return out
    except (OSError, ValueError):
        out["reason"] = "start_failed"
        return out
    finally:
        out["secs"] = round(clock() - t0, 1)
        with contextlib.suppress(OSError):
            os.killpg(p.pid, signal.SIGKILL)
        p.wait()
        for f in (p.stdin, p.stdout):
            f.close()
        err.seek(0)
        last = [ln for ln in err.read()[-2000:].decode("utf-8", "replace").splitlines() if ln.strip()][-1:]
        err.close()
        if out.get("reason") and last:
            out["err"] = _agentmod.codex_failure(last[0], None)[0]


class CodexAgent(Agent):
    """One long-lived `codex app-server`; one thread per conversation; approvals to the phone."""
    kind = "codex"
    said, last_note, tail_cut = False, 0.0, None
    turn_review, steer_off, steer_n = False, None, 0
    owner_thread = True
    narrowed_sb, sent_sandbox, turn_source = None, None, None

    def __init__(self, host, cfg: dict, persist: bool = True, research: bool = False):
        if not persist:
            cfg = dict(cfg)
            cfg["_workflow_ceo"] = True
        super().__init__(host, cfg)
        self.proc: asyncio.subprocess.Process | None = None
        self.failed_start = False
        self.persist, self.research = persist, research        # a scheduled run: a throw-away thread, read-only when research
        self.n = 0
        self.waits: dict[int, asyncio.Future] = {}
        self.pending: dict = {}                                # server request id → "gone" future (resolved elsewhere)
        self.items: dict[str, dict] = {}                       # item id → item (fileChange changes for the card)
        self.tid: str | None = None                            # the thread loaded in this app-server
        self.thread: dict = {}                                 # what thread/start|resume answered (model, sandbox, policy)
        self.turn_id: str | None = None
        self.turn_done: asyncio.Event | None = None
        self.turn_status: dict = {}
        self.usage: dict | None = None                         # last thread/tokenUsage/updated for self.tid
        self.rate: dict | None = None                          # last account/rateLimits/updated
        self.version = ""
        self.human: dict = {}                                  # config/read: approval_policy, approvals_reviewer, sandbox_mode
        self.err_tail = ""
        self.collect: list | None = None                       # run_once: texts are collected, not sent
        self.quiet = False                                     # compaction: no text to the phone
        self.tasks: set[asyncio.Task] = set()
        self.unavailable_models: set[str] = set()  # native account rejection; survives model refresh/reconnect
        self.open_items: set[str] = set()
        self.said = False
        self.last_note = 0.0
        self.tail_cut: str | None = None
        self.rate_retry: str | bool | None = False
        self.rate_retried = False
        self.thread_at: float | None = None                    # when self.tid was loaded (config.toml staleness)

    def provider(self) -> dict | None:
        """P309: the provider the loaded thread really uses (Codex's own answer first, then config.toml)."""
        try:
            if self.cfg.get('_agentsrelay_provider') is not None:
                from .agentsrelay_dispatch import pinned_profile
                from urllib.parse import urlsplit
                return {'id': 'agentsrelay', 'host': urlsplit(pinned_profile(self.cfg['_agentsrelay_provider']).base_url).hostname, 'relay': True}
            return codex_perm.provider(self.thread.get("modelProvider") or self.human.get("model_provider"))
        except Exception:  # noqa: BLE001 — a notice must never fail on this
            return None

    def config_stale(self) -> bool:
        at = getattr(self, "thread_at", None)
        try:
            return bool(at and self.tid and codex_perm.config_path().stat().st_mtime > at)
        except OSError:
            return False

    def failure(self, text: str) -> tuple[str, str, str | None]:
        return _agentmod.codex_failure(text, self.cur_model(), getattr(self.host, "lang", "zh"), self.provider(),
                                       self.config_stale(), bool(getattr(self, "rate_retried", False)))

    def fail_notice(self, text: str) -> None:
        from . import fallback
        if fallback.credit_low(text):
            self._auth_signal(fallback.API_CREDIT_LOW)
            super().fail_notice(fallback.API_CREDIT_LOW)
            return
        kind, notice, blocked = self.failure(text)
        fn = getattr(self.host, "auth_rescue", None)
        if fn is not None and kind in ("auth", "quota", "usage", "rate") and not self.cfg.get("_workflow_ceo"):
            try:
                fn.signal("codex", {"auth": "login", "quota": "balance", "usage": "rate_limit", "rate": "rate_limit"}[kind])
            except Exception:  # noqa: BLE001
                pass
        if kind == "model" and blocked and slash.MODEL_RE.fullmatch(blocked):
            self.unavailable_models.add(blocked)
            for m in self.models_cache:
                m["disabled"] = m["id"] in self.unavailable_models
            fn = getattr(self.host, "models_changed", None)
            if fn:
                fn()
        self.fail_kind = kind               # R-0109 R1: the raw type, not the notice, decides the Default Agent signal
        super().fail_notice(notice)
        if kind == "usage" and not getattr(self, "_quota_no_replay", False):
            from . import quota_resume
            with contextlib.suppress(Exception):
                quota_resume.main_hit(self, "codex", text)

    def is_down(self) -> bool:
        return self.failed_start

    def session_open(self) -> bool:
        return self.tid is not None

    def err_kind(self) -> str | None:
        """P312: codex_failure's fixed kind of the last stderr line (never the line itself)."""
        last = self._last_err()
        if not last:
            return None
        return _agentmod.codex_failure(last, None)[0]

    def argv(self) -> list[str]:
        argv = [_agentmod._bin("AGENTJ_CODEX_BIN", "codex") or "codex", "app-server"]
        if self.cfg.get('_agentsrelay_provider') is not None:
            from .agentsrelay_dispatch import provider_options
            argv += provider_options(self.cfg['_agentsrelay_provider'])
        channel = getattr(self, '_control_channel', None)
        if channel:
            from . import shared_hook
            command = shared_hook.settings(channel.path, ('PreToolUse',))['hooks']['PreToolUse'][0]['hooks'][0]['command']
            argv += ['-c', 'hooks.PreToolUse=[{ hooks = [{ type = "command", command = '+json.dumps(command)+', timeout = 180 }] }]']
        return argv

    async def _prepare_control_paths(self):
        # Shared adapters already own their additive pre-execution channel.
        if hasattr(self, 'risk_channel') or getattr(self, '_control_channel', None):
            return
        from . import shared_hook, shared_risk
        guard = shared_risk.NativePathGuard(self)
        self.host.st.perm_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        directory = tempfile.mkdtemp(prefix='control-', dir=self.host.st.perm_dir)
        channel = shared_hook.Channel(guard, shared_hook.channel_path(directory, 'codex'))
        await channel.start()
        self._control_channel = channel

    async def _stop_control_paths(self):
        channel = getattr(self, '_control_channel', None)
        if channel:
            await channel.stop()
            with contextlib.suppress(OSError):
                channel.path.parent.rmdir()
            self._control_channel = None

    async def _protected_hook_config(self):
        channel = getattr(self, '_control_channel', None)
        if not channel:
            return None
        from . import shared_hook
        listing = await self.call('hooks/list', {'cwds': [self.cfg['dir']]})
        command = shared_hook.settings(channel.path, ('PreToolUse',))['hooks']['PreToolUse'][0]['hooks'][0]['command']
        trusted = {}
        for entry in (listing or {}).get('data', []):
            if os.path.realpath(entry.get('cwd', '')) != os.path.realpath(self.cfg['dir']):
                continue
            for hook in entry.get('hooks', []):
                if (hook.get('command') == command and hook.get('handlerType') == 'command'
                        and hook.get('eventName') == 'preToolUse' and hook.get('enabled')
                        and hook.get('currentHash') and hook.get('key')):
                    trusted[hook['key']] = {'trusted_hash': hook['currentHash']}
        if not trusted:
            raise RPCError({'message': 'Agent J protected-path PreToolUse hook unavailable'})
        return {'hooks.state': trusted}

    def submit(self, text) -> None:
        """0269-w2-steer (#471): an owner's message during the owner's running turn goes into it (codex_steer), else queued."""
        from . import codex_steer
        why = codex_steer.eligible(self, text)
        if why is not None and getattr(text, "sid", None) is not None:
            text.steer_why = "no_turn" if why == "turn_not_owner" and self.cur_send is None else why
        if why is None:
            self.steer_n += 1
            self._bg(codex_steer.steer_or_queue(self, text, super().submit))
        elif self.steer_n:
            self._bg(codex_steer.after_steers(self, text, super().submit))
        else:
            super().submit(text)
        if why == "behind_queue":
            self.steer_queued()

    def steer_queued(self) -> None:
        from . import codex_steer
        if self.steer_n or codex_steer.drainable(self):
            self._bg(codex_steer.drain(self))

    def _bg(self, coro) -> None:
        t = asyncio.create_task(codex_children.wrap(self, coro))
        self.tasks.add(t)
        t.add_done_callback(self.tasks.discard)
        t.add_done_callback(lambda t: t.cancelled() or t.exception() is None or
                            bg.swallowed(bg.host_log(self.host), "bg_task_failed", t.exception(), why="codex", every=0))

    # ------------------------------------------------ JSON-RPC
    def _send(self, obj: dict) -> None:
        p = self.proc
        if p is None or p.stdin is None or p.returncode is not None:
            raise ConnectionError("codex app-server is not running")
        p.stdin.write((json.dumps(obj, ensure_ascii=False) + "\n").encode())

    async def call(self, method: str, params: dict, timeout: float = CALL_WAIT):
        profile = self.cfg.get('_agentsrelay_provider')
        if profile is not None and method in ('thread/start', 'thread/resume'):
            from .agentsrelay_dispatch import rpc_options
            params = rpc_options(profile, params)
        if profile is not None and method == 'turn/start':
            if self.thread.get('modelProvider') != profile.id:
                raise RPCError({'message': 'Relay provider receipt mismatch; no turn started'})
            params = {k:v for k,v in params.items() if k not in ('modelProvider', 'model_provider', 'config', 'configOverrides', 'config_overrides')}
            params['model'] = profile.model
        self.n += 1
        i = self.n
        f = asyncio.get_running_loop().create_future()
        self.waits[i] = f
        try:
            self._send({"jsonrpc": "2.0", "id": i, "method": method, "params": params})
            await self.proc.stdin.drain()
            m = await asyncio.wait_for(f, timeout)
        finally:
            self.waits.pop(i, None)
        if "error" in m:
            raise RPCError(m["error"])
        return m.get("result")

    def _answer(self, rid, result: dict | None = None, error: dict | None = None) -> None:
        with contextlib.suppress(ConnectionError, OSError, RuntimeError):
            self._send({"jsonrpc": "2.0", "id": rid, **({"error": error} if error else {"result": result})})

    # ------------------------------------------------ start
    def initialize_capabilities(self): return {"experimentalApi": True} if getattr(self, "_control_channel", None) else {}

    async def _spawn(self) -> bool:
        self.image_home = None  # #558: an old process/account cannot lend its generated folder
        if not _agentmod._bin("AGENTJ_CODEX_BIN", "codex"):
            self.failed_start = True
            from .startup_help import guidance
            self.fail_notice("后台环境里没找到 Codex（codex 命令）/ Codex executable missing in the background environment.\n" +
                             guidance("codex", "launch", getattr(self.host, "lang", "zh")))
            return False
        if self.start_refused():
            self.failed_start = True
            return False
        await self._prepare_control_paths()
        command = self.argv()
        from . import codex_npm
        managed = await asyncio.to_thread(codex_npm.launch, command[0]) if self.kind == "codex" else None
        if managed is not None:
            command[0] = managed[0]
        argv = await self.authorized_launch_argv(command)
        if argv is None:
            self.failed_start = True
            return False
        from .proxy import environment
        from . import fence
        env = environment(primary_environment(os.environ) if self.kind == "codex" else os.environ, self.host.preferences)
        from .agentsrelay_dispatch import native_model_key
        model_key = native_model_key(self.cfg)
        if self.cfg.get("_workflow_ceo"):
            env = fence.auxiliary_environment(env, self.kind, extra_keep=("AGENTJ_PERM_SOCK", "AGENTJ_PERM_CLAIM", "AGENTJ_PERM_WAIT", "OPENCODE_SERVER_PASSWORD", "OPENCODE_SERVER_USERNAME", "OPENCODE_CONFIG_CONTENT"), host_state=self.host.st, native_model_key=model_key)
        env = fence.launch_environment(env, self.cfg.get("docker", False), self.kind, native_model_key=model_key)
        if managed is not None:
            # The npm launcher strips previous package-manager markers before it starts Codex.
            for marker in ("NPM", "BUN", "PNPM", "VITE_PLUS"):
                env.pop("CODEX_MANAGED_BY_" + marker, None)
            env.update(managed[1])
        from .static_shell import interpreter_env
        self.approval_env = interpreter_env(env)
        try:
            self.proc = p = await asyncio.create_subprocess_exec(*resource_policy.work_argv(argv), cwd=self.cfg["dir"], env=env,
                                                               stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                                                               stderr=asyncio.subprocess.PIPE, limit=LINE_LIMIT,
                                                               start_new_session=True)
        except OSError as e:
            self.failed_start = True
            self.host.st.log("agent_prepare_fail", agent=self.kind, phase="launch", reason=type(e).__name__)
            from .startup_help import guidance
            self.fail_notice(guidance("codex", "launch", getattr(self.host, "lang", "zh")))
            return False
        from .peer_session import _codex_home
        self.image_home = os.path.realpath(_codex_home(env))  # actual successful child launch, never UI/account guesses
        from . import workflow_mail
        workflow_mail.pin_current(p)
        self.failed_start, self.err_tail, self.tid, self.thread = False, "", None, {}
        self.waits, self.pending = {}, {}                      # this process's calls / open cards (its reader fails them)
        from . import codex_procs
        codex_procs.record(self.host.st, p.pid)
        self.host.st.log("agent_start", agent=self.kind, fence=self.cfg.get("fence", True))
        self._bg(self._read(p))
        self._bg(self._drain_err(p))
        try:
            init = await self.call("initialize", {"clientInfo": {"name": "agentj", "title": "Agent J",
                                                                "version": "1"}, "capabilities": self.initialize_capabilities()}, START_WAIT)
            self._send({"jsonrpc": "2.0", "method": "initialized"})
            ua = (init or {}).get("userAgent") if isinstance(init, dict) else None
            self.version = clean_line(ua.split("/", 1)[1].split(" ", 1)[0], 40) if isinstance(ua, str) and "/" in ua else ""
            cfg = await self.call("config/read", {"cwd": self.cfg["dir"]}, START_WAIT)
            c = (cfg or {}).get("config") if isinstance(cfg, dict) else None
            c = c if isinstance(c, dict) else {}
            from .model_limits import codex_context_metadata
            self.context_metadata = codex_context_metadata(c)
            self.human = {k: c.get(k) for k in ("approval_policy", "approvals_reviewer", "sandbox_mode", "model",
                                                "model_reasoning_effort", "model_provider")}
        except (RPCError, ConnectionError, OSError, asyncio.TimeoutError) as e:
            self.host.st.log("agent_prepare_fail", agent=self.kind, reason=type(e).__name__)
            await self._kill(p)
            self.failed_start = True
            last = self._last_err()
            from .startup_help import guidance
            self.fail_notice("Codex（app-server）没有启动" + (f"：{last}" if last else "。") + "\n" +
                             guidance("codex", "start_timeout" if isinstance(e, asyncio.TimeoutError) else "prepare", getattr(self.host, "lang", "zh")))
            return False
        return self.proc is p

    def policy(self) -> dict:
        from . import codex_perm
        p = {}
        sandbox, self.perm_source = codex_perm.main_sandbox(self.human.get("sandbox_mode"), self.research)
        # Do not synthesize an Agent J permission mode. Preserve the effective
        # native config; research remains the separately configured read-only run.
        reviewer = self.human.get("approvals_reviewer")
        if isinstance(reviewer, str):
            p["approvalsReviewer"] = reviewer
        native_policy = self.human.get("approval_policy")
        if self.research:
            p["approvalPolicy"] = "untrusted"
        elif isinstance(native_policy, str):
            p["approvalPolicy"] = native_policy
        if getattr(self, "owner_thread", True) or self.perm_source != "agentj":
            p["sandbox"] = sandbox
        else:
            self.perm_source = "codex"
        with contextlib.suppress(AttributeError):     # a bare namespace used as `self` in unit fixtures
            self.sent_sandbox = p.get("sandbox")
        if self.cfg.get("model"):
            p["model"] = self.cfg["model"]
        return p

    async def reload_identity(self) -> None:
        """A1: developerInstructions are sent on thread/start|resume: end the idle app-server; the next turn spawns it and
        resumes the same thread with the new identity text."""
        if self.persist:
            await self._end_proc()
            self.tid = None

    async def _thread(self) -> bool:
        """The conversation's thread loaded in this app-server (resume the stored one, else a new one)."""
        want = self.host.st.agent_session(self.kind) if self.persist else None
        if self.tid and (want == self.tid or not self.persist):
            return True
        base = {"cwd": self.cfg["dir"], **self.policy()}
        hook_config = await self._protected_hook_config()
        if hook_config:
            base["config"] = hook_config
        if self.persist and not self.cfg.get("_workflow_ceo"):
            from . import main_identity
            base["developerInstructions"] = main_identity.prompt(self.cfg)
        res = None
        if want:
            try:
                res = await self.call("thread/resume", {"threadId": want, "excludeTurns": True, **base})
            except RPCError:
                res = None
                self.host.st.set_agent_session(self.kind, None)          # gone: a fresh conversation
        if res is None:
            res = await self.call("thread/start", {**base, **({} if self.persist else {"ephemeral": True})})
        th = (res or {}).get("thread") if isinstance(res, dict) else None
        if not isinstance(th, dict) or not isinstance(th.get("id"), str):
            raise RPCError({"message": "no thread"})
        if self.persist and not self.cfg.get("_workflow_ceo"):
            main_identity.audit(self.cfg, self.kind, self.host.st, th["id"])
        self.tid = th["id"]
        self.thread = {k: res.get(k) for k in ("model", "sandbox", "approvalPolicy", "approvalsReviewer", "cwd",
                                               "reasoningEffort", "serviceTier")}
        if isinstance(th.get("modelProvider"), str):
            self.thread["modelProvider"] = th["modelProvider"]
        self.thread_at = time.time()
        self.usage = None
        if self.persist:
            self.record_session(self.tid)
            m = self.cur_model()
            self.meter(model=m, model_name=self.model_name(m), effort=self.cur_effort())
            if not getattr(self, "_native_models_cache", []):
                self._bg(self.refresh_models())
        return True

    # ------------------------------------------------ model and effort pill (§10.11): turn/start model / effort
    def cur_model(self) -> str | None:
        m = self.cfg.get("model") or self.thread.get("model") or self.human.get("model") or next(
            (x["id"] for x in getattr(self, "models_cache", []) if x.get("default") is True), None)
        return m if isinstance(m, str) and m else None

    def model_name(self, model: str | None) -> str | None:
        return super().model_name(model) or model

    def cur_effort(self) -> str | None:
        e = self.cfg.get("effort") or self.thread.get("reasoningEffort") or self.human.get("model_reasoning_effort")
        return e if isinstance(e, str) and e else None

    async def refresh_models(self) -> None:
        if self.proc is None:
            return
        try:
            res = await self.call("model/list", {}, 20)
        except (RPCError, ConnectionError, OSError, asyncio.TimeoutError):
            return
        out = []
        self._hidden_models = {m["id"] for m in (res or {}).get("data") or []
                               if isinstance(m, dict) and isinstance(m.get("id"), str) and m.get("hidden")}
        for m in (res or {}).get("data") or []:
            if not isinstance(m, dict) or not isinstance(m.get("id"), str) or m.get("hidden") or not slash.MODEL_RE.match(m["id"]):
                continue
            effs = []
            for e in m.get("supportedReasoningEfforts") or []:
                v = e.get("reasoningEffort") if isinstance(e, dict) else e
                if isinstance(v, str) and len(v) <= 16 and v not in effs:
                    effs.append(v)
            out.append({"id": clean_line(m["id"], 100), "name": clean_line(str(m.get("displayName") or m["id"]), 60),
                        "efforts": effs or None, "default": m.get("isDefault") is True, "disabled": m["id"] in self.unavailable_models})
        self.models_cache = out[:40]
        fn = getattr(self.host, "models_changed", None)
        if fn:
            fn()
        m = self.cur_model()
        self.meter(model=m, model_name=self.model_name(m))
        with contextlib.suppress(RPCError, ConnectionError, OSError, asyncio.TimeoutError):   # the quota meters, once
            res = await self.call("account/rateLimits/read", {}, 20)
            r = (res or {}).get("rateLimits") if isinstance(res, dict) else None
            if self.persist and isinstance(res, dict):
                from .codex_reset_credits import normalize
                self.meter(reset_credits=normalize(res, time.time()))
            if isinstance(r, dict):
                self.rate = r
                self.rate_meter(r)

    async def apply_model(self, model: str | None, effort: str | None, default: bool = False) -> str | None:
        """Codex keeps a turn's model / effort for the turns after it, so "default" sends the human's own configured values
        (config/read) once with the next turn/start."""
        target = self.human.get("model") if default else model
        if (target or self.cur_model()) in self.unavailable_models:
            return "unsupported"
        if default:
            self.revert = {"model": self.human.get("model"), "effort": self.human.get("model_reasoning_effort")}
        return await super().apply_model(model, effort, default)

    async def _ready(self) -> bool:
        p = self.proc
        if p is not None and getattr(p, "_agentj_requested_stop", False) is True:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(p.wait(), 9)
            if self.proc is p:
                self.proc = None
        if self.proc is None and _agentmod.estopped(self.host):
            if self.cur_send is not None:
                _agentmod.drop_stopped(self.host, self.cur_send)
            return False
        if self.proc is None and not await self._spawn():
            return False
        try:
            return await self._thread()
        except (RPCError, ConnectionError, OSError, asyncio.TimeoutError) as e:
            self.fail_notice(f"Codex 没能打开这段对话（{clean(str(e), 4000) or type(e).__name__}）。")
            return False

    # ------------------------------------------------ the process
    def _last_err(self) -> str:
        t = self.err_tail.strip()
        return clean(t.splitlines()[-1], 200) if t else ""

    async def _drain_err(self, p) -> None:
        with contextlib.suppress(Exception):
            while line := await p.stderr.readline():
                self.err_tail = (self.err_tail + line.decode("utf-8", "replace"))[-2000:]

    async def _read(self, p) -> None:
        """Audit 11-22 N-H5 (chairman C), the rule of ClaudeAgent._read. Before, ANY exception — our handler's for one
        message, or the stream's — left this loop and then waited for an app-server that was still alive with nobody
        reading its stdout: the turn (the main one or a dispatched job's) hung.
        - our handler fails on one message: logged (rate-limited), the message is skipped, the turn takes the
          external-read mark, the loop keeps draining. The turn it happened in is never reported `completed`;
        - what cannot be skipped — a request the app-server waits on us for, this thread's `turn/completed`, a mark
          that cannot be set — and a failure of the reader itself: the process tree is ended and the turn reported
          failed (turn_status is not `completed`: a dispatched job is not a success)."""
        waits, pending = self.waits, self.pending
        broken = False
        try:
            while line := await p.stdout.readline():
                try:
                    m = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(m, dict):
                    continue
                try:
                    if "method" in m and "id" in m:
                        self._on_request(m)
                    elif "id" in m:
                        f = self.waits.get(m.get("id"))
                        if f and not f.done():
                            f.set_result(m)
                    elif isinstance(m.get("method"), str):
                        self._busy(m["method"], m.get("params") if isinstance(m.get("params"), dict) else {})
                        self._on_note(m["method"], m.get("params") if isinstance(m.get("params"), dict) else {})
                except Exception as e:  # noqa: BLE001
                    bg.swallowed(bg.host_log(self.host), "agent_event_failed", e, why="codex")
                    from . import trust_taint
                    td = self.turn_done
                    in_turn = self.turn_proc is p and td is not None and not td.is_set()
                    if in_turn:
                        self._skipped_turn = td
                    params = m.get("params") if isinstance(m.get("params"), dict) else {}
                    ends = in_turn and m.get("method") == "turn/completed" and params.get("threadId") == self.tid
                    trust_taint.mark_skipped(self)
                    if ("method" in m and "id" in m) or ends:
                        broken = True
                        await self._kill(p)
                        break
                td = self.turn_done
                if (td is not None and td.is_set() and self.__dict__.get("_skipped_turn") is td
                        and self.turn_status.get("status") == "completed"):
                    self.turn_status = {**self.turn_status, "status": "incomplete"}    # an event of it was skipped
                    self._skipped_turn = None
                    self.host.st.log("agent_turn_incomplete", agent=self.kind, reason="skipped_event")
        except Exception as e:  # noqa: BLE001 — P192 (B18): the app-server link ends here; say so in host.log
            bg.swallowed(bg.host_log(self.host), "agent_read_failed", e, why="codex")
            broken = True
            await self._kill(p)       # H7: never leave it writing into a pipe nobody reads
        code = await p.wait()
        if self.proc is p or self.proc is None:
            self._busy(None, None)
        from . import codex_procs
        codex_procs.forget(self.host.st, p.pid)
        self.host.st.log("agent_exit", agent=self.kind, status=code)
        if self.proc is p:
            self.proc, self.tid = None, None
        quiet = p in self.ended
        self.ended.discard(p)
        for f in list(waits.values()):
            if not f.done():
                f.set_exception(ConnectionError("codex app-server exited"))
        for f in list(pending.values()):                 # every open card is withdrawn (agent_gone)
            if not f.done():
                f.set_result(True)
        if self.turn_proc is p and self.turn_done and not self.turn_done.is_set():
            if broken and not self.halting:        # we ended it ourselves (`quiet`), but this turn did fail — say so
                self.turn_status = {}
                self.fail_notice(pick(getattr(self.host, "lang", "zh"),
                                      "Agent J 读不下去 Codex 的输出，这一轮已安全停下，没有继续执行。可以重新发一次。",
                                      "Agent J could not read Codex's output, so this turn was stopped safely and "
                                      "nothing further ran. You can send it again."))
            elif not quiet and not self.halting:
                last = self._last_err()
                self.fail_notice(f"Codex 退出了（{code}）" + (f"：{last}" if last else ""))
            self.turn_done.set()

    async def _kill(self, p) -> None:
        if self.proc is p:
            self.proc, self.tid = None, None
        self.ended.add(p)
        if p.returncode is None:
            with contextlib.suppress(Exception):
                p.stdin.close()
            _signal_tree(p, signal.SIGTERM)
            with contextlib.suppress(Exception):
                await asyncio.wait_for(p.wait(), 5)
            _signal_tree(p, signal.SIGKILL)
        from . import codex_procs                      # ended on purpose (stop / turn end): no longer a possible leftover
        codex_procs.forget(self.host.st, p.pid)

    # ------------------------------------------------ notifications
    def busy_scope(self) -> str:
        return ("shared-" if self.__class__.__name__.startswith("Shared") else "") + self.kind

    def _busy(self, method, p) -> None:
        b = getattr(self.host, "busy", None)
        if b is None or self.cfg.get("_workflow_ceo") or self.research:
            return
        with contextlib.suppress(Exception):
            b.set_context(self.busy_scope(), harness="codex", cwd=self.cfg.get("dir"), pid=getattr(getattr(self, "proc", None), "pid", None))
            b.session_gone(self.busy_scope()) if method is None else b.codex_event(method, p, self.busy_scope())

    async def refresh_busy(self):
        """Reconcile native child IDs even if a terminal notification was lost; never read conversation turns."""
        b = getattr(self.host, "busy", None)
        if b is None:
            return
        scope, proc = self.busy_scope(), getattr(self, "proc", None)
        for key, value in list(b.mem.items()):
            if value.get("session") != scope or ":th:" not in key:
                continue
            try:
                result = await self.call("thread/read", {"threadId": key.split(":th:", 1)[1], "includeTurns": False}, timeout=2)
            except (RPCError, ConnectionError, OSError, asyncio.TimeoutError):
                # Unverifiable is not proof of completion, but cannot remain on the verified list.
                value.pop("pid", None)
                continue
            if proc is not self.proc or b.mem.get(key) is not value:
                continue
            thread = (result or {}).get("thread") or {}
            status = thread.get("status") or {}
            if status.get("type") in ("idle", "notLoaded", "systemError"):
                b.stop(key, outcome="unknown", end_reason={"idle": "thread_idle", "notLoaded": "thread_not_loaded"}.get(status["type"], "thread_error"))
            elif status.get("type") == "active" and proc is not None:
                value["pid"] = proc.pid
                b.annotate(key, model=thread.get("model"), effort=thread.get("reasoningEffort"))

    def _emit(self, text: str) -> None:
        if self.collect is not None:
            self.collect.append(text)
        elif not self.quiet:
            self.host.agent_text(text)

    def _on_note(self, method: str, p: dict) -> None:
        codex_children.note(self, method, p)
        if p.get("threadId") in (None, self.tid) and (method.startswith("item/") or method.startswith("turn/")):
            self._quota_evidence = True
        th = p.get("threadId")
        self.touch()
        if th is not None and th == getattr(self, "tid", None) and getattr(self, "collect", None) is None and not getattr(self, "quiet", False) and codex_output(method, p):
            self.first_output()
        self.last_note = time.monotonic()
        if method == "item/started" or method == "item/completed":
            it = p.get("item") if isinstance(p.get("item"), dict) else {}
            if th == self.tid and it.get("type") == "commandExecution":
                from . import browser_login_native
                browser_login_native.note(self, method, p, it)
            if method == "item/completed":
                from . import trust_taint             # S2/S3: the served thread's and its child threads' completed items
                trust_taint.observe_codex(self, it)
            if th == self.tid:
                tool = CODEX_TOOL_ITEMS.get(it.get("type"))
                if tool and method == "item/started":
                    self.use_phase("tool", it.get("tool") if tool == "tool" else tool)
                elif tool or it.get("type") in ("agentMessage", "reasoning"):
                    self.use_phase("gen")
            if th == self.tid and isinstance(it.get("id"), str):
                open_items = self.__dict__.setdefault("open_items", set())
                if method == "item/started":
                    open_items.add(it["id"])
                else:
                    open_items.discard(it["id"])
                    if it.get("type") == "agentMessage":
                        self.said = True
            if isinstance(it.get("id"), str) and it.get("type") == "mcpToolCall" and th == self.tid:
                calls = self.__dict__.setdefault("mcp_open", {})      # M2: Codex's own record of the call it may ask about
                if method == "item/started" and it.get("status", "inProgress") == "inProgress" \
                        and _mcp_name(it.get("server")) and _mcp_name(it.get("tool")):
                    calls[it["id"]] = {"server": it["server"], "tool": it["tool"], "arguments": it.get("arguments"),
                                       "turn": p.get("turnId") if isinstance(p.get("turnId"), str) else None,
                                       "plugin": it.get("pluginId") if isinstance(it.get("pluginId"), str) else None}
                    while len(calls) > MCP_OPEN_MAX:
                        calls.pop(next(iter(calls)))
                else:
                    calls.pop(it["id"], None)
            if it.get("type") == "commandExecution" and th == self.tid and getattr(self.host, "peers", None) is not None:
                cmd, cwd = it.get("command"), it.get("cwd")
                shell = None
                if (it.get("source") in ("agent", "unifiedExecStartup") and isinstance(cmd, str)
                        and isinstance(cwd, str) and os.path.isabs(cwd)):
                    shell = (unwrap_shell(cmd), os.path.abspath(cwd))
                broker = self.host.peers.xfer.broker
                native = (th, p.get("turnId"))
                if method == "item/started":
                    from . import feedback_native
                    feedback_native.codex_started(self, p, it)
                    broker.observe_shell_start(it.get("id"), native, shell if it.get("status") == "inProgress" else None)
                else:
                    exitcode = it.get("exitCode")
                    broker.complete(it.get("id"), it.get("status") == "completed" and type(exitcode) is int and exitcode == 0,
                                    it.get("aggregatedOutput"), native=native, native_shell=shell)
            if isinstance(it.get("id"), str) and it.get("type") in ("fileChange", "commandExecution"):
                self.items[it["id"]] = it
                if len(self.items) > 500:
                    self.items.pop(next(iter(self.items)))
            if method == "item/completed" and it.get("type") == "agentMessage" and th == self.tid \
                    and isinstance(it.get("text"), str) and it["text"].strip():
                self._emit(it["text"])
            elif method == "item/completed" and it.get("type") == "contextCompaction" and th == self.tid:
                self._auto_compacted(p.get("turnId"))
        elif method == "thread/compacted" and th == self.tid:     # the older form of the same event (still sent by some)
            self._auto_compacted(p.get("turnId"))
        elif method == "turn/started" and th == self.tid:
            hb = getattr(getattr(self, 'host', None), 'heartbeat', None)
            if hb is not None:
                hb.usage.codex_base = (self.usage or {}).get('total')
            self.usage = None
            self.use_base = getattr(self, "use_total", None) if getattr(self, "use_tid", None) == self.tid else None
            if not self.research and self.persist:
                self.meter(ctx=None)  # a new turn/model must not retain an old percentage
            t = p.get("turn") if isinstance(p.get("turn"), dict) else {}
            if isinstance(t.get("id"), str):
                self.turn_id = t["id"]
        elif method == "turn/completed" and th == self.tid:
            t = p.get("turn") if isinstance(p.get("turn"), dict) else {}
            if self.tail_cut is not None and t.get("id") == self.tail_cut:
                self.tail_cut = None
                return
            self.turn_status = t
            if isinstance(t.get("model"), str) and slash.MODEL_RE.fullmatch(t["model"]):
                self.thread["model"] = t["model"]
                mid = self.cur_model()
                self.meter(model=mid, model_name=self.model_name(mid))
            if t.get("status") == "failed" and not self.halting:
                e = t.get("error") if isinstance(t.get("error"), dict) else {}
                m = e.get("message")
                info = e.get("codexErrorInfo")
                more = e.get("additionalDetails")
                tail = ("\n" + json.dumps(info, ensure_ascii=False)[:500] if isinstance(info, (str, dict)) and info else "") + \
                       ("\n" + clean(more, 1000) if isinstance(more, str) and more.strip() else "")
                why = "Codex 这一轮没有正常完成" + (f"：{clean(m, 4000)}" if isinstance(m, str) and m else "。") + tail
                # #398: turn/completed proves acceptance. Even a rate/quota failure
                # may have side effects; never submit another turn on its behalf.
                self.rate_retry = False
                from . import fallback
                self._quota_completed = info in ("usageLimitExceeded", "usage_limit_reached") and not fallback.credit_low(why)
                desk = getattr(self.host, "failover", None)
                if self._quota_completed and desk:
                    desk.quota(self, {"at": None})
                self.fail_notice(why)
            if self.turn_done:
                self.turn_done.set()
        elif method == "thread/tokenUsage/updated" and th == self.tid:
            self.usage = p["tokenUsage"] if isinstance(p.get("tokenUsage"), dict) else {}
            if isinstance(self.usage.get("total"), dict):
                from . import usage as use_mod
                measured = use_mod.tokens_codex(self.usage["total"])
                if getattr(self, "use_base", None) is None:
                    self.use_base = use_mod.sub_tokens(measured, use_mod.tokens_codex(self.usage.get("last")))
                self.use_total, self.use_tid = measured, self.tid
                m, tier = self.cur_model(), self.thread.get("serviceTier")    # the tier Codex resolved, priced apart
                m = m + ":" + tier if m and isinstance(tier, str) and tier.isalpha() and tier != "default" else m
                self.use_put("codex:" + str(self.turn_id or ""), use_mod.sub_tokens(measured, self.use_base), None, m)
            from .heartbeat_check import sample
            total, last = self.usage.get('total') or {}, self.usage.get('last') or {}
            hb = getattr(getattr(self, 'host', None), 'heartbeat', None)
            if hb is not None and hb.usage.active:
                base = getattr(hb.usage, 'codex_base', None)
                if not isinstance(base, dict):
                    base = {k: total[k] - last[k] for k in ('inputTokens', 'outputTokens')
                            if type(total.get(k)) is int and type(last.get(k)) is int}
                    hb.usage.codex_base = base
                inp, out = total.get('inputTokens'), total.get('outputTokens')
                sample(self, 'codex_total', inp - base['inputTokens'] if type(inp) is int and 'inputTokens' in base else None,
                       out - base['outputTokens'] if type(out) is int and 'outputTokens' in base else None)
            used = (self.usage.get("last") or {}).get("totalTokens") if isinstance(self.usage.get("last"), dict) else None
            from .model_limits import codex_context_limit
            win = codex_context_limit(self.cur_model(), self.usage.get("modelContextWindow"), getattr(self, 'context_metadata', None))
            if not self.research and self.persist:
                self.meter(ctx={"used": used, "max": win, "session_id": self.tid,
                                "model_id": self.cur_model(), "at": time.time()}
                           if type(used) is int and used >= 0 and type(win) is int and win > 0 else None)
        elif method == "account/rateLimits/updated":
            if isinstance(p.get("rateLimits"), dict):
                self.rate = p["rateLimits"]
                self.rate_meter(self.rate)
        elif method == "error" and th == self.tid and not p.get("willRetry") and not self.halting:
            e = p.get("error") if isinstance(p.get("error"), dict) else {}
            if isinstance(e.get("message"), str):
                self.host.st.log("agent_error", agent=self.kind)
        elif method == "account/updated":
            self.unavailable_models.clear()
            self._bg(self.refresh_models())
        elif method == "serverRequest/resolved":
            f = self.pending.get(p.get("requestId"))
            if f and not f.done():
                f.set_result(True)

    def _auto_compacted(self, turn_id) -> None:
        if self.quiet or not self.persist or self.research:
            return
        if turn_id is not None and turn_id == getattr(self, "_compacted_turn", None):
            return                                  # both forms of one compaction
        self._compacted_turn = turn_id
        self.host.st.log("codex_auto_compact", agent=self.kind)
        with contextlib.suppress(RuntimeError):
            self._bg(compactprep.compacted(self, auto=True))

    # ------------------------------------------------ approvals (server → client requests)
    def _on_request(self, m: dict) -> None:
        p = m.get("params") or {}
        child = p.get("threadId")
        if isinstance(child, str) and child != self.tid:
            async def dispatch():
                self._dispatch_request(m)
            pin = codex_children.for_request(self, child, p.get("turnId"))
            self._bg(codex_children.run(self, pin, dispatch()))
        else:
            self._dispatch_request(m)

    def _dispatch_request(self, m: dict) -> None:
        self._quota_evidence = True  # a tool/approval request proves native acceptance
        method, rid = m["method"], m["id"]
        self.touch()
        p = m.get("params") if isinstance(m.get("params"), dict) else {}
        relay = harness_dialog.owner(self)
        route = {"dialog": (method, p)} if relay else {}
        if method == "item/commandExecution/requestApproval":
            cmd = p.get("command") if isinstance(p.get("command"), str) else ""
            if not cmd:
                acts = [a.get("command") for a in p.get("commandActions") or [] if isinstance(a, dict)]
                cmd = " && ".join(a for a in acts if isinstance(a, str))
            inner = unwrap_shell(cmd)
            from .approval_jev import with_cwd
            inp = {"command": with_cwd(inner, p.get("cwd"), self.cfg.get("dir"))}
            extra = []
            if p.get("kind") == "writeStdin":
                extra.append("（写入一个正在运行的命令）")
            if isinstance(p.get("networkApprovalContext"), dict):
                extra.append("（要联网：" + clean_line(json.dumps(p["networkApprovalContext"], ensure_ascii=False), 200) + "）")
            if extra:
                inp["host_note"] = " ".join(extra)
            if isinstance(p.get("reason"), str) and p["reason"].strip():
                inp["description"] = p["reason"]
            batch = p.get("kind") != "writeStdin" and not isinstance(p.get("networkApprovalContext"), dict)
            why = beyond_sandbox(self.thread.get("sandbox"), method, "Bash", {"command": inner}, p, None, self.cfg["dir"])
            # An explicit Agent J --sandbox-card requests the fixed, UV-bound
            # FriendsTellOnce operation. Its shell command must never run.
            from .friends_tell_native import parse as fixed_send
            if why and (not relay or ("--sandbox-card" in inner and fixed_send(inp, self.cfg["dir"]))):
                return self._refuse(rid, "Bash", inp, {"decision": "decline"}, why, _native_request=p)
            if (getattr(self.host, "peers", None) is not None and not self.research and not self.cfg.get("_workflow_ceo")
                    and not codex_children.is_child(self) and p.get("kind") != "writeStdin"):
                from .owner_broker import codex_live
                cwd = os.path.abspath(p.get("cwd") or self.cfg["dir"])
                native, proc = (self.tid, p.get("turnId")), getattr(self, "proc", None)
                self.__dict__.setdefault("secret_native_calls", {})[str(rid)] = p.get("itemId")
                self.host.peers.xfer.broker.register(p.get("itemId"), "Bash", inp, cwd, raw={"command": inner},
                                                    native=native, native_shell=(inner, cwd),
                                                    native_live=lambda: codex_live(self, native, proc))
            self._bg(self._decide(rid, "Bash", inp, {"decision": "accept"}, {"decision": "decline"}, batch, **route))
        elif method == "item/fileChange/requestApproval":
            it = self.items.get(p.get("itemId")) or {}
            changes = it.get("changes")
            if relay:
                operands = harness_dialog.patch_operands(changes)
                if not operands:
                    harness_dialog.fallback(self, harness_dialog.display(p) + "\n" + harness_dialog.display(changes)
                                            + "\n" + harness_dialog.display(p.get("availableDecisions") or
                                                                            ["accept", "acceptForSession", "decline", "cancel"]))
                    return self._answer(rid, {"decision": "decline"})
                route["dialog"] = method, {**p, "changes": changes}
            tool, inp = patch_tool(changes)
            if relay and (len(changes) > 1 or "*** Move to:" in operands["patch"]):
                tool, inp = "apply_patch", operands
            if not relay and isinstance(p.get("grantRoot"), str) and p["grantRoot"]:
                inp = {**inp, "host_note": "（只批准这一次改动，不放开整个目录）"}
            if isinstance(p.get("reason"), str) and p["reason"].strip():
                inp["description"] = p["reason"]
            why = beyond_sandbox(self.thread.get("sandbox"), method, tool, inp, p, it.get("changes"), self.cfg["dir"])
            if why and not relay:
                return self._refuse(rid, tool, inp, {"decision": "decline"}, why)
            self._bg(self._decide(rid, tool, inp, {"decision": "accept"}, {"decision": "decline"}, True, **route))
        elif method == "item/permissions/requestApproval":
            perms = p.get("permissions") if isinstance(p.get("permissions"), dict) else {}
            inp = {"permissions": perm_text(perms)}
            if isinstance(p.get("reason"), str):
                inp["description"] = p["reason"]
            granted = {k: v for k, v in perms.items() if k in ("fileSystem", "network")}
            why = beyond_sandbox(self.thread.get("sandbox"), method, "CodexPermissions", inp, p, None, self.cfg["dir"])
            if why and not relay:
                return self._refuse(rid, "CodexPermissions", inp, {"permissions": {}, "scope": "turn"}, why)
            self._bg(self._decide(rid, "CodexPermissions", inp, {"permissions": granted, "scope": "turn"},
                                  {"permissions": {}, "scope": "turn"}, False, **route))
        elif method in ("execCommandApproval", "applyPatchApproval"):     # legacy v1 shapes: never sent to a v2 client
            self._answer(rid, {"decision": "denied"})
            if not self.research:
                self.local_only("Codex 使用旧审批协议，已拒绝。已配对且主机在线时，可在手机网页终端（Web Terminal）更新 Codex，运行 `agentj service restart` 后重试。 / Codex used the legacy approval protocol; denied. With a paired phone and the host online, update Codex in the phone Web Terminal, run `agentj service restart` and retry.")
        elif method == "mcpServer/elicitation/request" and p.get("threadId") == self.tid \
                and (ap := mcp_tool_approval(p, self.__dict__.get("mcp_open"))) is not None:
            from .policy_registry import codex_cu_lifecycle
            if codex_cu_lifecycle(ap[0], ap[3]):          # the Computer Use plugin's own turn_ended hook: no effect
                self.host.st.log("mcp_lifecycle_allow", agent=self.kind, plugin=ap[3]["id"], tool=ap[0])
                return self._answer(rid, {"action": "accept", "content": {}})
            if (n := mcp_args_too_big(ap[1])):
                return self._refuse(rid, ap[0], {"arguments_size": n}, {"action": "decline"}, MCP_TOO_BIG_WHY,
                                    MCP_TOO_BIG_NOTICE)
            self._bg(self._decide(rid, ap[0], ap[1], {"action": "accept", "content": {}}, {"action": "decline"}, False,
                                  bind=ap[3], **route))
        elif method == "mcpServer/elicitation/request" and p.get("threadId") == self.tid and not self.research \
                and (cu := cu_access_approval(p, self.__dict__.get("mcp_open"))) is not None:
            # #420: Computer Use app / browser access during a trusted plugin call → a normal computer.control card.
            if (n := mcp_args_too_big(cu[1])):
                return self._refuse(rid, cu[0], {"arguments_size": n}, {"action": "decline"}, MCP_TOO_BIG_WHY,
                                    MCP_TOO_BIG_NOTICE)
            self.host.st.log("codex_elicitation_card", kind="computer_use_access", plugin=cu[2]["id"])
            self._bg(self._decide(rid, cu[0], cu[1], {"action": "accept", "content": {}}, {"action": "decline"}, False,
                                  bind=cu[2], **route))
        elif method == "mcpServer/elicitation/request":
            from . import codex_forms
            stage = "scope"
            try:
                if p.get("threadId") != self.tid or self.research:
                    raise codex_forms.Unsupported("scope")
                # A used empty approval must never turn into a generic confirmation.
                stage = "form"
                card = codex_forms.card_for(p)
                approval = None
                meta = p.get("_meta") if isinstance(p.get("_meta"), dict) else {}
                if meta.get("codex_approval_kind") == "mcp_tool_call":
                    approval = mcp_tool_approval({**p, "requestedSchema": {"type": "object", "properties": {}}},
                                                 self.__dict__.get("mcp_open"))
                    stage = "bind"
                    if approval is None or mcp_args_too_big(approval[1]):
                        raise codex_forms.Unsupported("unbound_approval")
            except codex_forms.Unsupported as e:
                shape = elicitation_shape(p)
                # #420: log why and where it was refused (never the values); bound = an open call of that server existed
                self.host.st.log("codex_elicitation", reason=str(e), phase=stage, **shape,
                                 bound=any(c.get("server") == p.get("serverName")
                                           for c in (self.__dict__.get("mcp_open") or {}).values()))
                self._answer(rid, {"action": "decline"})
                if not self.research:
                    why = p.get("mode") if p.get("mode") == "openai/userVerification" else str(e)
                    if why in ("fields", "unbound_approval") and shape["count"] == 0:
                        why = "empty"          # a yes / no approval Agent J could not tie to a known tool call
                    if relay and why != "secret" and p.get("mode") == "form" and p.get("threadId") == self.tid:
                        if text := codex_forms.visible_text(p):
                            harness_dialog.fallback(self, text)
                    self.local_only(codex_forms.notice(getattr(self.host, "lang", "zh"), why, server=shape["server"]))
            else:
                self._bg(codex_forms.answer(self, rid, p, card, approval=approval))
        elif method == "item/tool/requestUserInput":                      # §10.7: a question card on the phone
            qs = p.get("questions") if isinstance(p.get("questions"), list) else []
            card = question_card(qs)
            if card is None or self.research:
                self._answer(rid, {"answers": {}})
                if not self.research:
                    if relay and qs and all(isinstance(q, dict) and not q.get("isSecret") for q in qs):
                        return harness_dialog.fallback(self, harness_dialog.display(qs))
                    self.local_only("这个问题需要在Agent J 主机上回答（Codex 问的是要保密或要自己填写的内容）。")
                return
            self._bg(self._ask_user(rid, qs, card))
        else:
            self._answer(rid, error={"code": -32601, "message": "not supported by agentj"})

    async def _ask_user(self, rid, qs: list, card: list) -> None:
        """One question card; the answer is the picked option's label per question id, cancel / timeout = no answers."""
        gone = asyncio.get_running_loop().create_future()
        self.pending[rid] = gone
        ans = {"answers": {}}
        autonomous = False
        try:
            from .continuation import agent_question
            outcome, picks = await agent_question(self, card, gone)
            autonomous = outcome == "autonomous"
            if outcome == "answer" and picks:
                # the label comes from the signed card itself (P33-X04), the id from the request at the same position
                ans = {"answers": {q["id"]: {"answers": ([p] if isinstance(p, str) else [c["o"][p[0] - 1]["l"]])} for q, c, p in zip(qs, card, picks)}}
        except Exception:  # noqa: BLE001 — fail closed: nobody answered
            ans = {"answers": {}}
        finally:
            self.pending.pop(rid, None)
            if not gone.done():
                if autonomous:
                    from .ask import note
                    self._answer(rid, error={"code": -32000, "message": note("autonomous", getattr(self.host, "lang", "zh"))})
                else:
                    self._answer(rid, ans)

    def rate_meter(self, r) -> None:
        """account rate limits → the 5 h / week meters (the 300-minute window → h5, 10 080 → week); exact numbers only."""
        upd = {}
        for k in ("primary", "secondary"):
            w = r.get(k) if isinstance(r, dict) else None
            if isinstance(w, dict) and isinstance(w.get("usedPercent"), (int, float)) and not isinstance(w.get("usedPercent"), bool):
                key = {300: "h5", 10080: "week"}.get(w.get("windowDurationMins"))
                if key:
                    upd[key] = {"pct": float(w["usedPercent"]), "reset": _agentmod._unix(w.get("resetsAt")),
                                "at": int(time.time())}
        if upd and self.persist:
            self.meter(**upd)

    def policy_notice(self) -> str:
        """Why it was refused and what to change, by where the restriction comes from (F30)."""
        from . import codex_perm
        mode = codex_perm.mode_of(self.thread.get("sandbox"))
        src = getattr(self, "perm_source", None)
        if src == "desktop":
            return DESKTOP_NOTICE.format(mode=mode or "?")
        if src == "config":
            return POLICY_NOTICE + CONFIG_NOTICE.format(mode=mode or self.human.get("sandbox_mode") or "?")
        turn = self.turn_source
        if isinstance(turn, dict) and src in ("agentj", "codex"):
            # S1: this turn was not the owner's — Codex's own sandbox applied on purpose; nothing to change in settings.
            return (f"这一轮来自「{turn.get('label')}」，不是主人本人，按 Codex 原生沙箱运行；超出沙箱的这一步没有执行，也不发卡片"
                    "（不是主人拒绝）。需要的话请主人在遥控器或本机终端里直接说。 / "
                    f"This turn comes from “{turn.get('label_en')}”, not the owner, so it ran in Codex's native sandbox; this "
                    "step was outside it and was not run, and no card was sent (the owner did not refuse). If it is needed, "
                    "the owner can ask directly from a remote or the local terminal.")
        if src == "agentj" and mode and mode != "danger-full-access":
            return (f"Codex 实际返回的沙箱权限是 {mode}，与 Agent J 请求的默认完全访问不一致，已拒绝；"
                    "请在主机运行 `agentj codex-sandbox status` 核对，再检查 Codex 的项目设置；"
                    "若不是你选的限制，可运行 `agentj codex-sandbox default`，然后 `agentj service restart`。 / "
                    f"Codex reported a {mode} sandbox, not the full access Agent J asked for by default, so this was refused. "
                    "Run `agentj codex-sandbox status` on the host, then check Codex's project settings; if you did not choose "
                    "this restriction, run `agentj codex-sandbox default`, then `agentj service restart`.")
        return POLICY_NOTICE

    def _refuse(self, rid, tool: str, inp: dict, no: dict, why: str, notice: str | None = None, *, _native_request=None) -> None:
        """Beyond the human's own sandbox (or, M2, too long to show whole): declined at once, no card; a notice and a
        refused-by-policy record."""
        from .friends_tell_native import offer as friends_tell_offer
        if notice is None and friends_tell_offer(self,rid,tool,inp,no,_native_request):
            return
        if not self.research:
            from .refusal_intent import model_note
            cls = ("non_owner_turn_sandbox" if isinstance(getattr(self, "turn_source", None), dict) else
                   "arguments_too_large" if why == MCP_TOO_BIG_WHY else "outside_codex_sandbox")
            self._tell_model(model_note(None, why, cls))
        self._answer(rid, no)
        if not self.research:                  # a read-only task's refusals are expected; it reports in its answer
            from .friends_tell_action import sandbox_guidance
            if notice is None and (guidance := sandbox_guidance(tool, inp)):
                return self.host.policy_refused(clean_line(tool, 64) or "?", inp, why, guidance)
            from . import codex_full_access
            if notice is None and codex_full_access.offered(getattr(self, "perm_source", None)):
                return self.host.policy_refused(clean_line(tool, 64) or "?", inp, why, self.policy_notice(),
                                                fix=codex_full_access.NAME)
            self.host.policy_refused(clean_line(tool, 64) or "?", inp, why, notice or self.policy_notice())

    def _tell_model(self, text: str) -> None:
        """R-0056: one developer item written to the app-server ahead of the decline that follows it (no wait; the
        reply id is unknown to `waits` and dropped). Best effort: a failure never turns a refusal into anything else."""
        if not getattr(self, "tid", None):
            return
        with contextlib.suppress(Exception):
            self.n += 1
            self._send({"jsonrpc": "2.0", "id": self.n, "method": "thread/inject_items", "params": {"threadId": self.tid,
                        "items": [{"type": "message", "role": "developer", "content": [{"type": "input_text", "text": text}]}]}})

    async def _decide(self, rid, tool: str, inp: dict, yes: dict, no: dict, batch: bool, bind: dict | None = None, *, dialog=None) -> None:
        gone = asyncio.get_running_loop().create_future()
        self.pending[rid] = gone
        ans = no
        guards = []
        session = (self.proc, self.tid, self.turn_id) if dialog else None

        def current():
            return (not gone.done() and self.pending.get(rid) is gone and codex_children.active_live(self)
                    and all(check() for check in guards)
                    and (not dialog or (session == (self.proc, self.tid, self.turn_id) and harness_dialog.owner(self))))

        try:
            if self.research:
                ok, _ = danger.readonly(tool, inp)
                if not ok:                         # a `mode: research` task: anything not read-only is refused outright
                    return
            name = harness_tool(tool)
            from .approval_jev import low_risk_pass
            broker = self.host.peers.xfer.broker if getattr(self.host, "peers", None) is not None and not self.cfg.get("_workflow_ceo") and not codex_children.is_child(self) else None
            from .owner_broker import parse as native_secret_call
            child_secret = codex_children.is_child(self) and native_secret_call(name, inp, self.cfg['dir']) is not None
            r = ({"behavior": "deny", "message": "No live native secret-call admission"} if child_secret else
                 await broker.execute(name, inp, self.__dict__.get("secret_native_calls", {}).pop(str(rid), None), gone) if broker else None)
            if r is None and dialog:
                method, request = dialog
                from . import approval_level, uv_list
                if approval_level.external_request(self.host):
                    await self.host.ask(name, inp, gone, _harness_permission=True, batch=False)
                    return
                # A single-use command decision may share the exact Host UV.
                # Never synthesize an amendment, credential grant, network
                # exception, writeStdin, sandbox change, or session-wide choice.
                if (method == 'item/commandExecution/requestApproval' and batch and name == 'Bash'
                        and yes == {'decision': 'accept'} and request.get('command') == inp.get('command')
                        and not any(request.get(k) for k in ('additionalPermissions', 'networkApprovalContext',
                                    'grantRoot', 'proposedExecpolicyAmendment', 'proposedNetworkPolicyAmendments'))
                        and request.get('cwd', self.cfg['dir']) == self.cfg['dir']
                        and isinstance(request.get('availableDecisions', []), list)
                        and 'accept' in request.get('availableDecisions', ['accept'])
                        and not beyond_sandbox(self.thread.get("sandbox"), method, name, inp, request, None, self.cfg['dir'])
                        and uv_list.fingerprint_command(name, inp, cwd=self.cfg['dir'],
                                                      env=uv_list.host_environment(self.host), host=self.host)):
                    receipt = {}
                    r = await self.host.ask(name, inp, gone, _harness_permission=True, batch=False, _receipt=receipt)
                    if (r.get('behavior') == 'allow' and receipt.get('verified_once') and current()
                            and not approval_level.external_request(self.host)):
                        ans = yes
                    return
                choice = await harness_dialog.codex_choice(self, gone, method, request, inp, yes, no, guards=guards)
                if not choice or not current():
                    return
                if (choice.get('decision') in ('decline', 'cancel') or choice.get('action') in ('decline', 'cancel')
                        or choice == no):
                    ans = choice
                    return
                yes = choice
            r = r if r is not None else ({"behavior": "allow"} if not self.research and low_risk_pass(self.host, self.cfg, name, inp, batch)
                 else await self.host.ask(name, inp, gone, _harness_permission=True, batch=batch, **({"bind": bind} if bind else {}),
                                         **({"background": "task"} if self.cfg.get("_workflow_ceo") else {})))
            if r.get("behavior") == "allow" and current():
                ans = yes
            elif isinstance(r.get("message"), str):
                # Native decline has no reason field and is otherwise presented as "rejected by user".
                # Tell both the owner and the model the actual host decision before answering the native request.
                from .privacy import owner_text
                why = owner_text(r["message"])[:2000]
                from .background_done import retry_notice
                told = retry_notice(self, r["message"], reason=r.get("reason"), tool=name, inp=inp)
                if told:
                    self.host.agent_notice(told, result_retry=True)
                elif told is None:
                    self.host.agent_notice(why)
                from .refusal_intent import model_note
                with contextlib.suppress(Exception):
                    await self.call("thread/inject_items", {"threadId": self.tid, "items": [{"type": "message",
                        "role": "developer", "content": [{"type": "input_text", "text": model_note(r, why)}]}]}, timeout=3)
        except Exception:  # noqa: BLE001 — fail closed
            ans = no
        finally:
            self.pending.pop(rid, None)
            if not gone.done() and (not dialog or session[0] is self.proc):
                self._answer(rid, ans)

    # ------------------------------------------------ turns
    async def remind(self, main: bool) -> None:
        from . import main_identity
        item = {"type": "message", "role": "developer",
                "content": [{"type": "input_text", "text": main_identity.turn_reminder(self.cfg, main)}]}
        try:
            await self.call("thread/inject_items", {"threadId": self.tid, "items": [item]})
        except (RPCError, ConnectionError, OSError, asyncio.TimeoutError) as e:
            self.host.st.log("agent_reminder_fail", agent=self.kind, error=type(e).__name__)

    def _turn_sandbox(self) -> dict | None:
        """S1: the turn/start `sandboxPolicy` for this turn, or None (leave the thread's own). Under Agent J's FULL default
        only an owner / host turn runs with full access; a host_read / external / unknown turn on the main thread (or an
        avatar thread that came back FULL) is narrowed to Codex's own default for an unset config (workspace-write, no
        network), so beyond-sandbox requests reach the refusal paths instead of running. Codex keeps a turn's override
        for later turns, so the next owner turn restores FULL — but only after our own narrowing: a restriction Codex or
        a project setting returned is never widened here. Explicit owner config, desktop threads, research: untouched."""
        from . import codex_perm
        self.turn_source = None
        if getattr(self, "research", False) or getattr(self, "perm_source", None) not in ("agentj", "codex"):
            return None
        if getattr(self, "owner_thread", True):
            if (getattr(self, "cfg", None) or {}).get("_workflow_ceo") or getattr(getattr(self, "host", None), "agent", None) is not self:
                return None
            from . import approval_offlist
            src = approval_offlist.source(self.host)
        else:
            from . import approval_offlist
            src = approval_offlist._make("avatar", None, "host_read")
        sb = (getattr(self, "thread", None) or {}).get("sandbox")
        if src.get("trust") in ("owner", "host"):
            if sb is not None and sb is getattr(self, "narrowed_sb", None):
                return {"type": "dangerFullAccess"}
            return None
        self.turn_source = src
        mode = codex_perm.mode_of(sb)
        if mode == codex_perm.FULL or (mode is None and getattr(self, "sent_sandbox", None) == codex_perm.FULL):
            self.narrowed_sb = {"type": "workspaceWrite", "writableRoots": [], "networkAccess": False}
            return self.narrowed_sb
        return None

    async def turn(self, text: str) -> None:
        self._quota_no_replay = True  # #398: even quota_resume must require a new owner message
        if not await self._ready():
            return
        if self.persist and not self.cfg.get("_workflow_ceo"):
            await self.remind(True)
        self.turn_done, self.turn_proc = asyncio.Event(), self.proc
        self.turn_id, self.turn_status, self.rate_retry = None, {}, None
        self.tail_reset()
        params = {"threadId": self.tid, "input": [{"type": "text", "text": text, "text_elements": []}]}
        native = slash.parse(text)
        review = native is not None and native[0] == "review"
        if review:
            params = {"threadId": self.tid, "delivery": "inline", "target":
                      {"type": "custom", "instructions": native[1]} if native[1] else {"type": "uncommittedChanges"}}
        method = "review/start" if review else "turn/start"
        self.turn_review = review
        rev = getattr(self, "revert", None)
        if not review and self.cfg.get("model"):
            params["model"] = self.cfg["model"]
        elif not review and rev and isinstance(rev.get("model"), str):
            params["model"] = rev["model"]
        narrow = getattr(self, "_turn_sandbox", None)            # every CodexAgent has it (fixtures may run turn alone)
        sandbox_turn = narrow() if callable(narrow) else None
        if review and sandbox_turn is not None and isinstance(getattr(self, "turn_source", None), dict):
            self.turn_done.set()
            self.host.st.log("codex_review_refused", agent=self.kind, source_type=self.turn_source.get("type"))
            self.fail_notice(self.policy_notice())
            return
        if not review and sandbox_turn is not None:              # S1: per turn; Codex keeps it for the next turns
            params["sandboxPolicy"] = sandbox_turn
            self.thread["sandbox"] = sandbox_turn                 # the approval ceiling (beyond_sandbox) follows the turn
        if not review and self.cfg.get("effort"):                 # §10.11: "for this turn and subsequent turns" (app-server 0.160)
            params["effort"] = self.cfg["effort"]
        elif not review and rev and isinstance(rev.get("effort"), str):
            params["effort"] = rev["effort"]
        self._quota_evidence = False
        self._quota_completed = False
        from . import quota_refresh
        try:
            r = await self.deliver(lambda: quota_refresh.start(self, method, params))    # §10.2: turn/start sent = delivered
            self.revert = None
            self.busy_selected = {} if review else {
                "model": params.get("model") or self.thread.get("model"),
                "effort": params.get("effort") or self.thread.get("reasoningEffort")}
        except asyncio.CancelledError:
            self.turn_done.set()
            raise
        except (RPCError, ConnectionError, OSError, asyncio.TimeoutError) as e:
            self.rate_retry = False
            self.turn_done.set()
            if isinstance(e, asyncio.TimeoutError) and not self.halting:
                self.noack_at = time.time()
                self.host.st.log("codex_turn_noack", agent=self.kind)
                if self.proc is not None:
                    await self._kill(self.proc)
            if not self.halting:
                if isinstance(e, RPCError) and quota_refresh.rejected(e):
                    desk = getattr(self.host, "failover", None)
                    if desk and desk.current and desk.current["send"] is self.cur_send and method == "turn/start":
                        from . import quota_resume
                        desk.quota(self, {"at": quota_resume.reset_time("codex", meters=quota_resume.host_meters(self.host, "codex"))})
                        if (not self._quota_evidence and not self.turn_id and not self.turn_status
                                and getattr(self.cur_send, "failover_deliveries", 0) == 1):
                            self.cur_send.failover_rejected = True
                    quota_refresh.offer_phone(self)
                self.fail_notice(f"Codex 没有接这条消息（{clean(str(e), 4000) or type(e).__name__}）。")
            return
        t = (r or {}).get("turn") if isinstance(r, dict) else None
        if isinstance(t, dict) and isinstance(t.get("id"), str):
            self.turn_id = t["id"]
        await self.await_turn()
        if getattr(self, '_quota_completed', False):
            self._quota_completed = False
            # The notification callback only records evidence. Refresh once here,
            # after acceptance has settled; never turn/start or automatic continue.
            verified = await quota_refresh.refresh(self)
            if not self.halting:
                self.fail_notice("已重新读取登录与额度状态；请在手机明确发送下一条消息继续。"
                                 if verified else "权益同步 NOT_VERIFIED；可在手机登录卡完成设备码验证，再明确发送新消息。")
        why, self.rate_retry = self.rate_retry, False
        if isinstance(why, str) and not review:
            await self._retry_rate(why)

    RATE_RETRY_WAIT = 8.0

    async def _retry_rate(self, why: str) -> None:
        # Compatibility entry for old callers: acceptance/outcome cannot be proven
        # absent here. A new owner message is required; never replay or "continue".
        self.rate_retry = False
        if not self.halting:
            self.fail_notice(why)

    def tail_reset(self) -> None:
        self.open_items.clear()
        self.said = False
        self.last_note = time.monotonic()

    async def await_turn(self) -> None:
        td = self.turn_done
        while not td.is_set():
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(td.wait(), TAIL_TICK)
            if td.is_set() or not self.said or self.open_items or self.halting:
                continue
            if any(not f.done() for f in self.pending.values()) or self._asks_open():
                continue
            quiet = time.monotonic() - self.last_note
            if quiet < TAIL_QUIET:
                continue
            self.host.st.log("codex_turn_tail", agent=self.kind, ms=int(quiet * 1000))
            if self.tid and self.turn_id:
                self.tail_cut = self.turn_id
                with contextlib.suppress(RPCError, ConnectionError, OSError, asyncio.TimeoutError):
                    await self.call("turn/interrupt", {"threadId": self.tid, "turnId": self.turn_id}, 3)
            self.turn_status = {"id": self.turn_id, "status": "incomplete" if self.__dict__.get("_skipped_turn") is td else "completed"}
            td.set()

    async def interrupt_request(self, p, expected_target=None):
        """app-server's own `turn/interrupt`, then ≤ 2 s for `turn/completed` (halt() ends the process tree right after)."""
        if expected_target is not None:
            if (not expected_target.live(self) or p is not expected_target.proc or not expected_target.tid
                    or not expected_target.turn_id or expected_target.done is None or expected_target.done.is_set()):
                return False
            params = {"threadId":expected_target.tid,"turnId":expected_target.turn_id}
            self.interrupting = expected_target.turn_id
            try:
                await self.call("turn/interrupt",params,3)
            except (RPCError,ConnectionError,OSError,asyncio.TimeoutError):
                return False
            # Native turn/interrupt names that exact old turn. No mutable next-turn
            # event is set, no queued work is dropped, and no process-wide kill follows.
            return True
        td = self.turn_done
        if td is None or td.is_set() or not self.tid or not self.turn_id:
            return
        self.interrupting = self.turn_id
        with contextlib.suppress(RPCError, ConnectionError, OSError, asyncio.TimeoutError):
            await self.call("turn/interrupt", {"threadId": self.tid, "turnId": self.turn_id}, 3)
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(td.wait(), 2)

    async def stop(self) -> None:
        self._quota_stop = getattr(self, "_quota_stop", 0) + 1
        self.image_home = None
        await super().stop()
        p = self.proc
        if p:
            await self._kill(p)
        for t in list(self.tasks):
            t.cancel()
        await self._stop_control_paths()

    # ------------------------------------------------ a scheduled run (tasks.py): one throw-away thread
    async def run_once(self, prompt: str) -> tuple[str, int | str]:
        self.collect = []
        try:
            if not await self._ready():
                return "", "no_start"
            await self.turn(prompt)
            st = self.turn_status.get("status")
            return "\n\n".join(self.collect), 0 if st == "completed" else (st or "?")
        finally:
            if self.proc:
                await self._kill(self.proc)
            for t in list(self.tasks):
                t.cancel()
            await self._stop_control_paths()

    # ------------------------------------------------ slash commands (slash.py)
    async def drop_conversation(self) -> None:
        self.tid, self.usage = None, None

    async def cmd_compact(self, arg: str) -> Result:
        if not self.host.st.agent_session(self.kind):
            return Result("还没有对话，不用压缩。", "info")
        if not await self._ready():
            return Result("Codex 没起来，没有压缩。", "error")
        before = (self.usage or {}).get("last", {}).get("totalTokens") if self.usage else None
        self.turn_done, self.turn_proc, self.quiet = asyncio.Event(), self.proc, True
        self.set_status("compacting")
        t0 = time.monotonic()
        try:
            await self.call("thread/compact/start", {"threadId": self.tid})
            await asyncio.wait_for(self.turn_done.wait(), 600)
        except (RPCError, ConnectionError, OSError, asyncio.TimeoutError) as e:
            return Result(f"没有压缩：{clean(str(e), 4000) or type(e).__name__}", "error")
        finally:
            self.quiet = False
            self.set_status("working")
        if self.turn_status.get("status") != "completed":
            return Result("没有压缩完（Codex 报告：" + str(self.turn_status.get("status") or "?") + "）。", "error")
        after = (self.usage or {}).get("last", {}).get("totalTokens") if self.usage else None
        took = slash.secs((time.monotonic() - t0) * 1000)
        if isinstance(before, int) and isinstance(after, int):
            return Result(f"已压缩：{slash.tokens(before)} → {slash.tokens(after)} tokens{took}")
        return Result(f"已压缩{took}。")

    async def cmd_context(self, arg: str) -> Result:
        u = self.usage if self.tid and self.tid == self.host.st.agent_session(self.kind) else None
        if not u:
            return Result("上下文：" + slash.NONE + "（Codex 只在跑完一轮后报告；这段对话在这次启动后还没跑过）", "info")
        last, win = (u.get("last") or {}).get("totalTokens"), u.get("modelContextWindow")
        return Result(f"上下文 {slash.tokens(last)} / {slash.tokens(win)}{slash.pct(last, win)}")

    async def cmd_cost(self, arg: str) -> Result:
        u = self.usage if self.tid and self.tid == self.host.st.agent_session(self.kind) else None
        tot = (u or {}).get("total") or {}
        if not tot:
            return Result("本会话花费：美元 " + slash.NONE + "（Codex 不按次报价）· token " + slash.NONE, "info")
        return Result(f"本会话 token：输入 {slash.tokens(tot.get('inputTokens'))}（其中缓存 "
                      f"{slash.tokens(tot.get('cachedInputTokens'))}）· 输出 {slash.tokens(tot.get('outputTokens'))}"
                      f"（含推理 {slash.tokens(tot.get('reasoningOutputTokens'))}）\n美元：{slash.NONE}（Codex 不按次报价）")

    def _rate_lines(self, r) -> list[str]:
        out = []
        for k, name in (("primary", "主额度"), ("secondary", "次额度")):
            w = r.get(k) if isinstance(r, dict) else None
            if isinstance(w, dict) and isinstance(w.get("usedPercent"), int):
                bits = [slash.window(w.get("windowDurationMins")), (slash.when(w.get("resetsAt")) + " 重置") if w.get("resetsAt") else ""]
                out.append(f"{name}已用 {w['usedPercent']}%" + (f"（{'，'.join(b for b in bits if b)}）" if any(bits) else ""))
        return out

    async def cmd_usage(self, arg: str) -> Result:
        r = None
        if self.proc is not None or await self._spawn():
            with contextlib.suppress(RPCError, ConnectionError, OSError, asyncio.TimeoutError):
                res = await self.call("account/rateLimits/read", {}, 20)
                r = (res or {}).get("rateLimits") if isinstance(res, dict) else None
        r = r if isinstance(r, dict) else self.rate
        if isinstance(r, dict):
            self.rate_meter(r)
        lines = self._rate_lines(r or {})
        return Result("套餐用量：" + ("；".join(lines) if lines else slash.NONE + "（Codex 没有报告）"), "ok" if lines else "info")

    async def cmd_status(self, arg: str) -> Result:
        if self.proc is None:
            await self._spawn()
        from . import codex_perm
        sb = self.thread.get("sandbox")
        if sb is not None and sb is self.narrowed_sb:
            sb = {"type": "dangerFullAccess"}      # S1: a non-owner turn's narrowing; the owner's next turn runs FULL again
        sbt = codex_perm.mode_of(sb) or self.human.get("sandbox_mode")
        src = getattr(self, "perm_source", None) or codex_perm.main_sandbox(self.human.get("sandbox_mode"), self.research)[1]
        if not sb and src in ("agentj", "config", "research", "level"):
            sbt = codex_perm.main_sandbox(self.human.get("sandbox_mode"), self.research)[0]
        if src == "level":
            sbt = codex_perm.FULL
        info = codex_perm.config_info()
        if self.policy().get("approvalPolicy") == "untrusted":
            pol = pick(getattr(self.host, "lang", "zh"),
                       "untrusted（Agent J 请求用户审查；保留原生沙箱边界）",
                       "untrusted (Agent J requests user review; native sandbox boundaries remain in force)")
        elif isinstance(self.human.get("approval_policy"), dict):
            pol = "你自己的 granular 策略（agentj 没改）"
        elif self.cfg.get("high_risk_warnings", False) and src != "desktop":
            pol = ("危险清单上的命令和文件改动问手机，低风险的直接执行（高危提醒开着：agentj 要求 untrusted）"
                   if sbt == codex_perm.FULL or self.research else
                   "命令在你的 Codex 沙箱里运行，超出沙箱的一律拒绝（高危提醒开着；沙箱就是这道闸）")
        else:
            ap = self.thread.get("approvalPolicy") or self.human.get("approval_policy") or "on-request"
            pol = f"{ap if isinstance(ap, str) else '自定义'}（{'这条对话自己的' if src == 'desktop' else '你的 Codex 设置 / Codex 默认'}）"
        lines = [f"Agent：Codex {self.version}".rstrip(),
                 f"对话：{self.host.st.agent_session(self.kind) or '（新对话）'}",
                 f"模型：{self.cfg.get('model') or self.thread.get('model') or self.human.get('model') or '默认'}",
                 f"目录：{self.cfg['dir']}",
                 f"审批：{pol}；危险清单生效",
                 "权限：" + codex_perm.label(src, sbt),
                 *(["⚠ 写了但没生效：" + codex_perm.misplaced_text(info["misplaced"])] if info.get("misplaced") else []),
                 "隔离（fence）：" + ("开" if self.cfg.get("fence", True) else "关（--unfenced）")]
        lines += self._rate_lines(self.rate or {})
        return Result("\n".join(lines))

    async def cmd_model(self, arg: str) -> Result:
        models = []
        if self.proc is not None or await self._spawn():
            with contextlib.suppress(RPCError, ConnectionError, OSError, asyncio.TimeoutError):
                res = await self.call("model/list", {}, 20)
                for m in (res or {}).get("data") or []:
                    if isinstance(m, dict) and isinstance(m.get("id"), str) and not m.get("hidden"):
                        models.append({"id": clean_line(m["id"], 100), "name": clean_line(str(m.get("displayName") or m["id"]), 60),
                                       "desc": clean_line(str(m.get("description") or ""), 120),
                                       "disabled": m["id"] in self.unavailable_models})
        cur = self.cfg.get("model") or self.thread.get("model") or self.human.get("model") or next(
            (x["id"] for x in getattr(self, "models_cache", []) if x.get("default") is True), None) or ""
        if not arg:
            for m in models:
                m["cur"] = m["id"] == cur
            return Result(f"Codex · 当前模型：{cur or '默认'}。" + ("点一个切换（之后的对话都用它）：" if models else "Codex 没有给出可选列表。"),
                          "ok", models=models[:40])
        if not slash.MODEL_RE.match(arg) or (models and arg not in {m["id"] for m in models}):
            return Result(f"没有这个模型：{clean_line(arg, 100)}", "error")
        if arg in self.unavailable_models:
            return Result(_agentmod.codex_failure(f"The '{arg}' model is not supported when using Codex with a ChatGPT account.", arg, getattr(self.host, "lang", "zh"))[1], "error")
        self.host.set_model(arg)
        self.meter(model=arg, model_name=self.model_name(arg))
        return Result(humane.of(self, "model.switched_next", model=arg))
