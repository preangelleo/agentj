"""R-0101: Cloudflare's official CLI (`cf`), installed on demand and run only through Agent J's wrapper.

Never in the wheel. `agentj cloudflare install` downloads the official Node.js 24.24.0 build for this computer (tarball and
`bin/node` SHA-256 pinned below, checked again before every run) and cf@1.0.0 from the pinned lockfile (`npm ci`,
every tarball checked against its SHA-512) into ~/.local/share/agentj-cf — the owner's own Node is never used or touched.
Every installed file is pinned (cloudflare_tree.json) and checked again before every run. The phone secret card saves the
token there (`.env`, 0600; the folder is a credential store for every shell command). `agentj cf …` never reads it: the
CLI refuses what stores credentials, updates cf, runs a project folder or starts cloudflared / docker
(cloudflare_commands.txt, generated from the pinned bundle) and hands the rest to `agentj secret run` — serve reads the
token and starts launch() (a one-line launcher in the install, bound by the owner's Face ID once). launch() forces
telemetry and cf's hand-off to other installed copies off, runs from `/` with a throw-away HOME, an allow-listed
environment and guard.cjs (cf loads code from its own folder only). The token never reaches argv, logs or output."""
from __future__ import annotations

import hashlib
import json
import os
import pathlib
import platform
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.parse
import urllib.request

VERSION = "1.0.0"
INTEGRITY = "sha512-sTyJsNgozO6yHI7l5U1pNdshUXbiHB/bsY7RgPp2Nxx5d3tAkKkyV25+Ql5bXIRw30y5ucX1UY+Sy5qCihmyFg=="
NAME = "CLOUDFLARE_API_TOKEN"
NODE_VERSION = "24.24.0"            # inside cf's engines (^22.23 || ^24.22 || ^26.12); nodejs.org SHASUMS256.txt = npmmirror's
NODE = {"linux-x64": ("e18f625c59096773a08eabc889e41a9b44a265478ca3ad36441b66f8216dde17",
                      "33a44002e9325102d5c6b62ded489d780fa5de598991538bc3c83187718ce48f"),
        "linux-arm64": ("1d72b6c0f94bed300f455af7a57c373b1b899cf6768c51176b336a200db5de31",
                        "b8f5804352b9aa4f85b08680b5f0f9d98b3fa1f8962ba6666b81bc9d4e1bc04d"),
        "darwin-x64": ("9f749d88dc6e897408052afabe47634f9543b3f79a1e019324cbc8adba4c4862",
                       "2e7ddcf69ddc3c213d7bf1e9d01cfa979e8b2d55473968f74c3f2f8d7de987b1"),
        "darwin-arm64": ("b44dda7ea8b483f634fc68905757ce3f75f20a52467d748a12dfc364eb605960",
                         "83f766c7d54f39f0f8f99bf6ae4364c1db505399c2fb270155d3d975d2789c37")}   # (tarball, bin/node)
NODE_SOURCES = ("https://nodejs.org/dist", "https://registry.npmmirror.com/-/binary/node")
LOCK = pathlib.Path(__file__).with_name("cloudflare_lock.json")
REGISTRIES = ("https://registry.npmjs.org", "https://registry.npmmirror.com")
FORCED = {"DO_NOT_TRACK": "1", "CF_SEND_TELEMETRY": "false", "CF_QUIET": "1", "CI": "true", "CF_DELEGATION": "1",
          "WRANGLER_SEND_METRICS": "false", "NO_UPDATE_NOTIFIER": "1"}     # CF_DELEGATION: never hand off to another cf
NODE_FLAGS = ("--no-global-search-paths",)          # no ~/.node_modules, ~/.node_libraries or <prefix>/lib/node
KEEP = {"LANG", "TERM", "TZ", "NO_COLOR", "FORCE_COLOR", "COLUMNS", "NODE_USE_ENV_PROXY", *(
    p + s for p in ("HTTPS_", "HTTP_", "NO_", "ALL_", "https_", "http_", "no_", "all_") for s in ("PROXY", "proxy"))}
VALUED = {"-z", "--zone", "--profile", "-m", "--mode", "--persist-to", "--event-code"}     # cf's global string options
BOOLS = {"-q", "--quiet", "--local", "--temporary-account", "-h", "--help", "-v", "--version"}   # cf's global booleans
FLAGS_REFUSED = ("--profile", "--temporary-account", "--event-code", "--local", "--persist-to")
TABLE = pathlib.Path(__file__).with_name("cloudflare_commands.txt")
TREE = pathlib.Path(__file__).with_name("cloudflare_tree.json")     # tests/cf_tree_gen.py, from every lockfile tarball
LAUNCHER = ('"""Agent J: `agentj cf` runs this through `agentj secret run` (written by `agentj cloudflare install`)."""\n'
            "import os, sys\n"
            "here = os.path.dirname(os.path.abspath(__file__))\n"
            "sys.path[:] = [p for p in sys.path if os.path.abspath(p or '.') != here]\n"
            "from agentj.cloudflare import launch\n"
            "sys.exit(launch(sys.argv[1:]))\n")
GUARD = """'use strict';
// Agent J: cf loads code only from its own folder (and node's built-ins); nothing planted above it.
const { registerHooks } = require('node:module');
const { pathToFileURL } = require('node:url');
const path = require('node:path');
const ROOT = pathToFileURL(path.dirname(__filename) + path.sep).href;
registerHooks({
  resolve(specifier, context, nextResolve) {
    const r = nextResolve(specifier, context);
    if (r && typeof r.url === 'string' && !r.url.startsWith('node:') && !r.url.startsWith(ROOT)) {
      const e = new Error(`Cannot find module '${specifier}' (outside cf's folder)`);
      e.code = (context.conditions || []).includes('require') ? 'MODULE_NOT_FOUND' : 'ERR_MODULE_NOT_FOUND';
      throw e;
    }
    return r;
  },
});
"""
ID_ARG = "--agentj-id="
HEX32 = re.compile(r"[0-9a-f]{32}")
PRIVATE = re.compile(r"[0-9a-f]{32}|[^\s@]+@[^\s@]+|\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}\b", re.I)
PERMS = ("Zone · Zone · Read", "Zone · DNS · Read", "Account · Account Settings · Read", "Account · Workers Scripts · Read",
         "Account · Workers R2 Storage · Read")
NO_TOKEN = ("还没有 Cloudflare token：运行 `agentj cloudflare setup`，主人在手机密钥卡上贴入。/ No Cloudflare token yet: run "
            "`agentj cloudflare setup`; the owner pastes it on the phone secret card.")
NO_PLATFORM = ("这台 Agent J 主机（{p}）没有 Node.js 官方安装包，cf 装不了；支持 Linux（glibc）与 macOS 的 x64 / arm64。/ No official "
               "Node.js build for this computer ({p}); cf runs on Linux (glibc) and macOS, x64 or arm64.")


def root() -> pathlib.Path:
    return pathlib.Path.home() / ".local/share/agentj-cf"


def token_path() -> pathlib.Path:
    return root() / ".env"


def tool_dir() -> pathlib.Path:
    return root() / f"cf-{VERSION}"


def node_bin(base: pathlib.Path | None = None) -> pathlib.Path:
    return (base or tool_dir()) / "node/bin/node"


def node_argv(home: pathlib.Path, base: pathlib.Path | None = None) -> list:
    """node + flags: r4 M1 — Node's permission model: read only cf's own folder and the throw-away HOME, write only that
    HOME; no child processes, workers or native add-ons (no `--file /proc/self/environ`, nothing spawned with the token)."""
    base = base or tool_dir()
    b, h = os.path.realpath(base), os.path.realpath(home)
    return [str(node_bin(base)), *NODE_FLAGS, "--permission", f"--allow-fs-read={b}/node_modules",
            f"--allow-fs-read={b}/guard.cjs", f"--allow-fs-read={h}", f"--allow-fs-write={h}",
            "--allow-fs-read=/.env*", "--require", str(guard_path(base))]       # cf stats ./.env*: cwd is /


def launcher_path(base: pathlib.Path | None = None) -> pathlib.Path:
    return (base or tool_dir()) / "run/cf.py"


def guard_path(base: pathlib.Path | None = None) -> pathlib.Path:
    return (base or tool_dir()) / "guard.cjs"


def _private(p: pathlib.Path) -> pathlib.Path:
    p.mkdir(mode=0o700, parents=True, exist_ok=True)
    if p.is_symlink() or not p.is_dir():
        raise OSError(f"{p} is not a directory")
    os.chmod(p, 0o700)
    return p


def platform_key(system: str | None = None, machine: str | None = None, libc: str | None = None) -> str | None:
    system = system or sys.platform
    machine = (machine or platform.machine()).lower()
    arch = {"x86_64": "x64", "amd64": "x64", "aarch64": "arm64", "arm64": "arm64"}.get(machine)
    if system.startswith("linux"):
        libc = platform.libc_ver()[0] if libc is None else libc
        key = f"linux-{arch}" if libc == "glibc" else None
    elif system == "darwin":
        key = f"darwin-{arch}"
    else:
        key = None
    return key if key in NODE else None


def _sha256(path) -> str | None:
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        return None
    with os.fdopen(fd, "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            return None
        h = hashlib.sha256()
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def node_ok(base: pathlib.Path | None = None) -> bool:
    """The private Node's bytes are exactly the pinned official build (checked before every run)."""
    key = platform_key()
    return bool(key) and _sha256(node_bin(base)) == NODE[key][1]


def tree_digest(rows) -> str:
    return hashlib.sha256("".join(f"{r}\0{h}\n" for r, h in sorted(rows)).encode()).hexdigest()


def dir_digest(path: pathlib.Path) -> str | None:
    """tree_digest of a package folder; None when anything in it is a link or not a regular file / folder."""
    rows = []
    for d, subs, files in os.walk(path):
        for n in subs + files:
            p = os.path.join(d, n)
            if os.path.islink(p) or not (os.path.isdir(p) or os.path.isfile(p)):
                return None
        for n in files:
            h = _sha256(os.path.join(d, n))
            if h is None:
                return None
            rows.append((os.path.relpath(os.path.join(d, n), path), h))
    return tree_digest(rows)


def tree_problem(base: pathlib.Path | None = None) -> str | None:
    """Every package folder in node_modules is one the lockfile pins, byte for byte; .bin holds only links into it."""
    base = base or tool_dir()
    nm = base / "node_modules"
    try:
        pinned = json.loads(TREE.read_text())["packages"]
        names = []
        for top in sorted(os.listdir(nm)):
            p = nm / top
            if top == ".bin" and p.is_dir() and not p.is_symlink():
                for b in os.listdir(p):
                    t = os.readlink(p / b)          # OSError (not a link) → refused below
                    if t.startswith("/") or os.path.normpath(os.path.join(".bin", t)).startswith(".."):
                        return f"node_modules/.bin/{b}"
                continue
            if top.startswith("@") and p.is_dir() and not p.is_symlink():
                names += [f"{top}/{n}" for n in sorted(os.listdir(p))]
            else:
                names.append(top)
    except (OSError, ValueError, KeyError, TypeError):
        return "node_modules unreadable"
    if "cf" not in names:
        return "node_modules/cf missing"
    for n in names:
        if n not in pinned or os.path.islink(nm / n) or dir_digest(nm / n) != pinned[n]:      # r4 L1: no linked package
            return f"node_modules/{n}"
    return None


def aux_ok(base: pathlib.Path | None = None) -> bool:
    """The launcher and the module guard are exactly what this version writes."""
    want = {launcher_path(base): LAUNCHER, guard_path(base): GUARD}
    return all(_sha256(p) == hashlib.sha256(t.encode()).hexdigest() for p, t in want.items())


def record(base: pathlib.Path | None = None) -> dict | None:
    base = base or tool_dir()
    try:
        rec = json.loads((base / "agentj-install.json").read_text())
    except (OSError, ValueError):
        return None
    ok = (isinstance(rec, dict) and rec.get("version") == VERSION and rec.get("integrity") == INTEGRITY
          and (base / "node_modules/cf/bin/cf").is_file())
    return rec if ok else None


def _fetch(url: str, dest: pathlib.Path) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": "agentj"})
    with urllib.request.urlopen(req, timeout=120) as r, open(dest, "wb") as f:      # noqa: S310 — fixed https sources
        shutil.copyfileobj(r, f, 1 << 20)


def _node(stage: pathlib.Path, key: str) -> str | None:
    """Download the pinned official Node build into stage/node; None, or what went wrong."""
    name = f"node-v{NODE_VERSION}-{key}"
    tar = stage / f"{name}.tar.xz"
    for src in NODE_SOURCES:
        try:
            _fetch(f"{src}/v{NODE_VERSION}/{name}.tar.xz", tar)
        except (OSError, ValueError):
            continue
        if _sha256(tar) == NODE[key][0]:
            break
    else:
        return "Node.js download / SHA-256"
    out = stage / "node"
    try:
        with tarfile.open(tar) as t:
            members = t.getmembers()
            for m in members:
                rel = m.name.split("/", 1)[1] if "/" in m.name else ""
                if m.name.split("/", 1)[0] != name or rel.startswith("/") or ".." in rel.split("/") or not (
                        m.isfile() or m.isdir() or m.issym() and not m.linkname.startswith("/")
                        and ".." not in os.path.normpath(os.path.join(os.path.dirname(rel), m.linkname)).split("/")):
                    return "Node.js archive layout"
            t.extractall(stage, members=members, **({"filter": "data"} if hasattr(tarfile, "data_filter") else {}))
        os.replace(stage / name, out)
    except (OSError, tarfile.TarError):
        return "Node.js archive"
    finally:
        tar.unlink(missing_ok=True)
    return None if _sha256(out / "bin/node") == NODE[key][1] else "Node.js binary SHA-256"


def _verify(stage: pathlib.Path) -> str | None:
    try:
        meta = json.loads((stage / "node_modules/.package-lock.json").read_text())["packages"]["node_modules/cf"]
        pkg = json.loads((stage / "node_modules/cf/package.json").read_text())
    except (OSError, ValueError, KeyError, TypeError):
        return "installed tree unreadable"
    if meta.get("integrity") != INTEGRITY or pkg.get("version") != VERSION or pkg.get("name") != "cf":
        return "cf integrity / version mismatch"
    (stage / "node_modules/.package-lock.json").unlink()     # r6 I1: npm's record, unpinned and unused by cf: gone
    problem = tree_problem(stage)
    if problem:
        return f"{problem} differs from the pinned files"
    with tempfile.TemporaryDirectory(dir=stage) as tmp:
        r = subprocess.run([*node_argv(pathlib.Path(tmp), stage), str(stage / "node_modules/cf/bin/cf"), "--version"], cwd="/",
                           capture_output=True, text=True, timeout=60, env=_base_env(os.environ, pathlib.Path(tmp)))
    return None if r.returncode == 0 and r.stdout.strip() == VERSION else "cf --version probe failed"


def install(env=None, out=print) -> int:
    env = dict(os.environ if env is None else env)
    key = platform_key()
    if not key:
        out(NO_PLATFORM.format(p=f"{sys.platform} {platform.machine()}"))
        return 3
    if record() and node_ok() and aux_ok() and not tree_problem():
        out(f"cf {VERSION}: 已安装 / already installed ({tool_dir()})")
        return 0
    base = _private(root())
    stage = pathlib.Path(tempfile.mkdtemp(prefix=".stage-", dir=base))
    try:
        problem = _node(stage, key)
        if problem:
            out(f"cf {VERSION} 安装失败：{problem}（网络或下载源；稍后重试）。/ install failed: {problem}; retry later.")
            return 4
        (stage / "package.json").write_text(json.dumps({"name": "agentj-cloudflare", "private": True,
                                                        "dependencies": {"cf": VERSION}}))
        shutil.copyfile(LOCK, stage / "package-lock.json")
        for f in (".npm-user", ".npm-global"):          # empty npm config: no user registry, token or script setting
            (stage / f).write_text("")
        (stage / "run").mkdir(mode=0o700)
        launcher_path(stage).write_text(LAUNCHER)
        guard_path(stage).write_text(GUARD)
        node = str(node_bin(stage))
        npm_home = _private(stage / ".npm-home")       # N7: npm gets the allow-list too, never the Agent's NODE_* / LD_*
        npm_env = _base_env(env, npm_home)
        npm_env.update(NPM_CONFIG_USERCONFIG=str(stage / ".npm-user"), NPM_CONFIG_GLOBALCONFIG=str(stage / ".npm-global"),
                       PATH=os.pathsep.join((os.path.dirname(node), "/usr/bin", "/bin")))
        problem = "download"
        for registry in REGISTRIES:     # integrity comes from the pinned lockfile whichever registry serves the bytes
            try:
                r = subprocess.run([node, str(stage / "node/lib/node_modules/npm/bin/npm-cli.js"), "ci", "--ignore-scripts",
                                    "--omit=dev", "--no-audit", "--no-fund", "--cache", str(stage / ".npm-cache"),
                                    "--registry", registry], cwd=stage, env=npm_env, capture_output=True, text=True,
                                   timeout=900)
            except (OSError, subprocess.SubprocessError):
                continue
            if r.returncode == 0:
                problem = _verify(stage)
                break
        if problem:
            out(f"cf {VERSION} 安装失败：{problem}（网络或 npm 源；稍后重试）。/ install failed: {problem}; retry later.")
            return 4
        for d in (".npm-cache", ".npm-home"):
            shutil.rmtree(stage / d, ignore_errors=True)
        (stage / "agentj-install.json").write_text(json.dumps({"version": VERSION, "integrity": INTEGRITY, "node": NODE_VERSION,
                                                               "platform": key, "at": int(time.time())}))
        if tool_dir().exists():
            shutil.rmtree(tool_dir())
        os.replace(stage, tool_dir())
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    out(f"cf {VERSION}: 已安装（自带 Node {NODE_VERSION}，均已校验）/ installed with its own Node {NODE_VERSION}, all checked → "
        f"{tool_dir()}")
    return 0


def token_value(env) -> str | None:
    """The token `agentj secret run` put in launch()'s environment (the card writes `CLOUDFLARE_API_TOKEN=…`)."""
    raw = env.get(NAME) or ""
    return raw if 20 <= len(raw) <= 4096 and not any(c.isspace() for c in raw) else None


def token_saved() -> str:
    """'saved' / 'missing' / 'invalid' from the file's metadata only — the CLI never opens the token."""
    try:
        st = os.lstat(token_path())
    except FileNotFoundError:
        return "missing"
    except OSError:
        return "invalid"
    ok = stat.S_ISREG(st.st_mode) and st.st_uid == os.getuid() and not st.st_mode & 0o077 and 20 <= st.st_size <= 1 << 16
    return "saved" if ok else "invalid"


_TREE: list = []


def _tree() -> dict:
    """cloudflare_commands.txt → {word: {…, "": codes}}."""
    if not _TREE:
        root: dict = {}
        stack = [root]
        for line in TABLE.read_text(encoding="utf-8").splitlines():
            if not line.strip() or line.startswith("#"):
                continue
            depth = len(line) - len(line.lstrip(" "))
            word, _, codes = line.strip().partition(" ")
            node = stack[depth].setdefault(word, {})
            if codes:
                node[""] = codes
            del stack[depth + 1:]
            stack.append(node)
        _TREE.append(root)
    return _TREE[0]


def _tokens(args) -> list:
    """[(word, how)] before `--`: how 'w' a word, 'v' surely a flag's value, 'a' maybe one. yargs reads `--flag word` as
    flag=word unless the flag is a known boolean, and a boolean still takes a following `true` / `false`."""
    out, prev = [], None
    for a in args:
        if a == "--":
            break
        if a.startswith("-") and len(a) > 1:
            prev = None if "=" in a else "v" if a in VALUED else "b" if a in BOOLS else "a"
            continue
        how = "v" if prev == "b" and a in ("true", "false") else "a" if prev == "b" and a.lower() in ("true", "false") else (
            prev if prev in ("v", "a") else "w")
        out.append((a, how))
        prev = None
    return out


def classify(args) -> set:
    """Codes of every command cf could run for these words (cloudflare_commands.txt); a word after an unknown flag is
    tried both as the flag's value and as a command word. Unknown words / bare groups only print help: 'r'."""
    toks, out, seen = _tokens(args), set(), set()

    def walk(node, i):
        if (id(node), i) in seen:
            return
        seen.add((id(node), i))
        while i < len(toks) and toks[i][1] == "v":
            i += 1
        if i >= len(toks):
            out.add(node.get("", "r"))
            return
        word, how = toks[i]
        if how == "a":
            walk(node, i + 1)
        child = node.get(word) if word else None
        if child is None:
            out.add(node.get("", "r"))
        elif set(child) <= {""}:
            out.add(child.get("", "s"))
        else:
            walk(child, i + 1)
    walk(_tree(), 0)
    return {c for codes in out for c in codes}


def _switch(args, names: tuple) -> bool:
    """yargs' value of a boolean switch: the last of `--x`, `--x true|false`, `--x=v`, `--no-x` before `--` wins and only
    the literal `true` (or the bare switch) is true. A short cluster holding it (`-qh`) or any other spelling: false."""
    last, i = False, 0
    while i < len(args) and args[i] != "--":
        a = args[i]
        key, eq, val = a.partition("=")
        if key in names:
            nxt = args[i + 1] if i + 1 < len(args) else ""
            if eq:
                last = val == "true"
            elif nxt.lower() in ("true", "false"):
                last, i = nxt == "true", i + 1
            else:
                last = True
        elif any(re.fullmatch(r"--no-" + re.escape(n.lstrip("-")) + r"(=.*)?", a, re.I) for n in names if n.startswith("--")) or (
                re.fullmatch(r"-[A-Za-z]{2,}", a) and any(n[1:] in a[1:] for n in names if len(n) == 2)):
            last = False
        i += 1
    return last


def _only(args, flag: str, odd: str) -> bool:
    head = args[:args.index("--")] if "--" in args else args
    return not any(re.fullmatch(odd, a.split("=")[0], re.I) and a.split("=")[0] not in (flag, "--no-" + flag[2:])
                   for a in head)


def dry_run(args) -> bool:
    """cf would only print the request: `--dry-run` really on (`--dryRun` and other spellings: not trusted)."""
    return _only(args, "--dry-run", r"--(?:no-)?dry-?run") and _switch(args, ("--dry-run",))


def help_only(args) -> bool:
    """cf would only print help: `--help` / `-h` really on."""
    return _only(args, "--help", r"--(?:no-)?help") and _switch(args, ("--help", "-h"))


def _names_private_path(a: str) -> bool:
    """r5 M1b: every path Node lets cf read lies under agentj-cf (or is /.env*): an argument naming agentj-cf or with a
    `.env…` path segment is refused, so a link planted there can't be handed to `--file` (the permission model follows links)."""
    t = a
    for _ in range(3):
        t = urllib.parse.unquote(t)
    t = t.lower()
    if "agentj-cf" in t:
        return True
    return any(seg.startswith(".env") for seg in re.split(r"[/=@:]", t))   # r6 N1: `//.env…`, `@.env`, `--x=.env`, `file:`


def refusal(args) -> str | None:
    if any(_names_private_path(a) for a in args):
        return ("Agent J 不让 cf 读取 Agent J 自己的文件夹或 .env 文件。/ Agent J does not let cf read its own folder or a "
                ".env file.")
    head = [a.split("=", 1)[0] for a in args[:args.index("--")] if a.startswith("-")] if "--" in args else [
        a.split("=", 1)[0] for a in args if a.startswith("-")]
    bad = next((f for f in FLAGS_REFUSED if f in head), None)
    if bad:
        return (f"Agent J 不用 `{bad}`：只用手机密钥卡里的 token、只连线上账户。/ Agent J refuses `{bad}`: it uses only the "
                "phone-card token against the live account.")
    if "x" in classify(args):
        return ("Agent J 不让 cf 登录、保存凭据、自我更新、运行项目文件夹或在本机起 cloudflared / docker（部署请在项目里用 "
                "wrangler）。token 只走 `agentj cloudflare setup`。/ Agent J does not let cf log in, store credentials, update "
                "itself, run a project folder or start cloudflared / docker here (deploy with wrangler in the project); the "
                "token comes only from `agentj cloudflare setup`.")
    words = [t for t, _ in _tokens(args)]
    if any(w in ("cli", "docs") for w in words[:3]) and "search" in words[:4]:
        tail = args[[i for i, a in enumerate(args) if a == "search"][0] + 1:]
        if any(PRIVATE.search(a.split("=", 1)[-1]) for a in tail if a != "--"):
            return ("搜索词会发给 Cloudflare：去掉域名、ID、邮箱，只描述动作和资源类型。/ Search text goes to Cloudflare: drop "
                    "domains, IDs and e-mail addresses; describe only the action and resource type.")
    return None


def _base_env(env, home: pathlib.Path) -> dict:
    """An allow-list: locale, terminal, proxies (TLS stays verified), the forced switches, a throw-away HOME and PATH
    /usr/bin:/bin (root-owned: no planted npm / cloudflared / git). No NODE_* / SSL_* / CA override, no CLOUDFLARED_PATH."""
    child = {k: v for k, v in env.items() if k in KEEP or k.startswith("LC_")}
    child.update(FORCED, HOME=str(home), TMPDIR=str(home), XDG_CONFIG_HOME=str(home / ".config"),
                 XDG_DATA_HOME=str(home / ".local/share"), XDG_CACHE_HOME=str(home / ".cache"),
                 XDG_STATE_HOME=str(home / ".local/state"), PATH="/usr/bin:/bin")
    return child


def child_env(env, token: str, home: pathlib.Path, api_base: str | None = None, ids: dict | None = None) -> dict:
    """`api_base`: tests' recorded-response server, passed in code only — no variable or flag reaches it."""
    child = _base_env(env, home)
    child.update({k: v for k, v in (ids or {}).items() if k in ("CLOUDFLARE_ACCOUNT_ID", "CLOUDFLARE_ZONE_ID")
                  and HEX32.fullmatch(v)})       # identifiers, not secrets
    if api_base:
        child["CLOUDFLARE_API_BASE_URL"] = api_base
    child[NAME] = token
    return child


class _Text:
    """A text stream (redirected in-process) taking cf's bytes."""
    def __init__(self, stream):
        self.stream = stream

    def write(self, b: bytes):
        self.stream.write(b.decode("utf-8", "replace"))

    def flush(self):
        self.stream.flush()


def _streams(stdout, stderr):
    stdout = stdout or getattr(sys.stdout, "buffer", None) or _Text(sys.stdout)
    stderr = stderr or getattr(sys.stderr, "buffer", None) or _Text(sys.stderr)
    return stdout, stderr, lambda s: stderr.write((s + "\n").encode())


def ready(base: pathlib.Path | None = None) -> str | None:
    """None, or why cf may not run: installed, its Node, launcher, guard and every package file as pinned."""
    if not record(base):
        return "cf 还没装：运行 `agentj cloudflare install`。/ cf is not installed: run `agentj cloudflare install`."
    problem = None if node_ok(base) and aux_ok(base) else "Node / launcher"
    problem = problem or tree_problem(base)
    if problem:
        return (f"cf 的安装被改动（{problem}）：再运行一次 `agentj cloudflare install`。/ cf's install changed ({problem}): run "
                "`agentj cloudflare install` again.")
    return None


def launch(args, env=None, stdout=None, stderr=None, api_base: str | None = None) -> int:
    """Started by `agentj secret run` (serve read the token for it); everything is checked again before node starts."""
    env = os.environ if env is None else env
    stdout, stderr, say = _streams(stdout, stderr)
    ids = {}
    while args and args[0].startswith(ID_ARG):
        k, _, v = args[0][len(ID_ARG):].partition("=")
        ids[k], args = v, args[1:]
    why = refusal(list(args))
    if why:
        say(why)
        return 2
    token = token_value(env)
    if not token:
        say(NO_TOKEN)
        return 3
    problem = ready()
    if problem:
        say(problem)
        return 3
    if os.path.lexists("/cloudflare.config.ts"):
        say("/cloudflare.config.ts 存在，cf 会执行它：拒绝运行。/ /cloudflare.config.ts exists and cf would run it: refused.")
        return 2
    from .secret_run import WITHHELD, mask
    with tempfile.TemporaryDirectory(prefix="run-", dir=_private(root())) as tmp:
        home = pathlib.Path(tmp, "home")
        home.mkdir(mode=0o700)
        try:            # cwd "/": no folder above it the Agent can write (cf looks upward for cloudflare.config.ts)
            r = subprocess.run([*node_argv(home), str(tool_dir() / "node_modules/cf/bin/cf"), *args], cwd="/",
                               env=child_env(env, token, home, api_base, ids), stdin=subprocess.DEVNULL, capture_output=True)
        except OSError as e:
            say(f"cf 启动失败 / could not start cf: {type(e).__name__}")
            return 3
    out, err = (d.decode("utf-8", "surrogateescape") for d in (r.stdout, r.stderr))
    values = {NAME: token}
    out, err = mask(out, values), mask(err, values)
    if mask(out + err, values) != out + err or mask(err + out, values) != err + out:     # split across the two streams
        out = err = WITHHELD
    for text, stream in ((out, stdout), (err, stderr)):
        stream.write(text.encode("utf-8", "surrogateescape"))
        stream.flush()
    return r.returncode


def request(args, env) -> dict:
    """The `agentj secret run` request: the launcher by path (its folder holds only it) under Agent J's own Python (serve
    refuses any other for it), ids as plain arguments."""
    from .secret_run import TIMEOUT
    ids = [f"{ID_ARG}{k}={env[k]}" for k in ("CLOUDFLARE_ACCOUNT_ID", "CLOUDFLARE_ZONE_ID") if HEX32.fullmatch(env.get(k, ""))]
    return {"t": "secret_run", "names": [NAME], "argv": [sys.executable, str(launcher_path()), *ids, *args],
            "cwd": "/", "timeout": TIMEOUT}


def cf(args, env=None, stdout=None, stderr=None) -> int:
    """`agentj cf <args>`: refusals here, then `agentj secret run` — serve reads the token, this process never does."""
    env = os.environ if env is None else env
    stdout, stderr, say = _streams(stdout, stderr)
    why = refusal(list(args))
    if why:
        say(why)
        return 2
    problem = ready()
    if problem:
        say(problem)
        return 3
    from . import names as nm, secret_run
    from .state import State
    how, res = secret_run._call(nm.elevate_sock(State()), request(args, env), secret_run._progress, secret_run.KEEPALIVE * 8)
    if how == "not_running":
        say("Agent J 没在运行，cf 要经它取 token：`agentj service status` / `agentj service start`。/ Agent J is not running; cf "
            "gets its token through it: `agentj service status` / `agentj service start`.")
        return 2
    res = res or {"status": "refused", "error": "outcome_unknown"}
    stdout.write((res.get("stdout") or "").encode("utf-8", "surrogateescape"))
    stdout.flush()
    stderr.write((res.get("stderr") or "").encode("utf-8", "surrogateescape"))
    why = res.get("error") or ""
    if why == "secret_missing":
        say(NO_TOKEN)
    elif why:
        hint = secret_run.HINT.get(why, "")
        say(f"agentj cf: {res.get('status')} — {why}" + (f" · {hint}" if hint and "{" not in hint else ""))
    if res.get("status") in ("completed", "failed") and isinstance(res.get("exit_code"), int):
        return res["exit_code"] & 255
    return {"unknown": 4, "timeout": 124, "stopped": 124}.get(res.get("status"), 2)


def status(as_json: bool = False) -> int:
    problem = ready()
    token = token_saved()
    res = {"version": VERSION, "installed": not problem, "node": None if problem else NODE_VERSION, "token": token,
           "token_file": str(token_path()), "tool_dir": str(tool_dir())}
    if as_json:
        print(json.dumps(res, ensure_ascii=False))
    else:
        print(f"cf {VERSION}: 已安装 / installed (Node {NODE_VERSION})" if not problem else problem)
        print(f"token: {token} ({token_path()})" + ("" if token == "saved" else " → agentj cloudflare setup"))
    return 0 if not problem and token == "saved" else 1


def setup(a) -> int:
    """The phone secret card stores the token as a 0600 file; the Agent sees only the receipt."""
    import argparse
    from . import elevate
    _private(root())
    print("在 Cloudflare 后台 My Profile → API Tokens → Create Token 建一个最小权限 token；只读推荐：" + "；".join(PERMS) +
          "。要改 DNS 再加 Zone · DNS · Edit。/ Create a least-privilege token; read-only set above, add DNS Edit only to change DNS.",
          file=sys.stderr)
    ns = argparse.Namespace(action="request", command=None, id=None, name=[NAME], dest=f"env:{token_path()}#{NAME}",
                            purpose="Cloudflare API token（推荐只读权限 / least privilege）", verify_url=None,
                            verify_header=None, verify_cmd=None, replace=bool(a.replace), json=bool(a.json), wait=False)
    return elevate.cmd_secret(ns)


def uninstall(forget_token: bool) -> int:
    for p in root().glob("cf-*") if root().is_dir() else ():
        shutil.rmtree(p, ignore_errors=True)
    if forget_token:
        token_path().unlink(missing_ok=True)
    print("已移除 cf" + (" 和 token" if forget_token else "（token 保留）") + " / cf removed" + (" with the token" if forget_token else ""))
    return 0


def command(a) -> int:
    if a.action == "install":
        return install()
    if a.action == "setup":
        return setup(a)
    if a.action == "uninstall":
        return uninstall(a.forget_token)
    return status(a.json)


def add_parser(sub) -> None:
    p = sub.add_parser("cloudflare", help="install：按需安装 Cloudflare 官方 CLI（cf）· setup：手机密钥卡存 token · status · uninstall "
                                          "/ install Cloudflare's official CLI on demand, save its token by phone card",
                       description="Run cf only as `agentj cf <args>`: token from the phone card, telemetry off, run from `/`.")
    p.add_argument("action", choices=["install", "setup", "status", "uninstall"])
    p.add_argument("--replace", action="store_true", help="setup：换一个新 token / ask for a new token")
    p.add_argument("--forget-token", dest="forget_token", action="store_true", help="uninstall：同时删除 token 文件")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=lambda a: sys.exit(command(a)))
    c = sub.add_parser("cf", add_help=False, help="agentj cf <cf 参数>：经 Agent J 运行 Cloudflare CLI / run Cloudflare's CLI")
    c.add_argument("args", nargs="*", help=CF_ARGS)


CF_ARGS = "cf 的参数，原样交给 cf（含 --help）/ cf's own arguments, passed through as they are"


def main_argv(argv) -> int:
    """`agentj cf …` before the root parser: every word, flags included, belongs to cf."""
    import argparse
    p = argparse.ArgumentParser(prog="agentj cf", add_help=False, description=(
        "Runs Cloudflare's official CLI with the phone-card token, telemetry off, from `/`; refuses login, saved "
        "profiles, self-update and project-folder commands (deploy with wrangler)."))
    p.add_argument("args", nargs="*", help=CF_ARGS)
    return cf(p.parse_args(["--", *argv]).args)
