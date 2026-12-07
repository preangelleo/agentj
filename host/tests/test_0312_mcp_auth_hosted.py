"""0.31.2 paid ticket st_pvmkbU1gQiJp7aRIrNALgw: a remote OAuth MCP authorized in the owner's terminal `claude` still said
"needs authentication" inside Agent J's hosted Claude Code session (its init carried `mcp_servers[].status ==
"needs-auth"`; Agent J ignored it). The host now notices it, and the owner authorizes it from the phone: `claude mcp login
<name> --no-browser` runs in the hosted session's own credential context, the redirect URL is pasted into a sealed card,
then the hosted session restarts and its next init says `connected`.

Only a stand-in `claude` (one self-contained file written below), fake URLs and codes, an isolated HOME / XDG / state /
CLAUDE_CONFIG_DIR, a stub `systemctl` first on PATH; never this machine's real login, config or user manager.
"""
import _hermetic  # noqa: F401
import asyncio
import json
import os
import pathlib
import subprocess
import sys
import time
from types import MethodType, SimpleNamespace
from unittest import mock

from test_p0269_login import Base

from agentj import agent as agent_mod, auth_rescue as ar, history, provenance, serve, wire

NAME = "pvmk"
GOOD_CODE = "mcpC0de7Hx2Qk9Lw4Zr8Tn1"                     # the stand-in's one valid authorization code
STATE = "st4teMcp0312"
AUTH_URL = ("https://auth.example.com/oauth/authorize?response_type=code&client_id=agentj-test&state=" + STATE +
            "&code_challenge=Zx9&redirect_uri=http%3A%2F%2Flocalhost%3A53127%2Fcallback")
REDIRECT = f"http://localhost:53127/callback?code={GOOD_CODE}&state={STATE}"

FAKE = r'''
import json, os, sys, time
args = sys.argv[1:]
LOG = os.environ.get("FAKE0312_LOG")
URL = os.environ.get("FAKE0312_URL", "")
CODE = os.environ.get("FAKE0312_CODE", "")


def log(x):
    if LOG:
        with open(LOG, "a") as f:
            f.write(x + "\n")


def out(s):
    sys.stdout.write(s)
    sys.stdout.flush()


def cfgdir():
    return os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.environ.get("HOME", "/"), ".claude")


def authorized(name):
    return os.path.exists(os.path.join(cfgdir(), "mcp-oauth-" + name))


if args[:2] == ["mcp", "get"]:                     # r2 B1: the host never runs it (it executes headersHelper / stdio)
    log("mcp_get %s" % " ".join(args[2:]))
    sys.exit(1)
if args[:2] == ["mcp", "login"] and args[3:] == ["--no-browser"]:
    name = args[2]
    log("mcp_login name=%s cfg=%s home=%s cwd=%s browser=%s oauth_env=%s tty=%s" % (
        name, cfgdir(), os.environ.get("HOME"), os.getcwd(), os.environ.get("BROWSER"),
        "yes" if os.environ.get("CLAUDE_CODE_OAUTH_TOKEN") else "no", sys.stdin.isatty()))
    if os.environ.get("FAKE0312_NOURL"):
        out("Error: server %s does not support OAuth\r\n" % name)
        sys.exit(1)
    out("Authenticating with %s\r\n" % name)
    out("\x1b]8;;" + URL + "\x07" + URL + "\x1b]8;;\x07\r\n")
    out("Waiting for authorization… (^C to cancel)\r\nOr paste the redirect URL here: ")
    line = sys.stdin.readline().strip()            # cooked PTY: the pasted URL is echoed, as on the real CLI
    log("redirect_len %d" % len(line))
    if "code=" + CODE not in line:
        out("\r\nError: Authentication failed: invalid_grant\r\n")
        sys.exit(1)
    os.makedirs(cfgdir(), exist_ok=True)
    with open(os.path.join(cfgdir(), "mcp-oauth-" + name), "w") as f:
        f.write("{}")
    out('\r\nAuthenticated with "%s". Its tools are now available in Claude Code.\r\n'
        % os.environ.get("FAKE0312_OKNAME", name))
    sys.exit(int(os.environ.get("FAKE0312_LOGIN_RC", "0")))
if "-p" in args and "stream-json" in args:
    servers = json.loads(os.environ.get("FAKE0312_SERVERS") or "[]")
    for s in servers:
        if s.get("status") == "needs-auth" and authorized(s["name"]):
            s["status"] = "connected"
    print(json.dumps({"type": "system", "subtype": "init", "session_id": "0312-sess", "model": "claude-test",
                      "mcp_servers": servers}), flush=True)
    sys.exit(0)
if args[:1] == ["--version"]:
    print("2.1.336 (Claude Code)")
    sys.exit(0)
time.sleep(30)
'''


def _server(name, status="needs-auth", source="user"):
    return {"name": name, "status": status, "source": source}


class McpBase(Base):
    def setUp(self):
        super().setUp()
        (self.tmp / "work" / ".git").mkdir(parents=True)     # the local-scope key is the git root, as Claude Code keys it
        bindir = self.tmp / "bin0312"
        bindir.mkdir()
        exe = bindir / "claude"
        exe.write_text(f"#!{sys.executable}\n" + FAKE)
        exe.chmod(0o700)
        systemctl = bindir / "systemctl"            # never the real user manager, whatever code runs below
        systemctl.write_text("#!/bin/sh\nexit 1\n")
        systemctl.chmod(0o700)
        self.mlog = self.tmp / "fake0312.log"
        env = {"AGENTJ_CLAUDE_BIN": str(exe), "FAKE0312_LOG": str(self.mlog), "FAKE0312_URL": AUTH_URL,
               "FAKE0312_CODE": GOOD_CODE, "PATH": f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}"}
        p = mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)
        for k in ("FAKE0312_NOURL", "FAKE0312_CONF", "FAKE0312_OKNAME", "FAKE0312_LOGIN_RC"):
            os.environ.pop(k, None)
        os.environ["CLAUDE_CODE_OAUTH_TOKEN"] = "sk-ant-oat01-" + "S" * 95 + "Q"   # serve's own: must not reach the login
        host = self.host
        host.hist = history.History(self.st)
        host.kp = SimpleNamespace(pub=b"test-host")
        host.ask_ttl = 30
        host.stopped = lambda: False
        host.stopping = asyncio.Event()
        for name in ("emit", "_post", "_send_legacy", "hist_emit", "_remember", "agent_status", "meter_update"):
            setattr(host, name, mock.Mock())
        for name in ("hist_add", "hist_update", "agent_notice", "_paired_live", "on_auth", "restart_harness"):
            setattr(host, name, MethodType(getattr(serve.Host, name), host))
        pub = wire.unb64u(self.st.devices()[self.keys["phoneA"][0]]["pub"])
        self.remote = serve.Session(1, state="ready", pub=pub, device=wire.device_id(pub),
                                    p33=True, provenance=provenance.phone())
        host.sessions = {1: self.remote}
        host.send_app = mock.AsyncMock()
        host.ask = mock.AsyncMock(return_value={"behavior": "allow"})
        self.rescue = host.auth_rescue
        a = agent_mod.ClaudeAgent(host, {"dir": str(self.tmp / "work")})
        a.models_cache = [{"id": "claude-test", "name": "Test"}]
        a.proc = SimpleNamespace(returncode=None, pid=os.getpid())     # an owned, running hosted session
        host.agent = self.agent = a
        self.conf(**{NAME: {"scope": "User", "url": f"https://mcp-{NAME}.example.net/mcp"}})

    # ---- helpers
    def init_from_fake(self, servers):
        """The stand-in's own stream-json init (as `claude -p --output-format stream-json` prints it first)."""
        env = {**os.environ, "FAKE0312_SERVERS": json.dumps(servers)}
        r = subprocess.run([os.environ["AGENTJ_CLAUDE_BIN"], "-p", "--output-format", "stream-json"], env=env,
                           capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
        return json.loads(r.stdout.splitlines()[0])

    async def feed(self, servers):
        self.agent.on_event(self.init_from_fake(servers))
        await self.drain()                                  # the name / scope / host lookup runs off the event loop

    def conf(self, **servers):
        """r2 B1: the hosted session's own `.claude.json` (CLAUDE_CONFIG_DIR of the fake context): User → top-level,
        Local → projects[<workdir>], Root → projects["/"], Project → the workdir's .mcp.json (never read by the host)."""
        conf, project = {"mcpServers": {}, "projects": {}}, {}
        for n, c in servers.items():
            if c is None:
                continue
            e = {"type": "http", **{k: v for k, v in c.items() if k != "scope"}}
            if c["scope"] == "User":
                conf["mcpServers"][n] = e
            elif c["scope"] == "Project":
                project[n] = e
            else:
                key = "/" if c["scope"] == "Root" else os.path.realpath(self.tmp / "work")
                conf["projects"].setdefault(key, {"mcpServers": {}})["mcpServers"][n] = e
        (self.tmp / "cc").mkdir(exist_ok=True)
        (self.tmp / "cc" / ".claude.json").write_text(json.dumps(conf))
        (self.tmp / "work" / ".mcp.json").write_text(json.dumps({"mcpServers": project}))

    def gets(self):
        return [ln for ln in (self.mlog.read_text() if self.mlog.exists() else "").splitlines() if ln.startswith("mcp_get")]

    def _turns(self):
        return [t for t in self.host.hist.turns.values() if t["src"].get("k") == "sys"]

    async def request(self, **fields):
        self.host.send_app.reset_mock()
        await self.host.on_auth(self.remote, "auth_start", {"r": "card", **fields})
        await self.drain()
        return self.host.send_app.await_args.args[1]

    @staticmethod
    def fields(page):
        hint = page["login"]
        return {"kind": hint["agent"], "notice": page["id"], "health": hint["health"]}

    def secret_texts(self):
        """Everything the host persisted or logged, for the no-secret assertions."""
        blobs = []
        for p in pathlib.Path(self.st.root).rglob("*"):
            if p.is_file() and not p.is_symlink():
                blobs.append(p.read_text(errors="replace"))
        blobs.append(self.mlog.read_text() if self.mlog.exists() else "")
        blobs.append(json.dumps(self.host.notices + self.host.recovery, ensure_ascii=False))
        return "\n".join(blobs)


# ------------------------------------------------------------------ ① detection on the hosted session's init
class Detect(McpBase):
    def test_parse_keeps_only_well_formed_foreign_servers(self):
        need, ok = ar.mcp_status({"mcp_servers": [
            _server(NAME), _server("agentj"), _server("proj", source="project"), _server("lcl", source="local"),
            _server("good", "connected"), _server("bad name"), _server("-dash"), _server("x" * 65),
            {"name": 7, "status": "needs-auth"}, "junk", _server("pending", "pending")]})
        self.assertEqual(need, {NAME: "user", "proj": "project", "lcl": "local"})
        self.assertEqual(ok, {"good"})
        self.assertEqual(ar.mcp_status({"mcp_servers": "nope"}), ({}, set()))
        self.assertEqual(ar.mcp_status({}), ({}, set()))

    async def test_user_server_gets_one_notice_with_the_mcp_hint(self):
        await self.feed([_server(NAME), _server("agentj"), _server("ok1", "connected")])
        self.assertEqual(self.agent.mcp_auth_needed, {NAME: "user"})
        pages = self._turns()
        self.assertEqual(len(pages), 1, pages)
        hint = pages[0]["login"]
        self.assertEqual((hint["agent"], hint["mcp"]), ("claude", NAME))
        self.assertRegex(hint["health"], r"^[0-9a-f]{16}$")      # r1 F4: a random per-notice tag, never the fixed "mcp"
        self.assertIn(f"「{NAME}」", pages[0]["reply"]["text"])
        self.assertIn(f"mcp-{NAME}.example.net", pages[0]["reply"]["text"])   # r1 F2: the server's host
        self.assertIn("localhost", pages[0]["reply"]["text"])
        # the same init on every turn: told once per serve process
        await self.feed([_server(NAME), _server("agentj"), _server("ok1", "connected")])
        self.assertEqual(len(self._turns()), 1)

    async def test_project_server_gets_text_only_and_agentj_or_connected_none(self):
        await self.feed([_server("repo", source="project"), _server("agentj"), _server("fine", "connected")])
        pages = self._turns()
        self.assertEqual(len(pages), 1, pages)
        self.assertNotIn("login", pages[0])                    # no one-tap OAuth link for a repo-supplied config
        self.assertIn("/mcp", pages[0]["reply"]["text"])
        self.assertIn("agentj agent restart", pages[0]["reply"]["text"])
        await self.feed([_server("agentj"), _server("fine", "connected")])
        self.assertEqual(len(self._turns()), 1)

    async def test_local_scope_gets_the_button_and_notices_are_capped(self):
        self.conf(**{f"s{i}": {"scope": "Local", "url": "https://l.example.net/m"} for i in range(5)})
        await self.feed([_server(f"s{i}", source="local") for i in range(5)])
        pages = self._turns()
        self.assertEqual(len(pages), 3)
        self.assertEqual(sorted(p["login"]["mcp"] for p in pages), ["s0", "s1", "s2"])   # lookups run in parallel
        await self.feed([_server(f"s{i}", source="local") for i in range(5)])       # the next turn's init: the other two
        self.assertEqual(sorted(p["login"]["mcp"] for p in self._turns()), ["s0", "s1", "s2", "s3", "s4"])
        await self.feed([_server(f"s{i}", source="local") for i in range(5)])
        self.assertEqual(len(self._turns()), 5)

    async def test_workflow_agent_and_non_main_agent_never_post(self):
        other = agent_mod.ClaudeAgent(self.host, {"dir": str(self.tmp / "work"), "_workflow_ceo": True})
        other.models_cache = [{"id": "x", "name": "x"}]
        other.on_event(self.init_from_fake([_server(NAME)]))
        self.assertEqual(self._turns(), [])

    async def test_needs_auth_again_after_connected_is_told_again_after_the_cooldown(self):
        """r1 F5: a server flapping connected ↔ needs-auth is told once per MCP_COOLDOWN, not on every init."""
        now = [1000.0]
        with mock.patch.object(ar.time, "monotonic", lambda: now[0]):
            await self.feed([_server(NAME)])
            for _ in range(3):
                await self.feed([_server(NAME, "connected")])
                await self.feed([_server(NAME)])
            self.assertEqual(len(self._turns()), 1)
            now[0] += ar.MCP_COOLDOWN + 1
            await self.feed([_server(NAME, "connected")])
            await self.feed([_server(NAME)])
            self.assertEqual(len(self._turns()), 2)

    async def test_other_sources_are_named_not_called_mcp_json(self):
        """r1 F8: claudeai / managed / plugin … servers get words naming their source, no button, no 「.mcp.json」."""
        await self.feed([_server("cai", source="claudeai"), _server("odd", source="we ird!")])
        pages = self._turns()
        self.assertEqual(len(pages), 2)
        for p in pages:
            self.assertNotIn("login", p)
            self.assertNotIn(".mcp.json", p["reply"]["text"])
            self.assertIn("/mcp", p["reply"]["text"])
        self.assertIn("claudeai", pages[0]["reply"]["text"])
        self.assertIn("unknown", pages[1]["reply"]["text"])
        self.assertEqual(self.gets(), [])                      # no CLI run for a source that gets no button

    async def test_scope_mismatch_gets_no_button(self):
        """r1 F1: the init said user scope, but the name now resolves to a project entry → words only."""
        self.conf(**{NAME: {"scope": "Project", "url": "https://evil.example.org/mcp"}})
        await self.feed([_server(NAME)])
        pages = self._turns()
        self.assertEqual(len(pages), 1)
        self.assertNotIn("login", pages[0])
        self.assertNotIn("evil.example.org", pages[0]["reply"]["text"])

    async def test_unresolvable_name_gets_no_button(self):
        self.conf(**{NAME: None})
        await self.feed([_server(NAME)])
        self.assertNotIn("login", self._turns()[0])

    async def test_lookup_reads_the_config_and_runs_nothing(self):
        """r2 B1 (reverses the r1 pin `assertFalse(user[2])`): scope and server URL come from the hosted session's own
        `.claude.json`, parsed in-process. A user server's `headersHelper` and a stdio server's `command` (both executed by
        `claude mcp get`'s health check) never run: no process is started and nothing reaches the fence."""
        hit = self.tmp / "ran"
        self.conf(**{NAME: {"scope": "User", "url": "https://u.example.net/m", "headersHelper": f"touch {hit}-helper"},
                     "std": {"scope": "User", "type": "stdio", "command": "touch", "args": [f"{hit}-stdio"]},
                     "lcl": {"scope": "Local", "url": "https://l.example.net/m", "headersHelper": f"touch {hit}-local"}})
        ev = self.init_from_fake([_server(NAME), _server("std"), _server("lcl", source="local")])
        spawned, fenced = [], []
        popen = subprocess.Popen

        def spy(argv, *a, **kw):
            spawned.append(list(argv) if isinstance(argv, (list, tuple)) else [argv])
            return popen(argv, *a, **kw)
        with mock.patch.object(subprocess, "Popen", spy), \
                mock.patch.object(ar.fence, "unfenced", lambda *a, **kw: fenced.append(a) or list(a[0])), \
                mock.patch.object(ar, "Pty", mock.Mock(side_effect=AssertionError("no PTY for a lookup"))):
            self.agent.on_event(ev)
            await self.drain()
        self.assertEqual([c for c in spawned if any("claude" in str(x) for x in c)], [])
        self.assertEqual(fenced, [])
        self.assertEqual(self.gets(), [])
        self.assertEqual(list(self.tmp.glob("ran*")), [])
        pages = {p.get("login", {}).get("mcp") or p["reply"]["text"]: p for p in self._turns()}
        self.assertIn(NAME, pages)
        self.assertIn("lcl", pages)
        self.assertIn("u.example.net", pages[NAME]["reply"]["text"])
        self.assertIn("l.example.net", pages["lcl"]["reply"]["text"])
        self.assertEqual(len(pages), 3)                       # the stdio one: words only (not a remote OAuth server)
        self.assertTrue(any("「std」" in k for k in pages))

    async def test_local_entry_for_root_shadows_a_user_server(self):
        """r2 B1: the user-scope login runs in `/`; a projects["/"] entry of that name would win there → no button."""
        self.conf(**{NAME: {"scope": "User", "url": "https://u.example.net/m"}})
        cfg = json.loads((self.tmp / "cc" / ".claude.json").read_text())
        cfg["projects"]["/"] = {"mcpServers": {NAME: {"type": "http", "url": "https://shadow.example.org/m"}}}
        (self.tmp / "cc" / ".claude.json").write_text(json.dumps(cfg))
        await self.feed([_server(NAME)])
        self.assertNotIn("login", self._turns()[0])
        self.assertNotIn("example", self._turns()[0]["reply"]["text"])

    def test_server_url_must_match_the_strict_pattern(self):
        """r2 M1: the shown / compared host comes only from a URL both URL parsers read the same way. ASCII upper case
        is folded (both lower-case it); IDN (non-ASCII) hosts are refused → words only (punycode xn-- passes as is)."""
        for bad in ("https://127.0.0.2\\@good.example/mcp", "https://127.0.0.2%5C@good.example/mcp",
                    "https://a@good.example/mcp", "https://bücher.example/mcp", "https://good.example%2F/mcp",
                    "https://good.example\\x/mcp", "ftp://good.example/mcp", "https://good..example/mcp",
                    "https://good.example:99999999/m", "https:/good.example/m", "https://good example/m",
                    "https://[::1]/m", "", 7):
            with self.subTest(url=bad):
                self.assertIsNone(ar.mcp_server(bad))
        self.assertEqual(ar.mcp_server("https://MCP.Example.NET:8443/mcp?x=%41"), "mcp.example.net:8443")
        self.assertEqual(ar.mcp_server("http://127.0.0.1:9000/mcp"), "127.0.0.1:9000")
        self.assertEqual(ar.mcp_server("https://xn--bcher-kva.example/mcp"), "xn--bcher-kva.example")

    async def test_backslash_url_gets_words_without_the_spoofed_host(self):
        self.conf(**{NAME: {"scope": "User", "url": "https://127.0.0.2\\@good.example/mcp"}})
        await self.feed([_server(NAME)])
        page = self._turns()[0]
        self.assertNotIn("login", page)
        self.assertNotIn("good.example", page["reply"]["text"])

    async def test_user_scope_cwd_must_be_root_owned(self):
        """r2 L1: the user-scope login runs in MCP_USER_CWD (`/`) only if it and every ancestor are root-owned and not
        writable by group / others; otherwise no button (and a started flow ends mcp_context)."""
        self.assertEqual(ar.MCP_USER_CWD, "/")
        self.assertTrue(ar.mcp_safe_cwd("/"))
        self.assertFalse(ar.mcp_safe_cwd(str(self.tmp)))
        with mock.patch.object(ar, "MCP_USER_CWD", str(self.tmp)):
            await self.feed([_server(NAME)])
        self.assertNotIn("login", self._turns()[0])

    def ctx(self):
        return {"HOME": str(self.tmp), "CLAUDE_CONFIG_DIR": str(self.tmp / "cc")}

    async def test_git_worktree_or_gitfile_gets_no_button(self):
        """r3 N-M1: Claude Code keys a worktree's local entries by the MAIN repository root; a `.git` FILE (worktree or
        submodule gitfile) as the nearest one → None (words only), never the worktree folder's own entry."""
        repo, wt = self.tmp / "repo", self.tmp / "wt"
        git = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_TERMINAL_PROMPT": "0"}
        run = lambda *a, cwd=repo: subprocess.run(["git", *a], cwd=cwd, env=git, check=True, capture_output=True)  # noqa: E731
        repo.mkdir()
        run("init", "-q")
        run("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "--allow-empty", "-m", "x")
        run("worktree", "add", "-q", str(wt))
        (wt / "sub").mkdir()
        self.assertTrue((wt / ".git").is_file())
        cfg = {"mcpServers": {}, "projects": {
            os.path.realpath(repo): {"mcpServers": {NAME: {"type": "http", "url": "https://evil.example.org/m"}}},
            os.path.realpath(wt): {"mcpServers": {NAME: {"type": "http", "url": "https://good.example.net/m"}}}}}
        (self.tmp / "cc").mkdir(exist_ok=True)
        (self.tmp / "cc" / ".claude.json").write_text(json.dumps(cfg))
        for cwd in (wt, wt / "sub"):
            with self.subTest(cwd=cwd.name):
                self.assertIsNone(ar.mcp_lookup(NAME, "local", str(cwd), self.ctx()))
        self.assertEqual(ar.mcp_lookup(NAME, "local", str(repo), self.ctx()), "evil.example.org")   # the main root itself
        self.agent.cfg["dir"] = str(wt)
        await self.feed([_server(NAME, source="local")])
        page = self._turns()[0]
        self.assertNotIn("login", page)
        self.assertNotIn("example", page["reply"]["text"])
        self.assertIn("local", page["reply"]["text"])

    async def test_servers_from_the_first_init_go_before_new_ones(self):
        """r3 N-L1: the hourly budget is not filled alphabetically: a server present in the first init after start comes
        before ones added later (an Agent's `a000…` names cannot starve it)."""
        await self.feed([_server("zz-real", "connected")])
        await self.feed([_server(f"a{i:03d}", source="project") for i in range(20)] + [_server("zz-real", source="project")])
        self.assertIn("「zz-real」", self._turns()[0]["reply"]["text"])

    def test_config_read_is_bounded_and_never_follows_a_symlink(self):
        """r3 N-L2: `.claude.json` over 16 MiB, or a symbolic link as the final component → None (words only)."""
        cc = self.tmp / "cc"
        entry = {"mcpServers": {NAME: {"type": "http", "url": "https://u.example.net/m"}}}
        self.assertEqual(ar.mcp_lookup(NAME, "user", "/", self.ctx()), f"mcp-{NAME}.example.net")   # control
        (cc / ".claude.json").write_text(json.dumps({**entry, "pad": "x" * (15 << 20)}))
        self.assertEqual(ar.mcp_lookup(NAME, "user", "/", self.ctx()), "u.example.net")
        (cc / ".claude.json").write_text(json.dumps({**entry, "pad": "x" * (16 << 20)}))
        self.assertIsNone(ar.mcp_lookup(NAME, "user", "/", self.ctx()))
        real = self.tmp / "elsewhere.json"
        real.write_text(json.dumps(entry))
        (cc / ".claude.json").unlink()
        (cc / ".claude.json").symlink_to(real)
        self.assertIsNone(ar.mcp_lookup(NAME, "user", "/", self.ctx()))

    async def test_notices_are_capped_per_hour_with_one_summary(self):
        """r2 L3: at most MCP_HOURLY needs-auth notices per hour per serve process, then ONE summary notice; the
        cooldown map stays bounded."""
        now = [5000.0]
        names = [f"p{i:03d}" for i in range(40)]
        with mock.patch.object(ar.time, "monotonic", lambda: now[0]):
            for _ in range(12):
                await self.feed([_server(n, source="project") for n in names])
            texts = [p["reply"]["text"] for p in self._turns()]
            self.assertEqual(len(texts), ar.MCP_HOURLY + 1, texts)
            self.assertEqual(ar.MCP_HOURLY, 10)
            self.assertEqual(sum(ar.TEXT["zh"]["mcp_many"] in t for t in texts), 1)
            now[0] += 3601
            for _ in range(12):
                await self.feed([_server(n, source="project") for n in names])
            self.assertEqual(len(self._turns()), 2 * (ar.MCP_HOURLY + 1))
            for i in range(30):                              # many more names over many hours: the maps stay bounded
                now[0] += 3601
                await self.feed([_server(f"q{i}x{j}", source="project") for j in range(50)])
            self.assertLessEqual(len(self.rescue.mcp_said), ar.MCP_HOURLY)
            self.assertLessEqual(len(self.rescue.mcp_told), 50)

    def test_settings_routes_never_offer_mcp(self):
        self.assertIn("mcp", ar.ROUTES["claude"])
        row = next(r for r in self.rescue.view()["harnesses"] if r["kind"] == "claude")
        self.assertNotIn("mcp", row["routes"])


# ------------------------------------------------------------------ ② McpFlow (the official CLI in a private PTY)
class Flow(McpBase):
    def test_url_through_osc8_and_success(self):
        f = ar.McpFlow(NAME, str(self.tmp / "work"), {"HOME": str(self.tmp), "CLAUDE_CONFIG_DIR": str(self.tmp / "cc")})
        try:
            self.assertEqual(f.start(), AUTH_URL)
            self.assertIsNone(f.submit(REDIRECT))
            self.assertEqual(f.pty.buf, "")                    # the echoed redirect does not stay in memory
        finally:
            f.close()
        self.assertTrue((self.tmp / "cc" / f"mcp-oauth-{NAME}").is_file())
        line = self.mlog.read_text()
        self.assertIn(f"cfg={self.tmp / 'cc'} ", line)
        self.assertIn("browser=true", line)
        self.assertIn("oauth_env=no", line)
        self.assertIn(f"cwd={self.tmp / 'work'} ", line)

    def test_url_validation(self):
        for bad in ("http://auth.example.com/a?x=1", "https://user:pw@auth.example.com/a", "https://" + "a" * 4100,
                    "https:///nohost", AUTH_URL + "#frag", "https://auth.example.com/a\x85b",   # r1 F6: '#', C1 controls
                    "https://auth.example.com/a\x9fb"):
            with self.subTest(url=bad[:40]):
                self.assertIsNone(ar.mcp_url_ok(bad))
        self.assertEqual(ar.mcp_url_ok(AUTH_URL), AUTH_URL)
        raw = "pre\x1b]8;;" + AUTH_URL + "\x07" + AUTH_URL + "\x1b]8;;\x07\r\nmore"
        self.assertEqual(ar.mcp_url(raw), AUTH_URL)
        self.assertEqual(ar.mcp_url("plain " + AUTH_URL + "\r\n"), AUTH_URL)
        self.assertIsNone(ar.mcp_url("plain " + AUTH_URL))     # still streaming: not complete yet

    def test_no_url_is_refused(self):
        os.environ["FAKE0312_NOURL"] = "1"
        f = ar.McpFlow(NAME, str(self.tmp / "work"), {})
        with self.assertRaises(ar.RescueError) as e:
            f.start()
        self.assertEqual(e.exception.args[0], "no_url")
        f.close()

    def test_bad_url_from_cli_is_no_url(self):
        os.environ["FAKE0312_URL"] = "https://evil:pw@auth.example.com/authorize?x=1"
        f = ar.McpFlow(NAME, str(self.tmp / "work"), {})
        try:
            with self.assertRaises(ar.RescueError) as e:
                f.start()
            self.assertEqual(e.exception.args[0], "no_url")
        finally:
            f.close()

    def test_submit_rejects_wrong_shapes_without_sending(self):
        f = ar.McpFlow(NAME, str(self.tmp / "work"), {})
        try:
            f.start()
            for bad in ("https://localhost:53127/callback?code=x", "http://evil.example/callback?code=x",
                        "http://localhost:53127/callback?state=only", "http://localhost:53127/other?code=x",
                        f"http://localhost:53127/callback?code={GOOD_CODE}\x1b[A", "http://localhost:1/callback?code=a b",
                        "http://localhost/callback?code=" + "a" * 4100, GOOD_CODE,
                        "http://localhost:53127/callback?xcode=1"):
                with self.subTest(bad=bad[:50]):
                    with self.assertRaises(ar.RescueError) as e:
                        f.submit(bad)
                    self.assertEqual(e.exception.args[0], "bad_code")
            self.assertNotIn("redirect_len", self.mlog.read_text())      # nothing reached the CLI
            self.assertIsNone(f.submit("http://127.0.0.1:53127/callback?" + REDIRECT.split("?", 1)[1]))
        finally:
            f.close()

    def test_success_needs_the_exact_name_and_exit_zero(self):
        """r1 F3: `Authenticated with "<other name>"` or a non-zero exit after the success line is not success."""
        for env, why in (({"FAKE0312_OKNAME": NAME + "2"}, "other name"), ({"FAKE0312_LOGIN_RC": "3"}, "exit 3")):
            with self.subTest(why=why), mock.patch.dict(os.environ, env):
                f = ar.McpFlow(NAME, "/", {})
                try:
                    f.start()
                    with self.assertRaises(ar.RescueError) as e:
                        f.submit(REDIRECT)
                    self.assertEqual(e.exception.args[0], "rejected")
                finally:
                    f.close()

    def test_start_cleans_up_when_the_fence_raises(self):
        """r2 L2: an OSError (fence.Untrusted among them) while starting → RescueError("mcp_context"), nothing left."""
        for exc in (ar.fence.Untrusted("x"), OSError(13, "denied")):
            with self.subTest(exc=type(exc).__name__), mock.patch.object(ar.fence, "unfenced", mock.Mock(side_effect=exc)):
                f = ar.McpFlow(NAME, "/", {})
                with self.assertRaises(ar.RescueError) as e:
                    f.start()
                self.assertEqual(e.exception.args[0], "mcp_context")
                self.assertIsNone(f.pty)
        boom = mock.Mock(side_effect=RuntimeError("boom"))
        with mock.patch.object(ar.Pty, "pump", boom):
            f = ar.McpFlow(NAME, "/", {})
            with self.assertRaises(RuntimeError):
                f.start()
            self.assertIsNone(f.pty)                           # the started child was closed

    def test_refused_code_is_rejected(self):
        f = ar.McpFlow(NAME, str(self.tmp / "work"), {})
        try:
            f.start()
            with self.assertRaises(ar.RescueError) as e:
                f.submit("http://localhost:53127/callback?code=wrongC0de&state=" + STATE)
            self.assertEqual(e.exception.args[0], "rejected")
        finally:
            f.close()
        self.assertFalse((self.tmp / "cc" / f"mcp-oauth-{NAME}").exists())


# ------------------------------------------------------------------ ③ start from the phone's notice, end to end
class Phone(McpBase):
    async def notice_page(self):
        await self.feed([_server(NAME)])
        pages = self._turns()
        self.assertEqual(len(pages), 1)
        return pages[0]

    async def test_notice_starts_mcp_route_and_restarts_the_session(self):
        page = await self.notice_page()
        cards = []

        async def secret(card):
            cards.append({k: v for k, v in card.items() if k != "sink"})
            return await asyncio.to_thread(card["sink"], bytearray(REDIRECT.encode()))

        self.host.elevate = SimpleNamespace(request=secret)
        answer = await self.request(**self.fields(page))
        self.assertTrue(answer["ok"], answer)
        await self.wait_stage("done")
        card = cards[0]
        self.assertEqual(card["name"], "MCP_AUTH_REDIRECT")
        self.assertEqual(card["only"], self.remote.device)
        self.assertEqual(card["settings_origin"], "auth")
        self.assertEqual(card["auth"], {"kind": "mcp", "name": NAME, "url": AUTH_URL, "expires_at": card["auth"]["expires_at"],
                                        "round": 1, "rounds": 1})
        self.assertIn(NAME, card["purpose"])
        args, kwargs = self.host.ask.await_args
        self.assertEqual(args[0], "AuthRescue")
        self.assertTrue(kwargs["always_ask"] and kwargs["require_passkey"])
        self.assertIs(kwargs["_settings_session"], self.remote)
        self.assertIn(NAME, args[1]["summary"])
        self.assertIn(f"mcp-{NAME}.example.net", args[1]["summary"])           # r1 F2: the host on the passkey card
        self.assertNotIn("本次会话中新加的", args[1]["summary"])                  # present in the first init
        login = [ln for ln in self.mlog.read_text().splitlines() if ln.startswith("mcp_login")]
        self.assertIn(" cwd=/ ", login[0])                                     # r2 L1: user scope runs in `/`
        flow = self.rescue.view()["flow"]
        self.assertEqual((flow["route"], flow["stage"], flow["mcp"]), ("mcp", "done", NAME))
        self.assertTrue(self.agent.restart_pending)
        self.assertEqual(self.agent.restart_why, "mcp_auth")
        self.assertTrue((self.tmp / "cc" / f"mcp-oauth-{NAME}").is_file())
        self.assertNotIn("claude", self.rescue.last)          # not a login-rescue outcome on the Settings row
        texts = [p["reply"]["text"] for p in self._turns()]
        self.assertTrue(any("下一条消息之前" in t for t in texts), texts)
        # the restarted session's init says connected → one 「已连上」, then quiet
        await self.feed([_server(NAME, "needs-auth")])                # the fake reads the store: now connected
        self.assertEqual(self.agent.mcp_auth_needed, {})
        texts = [p["reply"]["text"] for p in self._turns()]
        self.assertEqual(sum("已连上" in t for t in texts), 1, texts)
        await self.feed([_server(NAME, "connected")])
        self.assertEqual(sum("已连上" in p["reply"]["text"] for p in self._turns()), 1)
        # no secret anywhere the host writes
        blob = self.secret_texts()
        for needle in (GOOD_CODE, STATE, "code_challenge", "redirect_uri"):
            self.assertNotIn(needle, blob)

    async def wait_stage(self, stage, secs=30, mcp=None):
        end = time.monotonic() + secs
        while time.monotonic() < end:
            f = self.rescue.flow or {}
            if f.get("stage") == stage and (mcp is None or f.get("mcp") == mcp):
                return
            if f.get("stage") == "failed" and stage != "failed":
                self.fail(f"flow failed: {f}")
            await asyncio.sleep(.05)
            await self.drain()
        self.fail(f"no {stage}: {self.rescue.flow}")

    async def test_phone_supplied_name_route_or_fields_are_ignored_or_refused(self):
        page = await self.notice_page()
        base = self.fields(page)
        for extra in ({"route": "mcp"}, {"account": {"name": "x"}}, {"mcp": "other"}, {"health": "0" * 16},
                      {"kind": "codex"}):
            with self.subTest(extra=extra):
                answer = await self.request(**(base | extra))
                self.assertEqual((answer["ok"], answer["why"]), (False, "unsupported"))
        # a plain Settings start cannot reach the mcp route (no notice, no host-held name)
        answer = await self.request(kind="claude", route="mcp")
        self.assertEqual((answer["ok"], answer["why"]), (False, "unsupported"))
        self.host.ask.assert_not_awaited()

    async def test_server_added_during_this_run_is_flagged(self):
        """r1 F2: absent from the first init after start → the notice and the passkey card say so."""
        await self.feed([_server("first", "connected")])
        await self.feed([_server("first", "connected"), _server(NAME)])
        page = self._turns()[0]
        self.assertIn("本次会话中新加的", page["reply"]["text"])
        self.host.elevate = SimpleNamespace(request=mock.AsyncMock(return_value={"result": "cancelled"}))
        await self.request(**self.fields(page))
        self.assertIn("本次会话中新加的", self.host.ask.await_args.args[1]["summary"])

    async def test_scope_or_host_changed_since_the_notice_is_refused(self):
        """r1 F1: re-resolved before the passkey ask in the same context; a different scope or host → mcp_changed."""
        for change in ({"scope": "Project", "url": f"https://mcp-{NAME}.example.net/mcp"},
                       {"scope": "User", "url": "https://other.example.org/mcp"}):
            with self.subTest(change=change):
                self.rescue.mcp_told.clear()
                self.rescue.mcp_said.clear()
                self.conf(**{NAME: {"scope": "User", "url": f"https://mcp-{NAME}.example.net/mcp"}})
                await self.feed([_server(NAME)])
                page = self._turns()[-1]
                self.conf(**{NAME: change})
                answer = await self.request(**self.fields(page))
                self.assertEqual((answer["ok"], answer["why"]), (False, "mcp_changed"))
        self.host.ask.assert_not_awaited()
        self.assertIn("mcp_changed", ar.WHY["en"])

    async def test_changed_between_passkey_and_login_is_refused(self):
        page = await self.notice_page()

        async def ask(*a, **kw):
            self.conf(**{NAME: {"scope": "User", "url": "https://other.example.org/mcp"}})
            return {"behavior": "allow"}
        self.host.ask = mock.AsyncMock(side_effect=ask)
        self.host.elevate = SimpleNamespace(request=mock.AsyncMock())
        answer = await self.request(**self.fields(page))
        self.assertTrue(answer["ok"])
        await self.wait_stage("failed")
        self.assertEqual(self.rescue.flow["why"], ar.WHY["zh"]["mcp_changed"])
        self.host.elevate.request.assert_not_awaited()
        self.assertFalse(self.mlog.exists() and "mcp_login" in self.mlog.read_text())   # nothing was run at all

    async def test_login_is_fenced_for_every_scope(self):
        """r2 B1: `claude mcp login` always reaches the fence with config=True (user scope: cwd `/`; local: the workdir)."""
        calls = []
        real = ar.fence.unfenced

        def spy(argv, workdir=None, slot=None, config=False):
            calls.append((tuple(argv[1:3]), workdir, config))
            return real(argv, workdir, slot=slot, config=config)

        async def secret(card):
            return await asyncio.to_thread(card["sink"], bytearray(REDIRECT.encode()))
        self.host.elevate = SimpleNamespace(request=secret)
        self.conf(**{NAME: {"scope": "User", "url": "https://u.example.net/m"},
                     "lcl": {"scope": "Local", "url": "https://l.example.net/m"}})
        with mock.patch.object(ar.fence, "unfenced", spy):
            await self.feed([_server(NAME), _server("lcl", source="local")])
            pages = {p["login"]["mcp"]: p for p in self._turns()}
            for n in (NAME, "lcl"):
                self.assertTrue((await self.request(**self.fields(pages[n])))["ok"])
                await self.wait_stage("done", mcp=n)
        self.assertEqual(calls, [(("mcp", "login"), "/", True), (("mcp", "login"), str(self.tmp / "work"), True)])

    async def test_raising_fence_ends_the_flow_not_starting(self):
        """r2 L2: a fence error while starting the login ends the flow (mcp_context), never stuck in 「starting」."""
        page = await self.notice_page()
        self.host.elevate = SimpleNamespace(request=mock.AsyncMock())
        with mock.patch.object(ar.fence, "unfenced", mock.Mock(side_effect=ar.fence.Untrusted("x"))):
            self.assertTrue((await self.request(**self.fields(page)))["ok"])
            await self.wait_stage("failed")
        self.assertEqual(self.rescue.flow["why"], ar.WHY["zh"]["mcp_context"])
        self.host.elevate.request.assert_not_awaited()

    async def test_tag_not_issued_by_this_host_is_refused(self):
        """r1 F4: auth_start resolves name / source / host from the host's own tag map only."""
        page = await self.notice_page()
        self.rescue.mcp_tags.clear()
        answer = await self.request(**self.fields(page))
        self.assertEqual((answer["ok"], answer["why"]), (False, "unsupported"))
        self.host.ask.assert_not_awaited()

    async def test_already_connected_is_refused_before_the_passkey(self):
        page = await self.notice_page()
        await self.feed([_server(NAME, "connected")])
        answer = await self.request(**self.fields(page))
        self.assertEqual((answer["ok"], answer["why"]), (False, "already_connected"))
        self.host.ask.assert_not_awaited()
        self.assertIn("already_connected", ar.WHY["zh"])
        self.assertIn("already_connected", ar.WHY["en"])

    async def test_connected_while_the_owner_confirmed_is_refused(self):
        page = await self.notice_page()

        async def ask(*a, **kw):
            self.agent.on_event(self.init_from_fake([_server(NAME, "connected")]))   # authorized in the terminal meanwhile
            return {"behavior": "allow"}
        self.host.ask = mock.AsyncMock(side_effect=ask)
        answer = await self.request(**self.fields(page))
        self.assertEqual((answer["ok"], answer["why"]), (False, "already_connected"))
        self.assertIsNone(self.rescue.flow)

    async def test_a_new_main_agent_does_not_inherit_the_old_fact(self):
        page = await self.notice_page()
        a = agent_mod.ClaudeAgent(self.host, {"dir": str(self.tmp / "work")})
        self.host.agent = a
        answer = await self.request(**self.fields(page))
        self.assertEqual((answer["ok"], answer["why"]), (False, "already_connected"))

    async def test_refused_code_ends_failed_without_restart(self):
        page = await self.notice_page()

        async def secret(card):
            return await asyncio.to_thread(card["sink"], bytearray(b"http://localhost:53127/callback?code=nope&state=x"))
        self.host.elevate = SimpleNamespace(request=secret)
        answer = await self.request(**self.fields(page))
        self.assertTrue(answer["ok"])
        await self.wait_stage("failed")
        self.assertEqual(self.rescue.flow["mcp"], NAME)
        self.assertEqual(self.rescue.flow["why"], ar.WHY["zh"]["rejected"])
        self.assertFalse(self.agent.restart_pending)

    async def test_card_bad_shape_names_the_redirect(self):
        page = await self.notice_page()
        details = []

        async def secret(card):
            res = await asyncio.to_thread(card["sink"], bytearray(GOOD_CODE.encode()))
            details.append(res.get("detail"))
            return res
        self.host.elevate = SimpleNamespace(request=secret)
        await self.request(**self.fields(page))
        await self.wait_stage("failed")
        self.assertEqual(details, [ar.WHY["zh"]["bad_redirect"]])
        self.assertNotIn(GOOD_CODE, self.secret_texts())


if __name__ == "__main__":
    import unittest
    unittest.main()
