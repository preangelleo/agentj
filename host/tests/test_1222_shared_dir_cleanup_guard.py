"""vr-cloud-test-tmp-hygiene-1222: a test removes only the folders it created itself.

test_0315b_r0084_refusal_notice used to `rmtree` the whole /tmp/claude-<uid> on clean-up: every Claude session running on the
developer's machine lost its temporary files. This guard reads the test sources (Python, JS / TS, shell) and goes red when a
whole-folder removal (or a move / copy over a whole folder) aims at a shared place — the system temp folder, the real HOME, a
state / config folder named by the environment — or at a fixed name under one.

It is a source check, not a sandbox: a target it cannot trace to a shared place (a function argument from another module, a
value read from a file) is not reported.
"""
import ast
import re
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
HOW_TO_FIX = """
A test may remove only what it created. Do this instead:
  Python   tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)     # or mkdtemp() + rmtree of that very path
  JS / TS  const dir = mkdtempSync(join(tmpdir(), 'aj-x-')); … rmSync(dir, { recursive: true, force: true })
  shell    d=$(mktemp -d); trap 'rm -rf "$d"' EXIT
Code under test that insists on a fixed place (<TMPDIR>/claude-<uid>, ~/.config/…): give it a TMPDIR / HOME of this test alone
(for a child process: env={**os.environ, "TMPDIR": own}) and remove that — see test_0315b_r0084_refusal_notice.setUp and
temp_home() in test_0315b_r0081_owner_channel. Never add an exception here for a shared folder."""

ENV_SHARED = re.compile(r"^(TMPDIR|TMP|TEMP|HOME|USERPROFILE|XDG_\w+|AGENTJ_(STATE_DIR|TEST_TMP|SCRATCH_DIR)|TEST_TMP|"
                        r"CODEX_HOME|CLAUDE_CONFIG_DIR|CLAUDE_CODE_TMPDIR)$")
ABS_SHARED = re.compile(r"^(/$|~|/(tmp|var/tmp|dev/shm|run|home|root|Users|private/tmp)(/|$))")

# ---------------------------------------------------------------- Python
OWN_CALLS = {"mkdtemp", "TemporaryDirectory", "mkstemp", "NamedTemporaryFile", "getpid", "uuid4", "uuid1", "token_hex",
             "token_urlsafe"}
SHARED_CALLS = {"gettempdir", "expanduser"}
SWEEPS = {"iterdir", "glob", "rglob", "listdir", "scandir"}
# name → index of the argument that is removed / replaced as a whole
REMOVERS = {"rmtree": 0, "removedirs": 0}
MOVERS = {"move": (0, 1), "copytree": (1,), "rename": (0, 1), "replace": (0, 1)}
OWN, SHARED = "own", "shared"


def _tail(node):
    return node.attr if isinstance(node, ast.Attribute) else node.id if isinstance(node, ast.Name) else ""


def sweeps(node):
    return any(isinstance(n, ast.Call) and _tail(n.func) in SWEEPS for n in ast.walk(node))


class PyScan:
    """Where does a path come from? OWN = a fresh folder of this test (or a name unique to it), SHARED, or None (unknown)."""

    def __init__(self, text):
        self.tree = ast.parse(text)
        self.scope, self.values, self.params, self.deleters, self.up_node = {}, {}, {}, {}, {}
        self._index(self.tree, None)

    def _index(self, node, fn):
        for child in ast.iter_child_nodes(node):
            self.scope[child] = fn
            self.up_node[child] = node
            inner = fn
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                inner = child
                self.params[child] = [a.arg for a in child.args.posonlyargs + child.args.args]
            pairs = []
            if isinstance(child, ast.Assign):
                for target in child.targets:
                    if isinstance(target, ast.Tuple) and isinstance(child.value, ast.Tuple) and len(target.elts) == len(child.value.elts):
                        pairs += zip(target.elts, child.value.elts)
                    else:
                        pairs.append((target, child.value))
            elif isinstance(child, (ast.AnnAssign, ast.NamedExpr)) and child.value is not None:
                pairs.append((child.target, child.value))
            elif isinstance(child, (ast.With, ast.AsyncWith)):
                pairs += [(i.optional_vars, i.context_expr) for i in child.items if i.optional_vars is not None]
            elif isinstance(child, (ast.For, ast.AsyncFor)):
                pairs.append((child.target, child.iter))
            for target, value in pairs:
                if isinstance(target, ast.Name):
                    self.values.setdefault((inner, target.id), []).append(value)
                elif isinstance(target, ast.Attribute):
                    self.values.setdefault("." + target.attr, []).append(value)
            self._index(child, inner)

    def lookup(self, node, fn):
        if isinstance(node, ast.Attribute):
            return self.values.get("." + node.attr, [])
        while True:
            if (fn, node.id) in self.values:
                return self.values[(fn, node.id)]
            if fn is None or node.id in self.params.get(fn, ()):
                return []
            fn = self.scope.get(fn)

    def origin(self, node, seen=()):
        """(OWN | SHARED | None, depth below that place)."""
        if node in seen or len(seen) > 40:
            return None, 0
        seen = (*seen, node)
        go = lambda n: self.origin(n, seen)      # noqa: E731
        if isinstance(node, ast.Constant):
            v = node.value.decode("utf-8", "replace") if isinstance(node.value, bytes) else node.value
            return (SHARED, v.count("/")) if isinstance(v, str) and ABS_SHARED.match(v) else (None, 0)
        if isinstance(node, ast.JoinedStr):
            return self.join([p.value if isinstance(p, ast.FormattedValue) else p for p in node.values], go, text=True)
        if isinstance(node, ast.BinOp):
            return self.join([node.left, node.right], go)
        if isinstance(node, (ast.BoolOp, ast.IfExp)):
            return self.either([go(v) for v in (node.values if isinstance(node, ast.BoolOp) else (node.body, node.orelse))])
        if isinstance(node, (ast.Tuple, ast.List)):
            return self.either([go(e) for e in node.elts])
        if isinstance(node, ast.Subscript):
            if _tail(node.value) == "environ" and isinstance(node.slice, ast.Constant) and ENV_SHARED.match(str(node.slice.value)):
                return SHARED, 0
            return self.up(go(node.value)) if _tail(node.value) == "parents" else (None, 0)
        if isinstance(node, ast.Call):
            return self.call(node, go)
        if isinstance(node, (ast.Name, ast.Attribute)):
            if _tail(node) == "TEST_TMP":
                return SHARED, 0
            if isinstance(node, ast.Attribute):
                if node.attr == "parent":
                    return self.up(go(node.value))
                if node.attr in ("name", "parents"):         # TemporaryDirectory().name
                    got = go(node.value)
                    if got[0]:
                        return got
            return self.either([go(v) for v in self.lookup(node, self.scope.get(node))])
        return None, 0

    def call(self, node, go):
        name = _tail(node.func)
        base = node.func.value if isinstance(node.func, ast.Attribute) else None
        if name in OWN_CALLS:
            return OWN, 0
        if name in ("get", "getenv"):
            first = node.args[0] if node.args else None
            if isinstance(first, ast.Constant) and ENV_SHARED.match(str(first.value)) and (name == "getenv" or _tail(base) == "environ"):
                return SHARED, 0
            return None, 0
        if name == "expanduser" and (node.args or base is not None):
            got = go(node.args[0] if node.args else base)
            return got if got[0] else (None, 0)
        if name in SHARED_CALLS or (name == "home" and _tail(base) in ("Path", "PosixPath")):
            return SHARED, 0
        if name in SWEEPS:
            got = go(base if base is not None and _tail(base) not in ("os", "glob") else node.args[0] if node.args else base)
            return (got[0], got[1] + 1)
        if name == "dirname" and node.args:
            return self.up(go(node.args[0]))
        if name in ("join", "joinpath"):
            parts = list(node.args) if name == "join" else [base, *node.args]
            return self.join(parts, go)
        if name in ("Path", "PurePath", "str", "fspath", "realpath", "abspath", "enterContext", "enterClassContext", "sorted",
                    "list"):
            return self.join(node.args, go)
        if name in ("resolve", "absolute", "as_posix", "with_name", "with_suffix", "__enter__") and base is not None:
            return go(base)
        return None, 0

    @staticmethod
    def up(got):
        if got[0] is None:
            return got
        return (got[0], got[1] - 1) if got[1] > 0 else (SHARED, 0)      # the parent of a fresh folder is the shared root

    @staticmethod
    def either(found):
        for want in (SHARED, OWN):
            hit = [f for f in found if f[0] == want]
            if hit:
                return min(hit, key=lambda f: f[1])
        return None, 0

    @staticmethod
    def join(parts, go, text=False):
        found = [go(p) for p in parts if p is not None and not isinstance(p, ast.Starred)]
        extra = sum(p.value.count("/") if text else 1 for p in parts[1:] if isinstance(p, ast.Constant) and isinstance(p.value, str))
        for want in (OWN, SHARED):                   # one unique part makes the whole path this test's own
            hit = next((f for f in found if f[0] == want), None)
            if hit:
                return want, hit[1] + (extra or (len(parts) > 1))
        return None, 0

    # ---- which expressions are removed
    def targets(self):
        for node in ast.walk(self.tree):
            if not isinstance(node, ast.Call):
                continue
            name = _tail(node.func)
            if name in REMOVERS and node.args:
                yield node, node.args[0]
            for i, arg in enumerate(node.args[:-1]):                      # addCleanup / atexit.register / partial(shutil.rmtree, x)
                if _tail(arg) in REMOVERS:
                    yield node, node.args[i + 1]
            if name in MOVERS and isinstance(node.func, ast.Attribute):
                owner = _tail(node.func.value)
                if owner in ("shutil", "os"):
                    for i in MOVERS[name]:
                        if len(node.args) > i:
                            yield node, node.args[i]
            if name in ("unlink", "remove"):                              # for p in Path("/tmp").glob("*"): p.unlink()
                victim = node.args[0] if name == "remove" and node.args else getattr(node.func, "value", None)
                if isinstance(victim, ast.Name) and any(
                        sweeps(v) for v in self.lookup(victim, self.scope.get(victim))):
                    yield node, victim
            if name in ("system", "run", "call", "check_call", "check_output", "Popen") and node.args:
                yield from ((node, t) for t in self.shell(node.args[0]))
            for i in self.deleters.get(name, ()):
                if len(node.args) > i:
                    yield node, node.args[i]

    @staticmethod
    def shell(arg):
        if isinstance(arg, (ast.List, ast.Tuple)) and arg.elts:
            words = [e.value if isinstance(e, ast.Constant) else None for e in arg.elts]
            if words[0] in ("rm", "/bin/rm") and any(isinstance(w, str) and re.match(r"-\w*[rR]", w) for w in words):
                yield from (e for e, w in zip(arg.elts[1:], words[1:]) if not (isinstance(w, str) and w.startswith("-")))
        elif isinstance(arg, ast.JoinedStr):
            for before, value in zip(arg.values, arg.values[1:]):
                if isinstance(before, ast.Constant) and re.search(r"(^|[;&\s])rm\s+-\w*[rR]\w*\s+(--\s+)?['\"]?$", str(before.value)):
                    after = arg.values[arg.values.index(value) + 1:]
                    yield ast.copy_location(ast.JoinedStr(values=[value, *after]), arg)
        elif isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            for m in RM_SHELL.finditer(arg.value):
                yield ast.copy_location(ast.Constant(value=m.group("what").strip("'\"").replace("$HOME", "~")), arg)

    def hits(self):
        # a helper of this file that removes its own parameter removes what the caller passes
        for node, target in list(self.targets()):
            fn = self.scope.get(node)
            while isinstance(target, ast.Call) and _tail(target.func) in ("Path", "str") and target.args:
                target = target.args[0]
            if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) and isinstance(target, ast.Name) and target.id in self.params[fn]:
                names = [n for n in self.params[fn] if n not in ("self", "cls")]
                self.deleters.setdefault(fn.name, set()).add(names.index(target.id))
        return sorted({node.lineno for node, target in self.targets()
                       if self.origin(target)[0] == SHARED and not self.picked(node, target)})

    def picked(self, node, target):
        """`for p in shared.iterdir(): if p.name not in before: rmtree(p)` removes chosen entries, not the folder. The `if` must
        compare something: `if p.is_dir()` chooses nothing."""
        if not (isinstance(target, ast.Name) and any(
                sweeps(v) for v in self.lookup(target, self.scope.get(target)))):
            return False
        while (node := self.up_node.get(node)) is not None and not isinstance(node, (ast.For, ast.AsyncFor)):
            if isinstance(node, ast.If) and any(isinstance(n, ast.Compare) for n in ast.walk(node.test)):
                return True
        return False


# ---------------------------------------------------------------- JS / TS / shell (text; the nearest earlier definition of a name)
RM_SHELL = re.compile(r"(?:^|[;&|{(\s'\"`])rm\s+-\w*[rR]\w*\s+(?:-\S+\s+)*(?P<what>\"[^\"]+\"|'[^']+'|[^\s;&|)]+)", re.M)
JS_RM = re.compile(r"\b(?:rmSync|rmdirSync|rm|rmdir|rimraf|cpSync|renameSync)\s*\(")
JS_OWN = re.compile(r"\b(mkdtemp(Sync)?|createScratch|randomUUID|randomBytes)\b|process\.pid|Date\.now\(\)")
JS_SHARED = re.compile(r"\b(tmpdir|homedir)\(\)|process\.env(\.|\[['\"])(TMPDIR|TMP|TEMP|HOME|XDG_\w+|AGENTJ_STATE_DIR|CODEX_HOME)\b|"
                       r"['\"`](/tmp|/var/tmp|/dev/shm|/run|/home|/root|~)(/|['\"`])")


def js_args(text, start):
    """The top-level arguments of the call whose '(' is just before `start`."""
    depth, quote, out, last, i = 0, "", [], start, start
    while i < len(text):
        c = text[i]
        if quote:
            if c == "\\":
                i += 1
            elif c == quote:
                quote = ""
        elif c in "'\"`":
            quote = c
        elif c in "([{":
            depth += 1
        elif c in ")]}":
            if depth == 0:
                return [*out, text[last:i]]
            depth -= 1
        elif c == "," and depth == 0:
            out.append(text[last:i])
            last = i + 1
        i += 1
    return []


def js_shared(text, expr, at, seen=()):
    if JS_OWN.search(expr):
        return False
    if JS_SHARED.search(expr):
        # the shared root may still sit beside a name that is this test's own: join(tmpdir(), RUN)
        return not any(js_own(text, n, at, seen) for n in names_of(expr))
    return any(js_shared(text, value, where, (*seen, n)) for n in names_of(expr) if n not in seen and len(seen) < 8
               for value, where in definition(text, n, at))


def js_own(text, name, at, seen):
    return name not in seen and len(seen) < 8 and any(
        JS_OWN.search(v) or any(js_own(text, n, w, (*seen, name)) for n in names_of(v)) for v, w in definition(text, name, at))


def names_of(expr):
    bare = re.sub(r"'[^']*'|\"[^\"]*\"|`[^`$]*`", "''", expr)
    return {n for n in re.findall(r"(?<![\w$.])([A-Za-z_$][\w$]*)(?!\s*[\w$]*\()", bare)}


def definition(text, name, at):
    found = [m for m in re.finditer(r"(?<![\w$.])" + re.escape(name) + r"\s*=(?![=>])\s*", text) if m.end() < at]
    if not found:
        return []
    end = found[-1].end()
    args = js_args(text, end)                       # up to the next top-level comma …
    value = args[0] if args else text[end:end + 300]
    return [(re.split(r";|\n(?=\s*(?:const|let|var|if|for|try|await)\b)", value, maxsplit=1)[0], found[-1].start())]


def js_hits(text):
    out = set()
    for m in JS_RM.finditer(text):
        args = js_args(text, m.end())
        kind = m.group(0).rstrip("( \t")
        if kind in ("cpSync", "renameSync"):
            what = args[1:2] if kind == "cpSync" else args[:2]
            if kind == "cpSync" and "recursive" not in "".join(args[2:]):
                continue
        else:
            if not args or (kind != "rimraf" and "recursive" not in "".join(args[1:])):
                continue
            what = args[:1]
        if any(js_shared(text, a, m.start()) for a in what):
            out.add(text.count("\n", 0, m.start()) + 1)
    for m in re.finditer(r"\bexec(?:File)?(?:Sync)?\(\s*(['\"`])(.*?)\1", text, re.S):
        if any(sh_shared("", r.group("what")) for r in RM_SHELL.finditer(m.group(2))):
            out.add(text.count("\n", 0, m.start()) + 1)
    return sorted(out)


def sh_shared(text, what, seen=()):
    what = what.strip("'\"")
    if re.search(r"\$\(mktemp|\$\$", what):
        return False
    if ABS_SHARED.match(what) or re.match(r"\$\{?(HOME|TMPDIR|XDG_\w+)\b", what):
        return True
    m = re.match(r"\$\{?(\w+)", what)
    if not m or m.group(1) in seen:
        return False
    values = re.findall(r"(?:^|[;\s])" + m.group(1) + r"=(\"[^\"]*\"|'[^']*'|\S+)", text)
    values = [re.sub(r"^\$\{\w+:-(.*)\}$", r"\1", v.strip("'\"")) for v in values]
    return bool(values) and any(sh_shared(text, v, (*seen, m.group(1))) for v in values)


def sh_hits(text):
    return sorted({text.count("\n", 0, m.start("what")) + 1 for m in RM_SHELL.finditer(text) if sh_shared(text, m.group("what"))})


# without one of these words a file removes nothing: not worth parsing
PY_WORTH = re.compile(r"rmtree|removedirs|\brm\b|shutil\s*\.\s*(move|copytree)|\bos\s*\.\s*(rename|replace)\b|"
                      r"(?s:\b(iterdir|r?glob|listdir|scandir)\b.*\b(unlink|remove)\b)")


def hits(name, text):
    if name.endswith(".py"):
        return PyScan(text).hits() if PY_WORTH.search(text) else []
    return sh_hits(text) if name.endswith((".sh", ".bash")) else js_hits(text)


# ---------------------------------------------------------------- which files are tests
TESTISH = re.compile(r"(^|/)(tests?|qa|qa-source|parity)/|(^|/)(test_|e2e_)[^/]*$|\.test\.[a-z]+$")
SKIP = {"node_modules", ".venv", ".git", ".worktrees", "__pycache__", "dist", "build", "reports", ".wrangler"}
# Artifacts kept from finished tasks: not test sources and never run again. Only this folder, not the rest of .jarvis/.
SKIP_PATHS = {".jarvis/out"}


def repo_top():
    top = HERE.parents[1]                                  # agentjarvis/, or the root of the public export
    return top.parent if (top.parent / "bridge").is_dir() else top


def test_files(top):
    stack = [top]
    while stack:
        for p in stack.pop().iterdir():
            if p.is_symlink():
                continue
            if p.is_dir():
                if p.name not in SKIP and p.relative_to(top).as_posix() not in SKIP_PATHS:
                    stack.append(p)
            elif p.suffix in (".py", ".mjs", ".js", ".cjs", ".ts", ".tsx", ".sh", ".bash") and TESTISH.search(
                    p.relative_to(top).as_posix()) and p != Path(__file__).resolve():
                yield p.relative_to(top).as_posix(), p.read_text(encoding="utf-8", errors="replace")


BAD_PY = {
    "the original defect": '''
def task_dir(self):
    base = os.environ.get("TMPDIR") or "/tmp"
    d = Path(base) / f"claude-{os.getuid()}" / "tasks"
    self.addCleanup(lambda: __import__("shutil").rmtree(Path(base) / f"claude-{os.getuid()}", ignore_errors=True))
''',
    "cleanup by reference": "self.addCleanup(shutil.rmtree, Path.home() / '.claude', True)",
    "attribute": "class T:\n def setUp(self):\n  self.d = Path(tempfile.gettempdir()) / 'fixed'\n def tearDown(self):\n  shutil.rmtree(self.d)",
    "helper": "def wipe(p):\n    shutil.rmtree(p, True)\nwipe(os.path.expanduser('~/.codex'))",
    "parent of a fresh folder": "d = tempfile.mkdtemp()\nshutil.rmtree(Path(d).parent)",
    "state folder": "shutil.rmtree(os.environ['AGENTJ_STATE_DIR'])",
    "fixture root": "from _testtmp import TEST_TMP\nshutil.rmtree(os.path.join(TEST_TMP, 'shared'))",
    "sweep": "for p in Path('/tmp').glob('claude-*'):\n    shutil.rmtree(p)",
    "sweep of files": "for p in (Path.home() / '.claude').iterdir():\n    p.unlink()",
    "sweep with an empty filter": "for p in Path('/tmp').iterdir():\n    if p.is_dir():\n        shutil.rmtree(p)",
    "shell": "os.system(f'rm -rf {Path.home()}/.cache/x')",
    "argv": "subprocess.run(['rm', '-rf', '/tmp/claude-0'])",
    "overwrite": "shutil.copytree(src, Path.home() / '.claude/skills', dirs_exist_ok=True)",
    "move away": "os.rename(os.path.expanduser('~/.codex'), saved)",
}
GOOD_PY = {
    "own TMPDIR for the child": '''
def setUp(self):
    own = tempfile.TemporaryDirectory(prefix="aj-")
    self.addCleanup(own.cleanup)
    self.claude_tmp = Path(own.name)
def task_dir(self):
    self.addCleanup(shutil.rmtree, self.claude_tmp / f"claude-{os.getuid()}", True)
''',
    "mkdtemp under a shared root": "d = tempfile.mkdtemp(prefix='x-', dir=os.path.expanduser('~/.cache'))\nshutil.rmtree(d, True)",
    "with": "with tempfile.TemporaryDirectory(dir=TEST_TMP) as d:\n    shutil.rmtree(Path(d) / 'state')",
    "part of a fresh folder": "s = Path(tempfile.mkdtemp()) / 'a' / 'b'\nshutil.rmtree(s.parent)",
    "name of this process": "d = f'/tmp/aj-{os.getpid()}'\nshutil.rmtree(d)",
    "helper": "def wipe(p):\n    shutil.rmtree(p, True)\nwipe(tempfile.mkdtemp())",
    "entries this test added": "for p in d.iterdir():\n    if p.name not in before:\n        shutil.rmtree(p)\nd = Path.home() / '.x'",
    "another module's home()": "shutil.rmtree(jcards.home(root))",
    "a command that is only text": "CASES = [('Bash', 'rm -rf ~/Documents')]",
    "one own file": "f = Path('/tmp/aj-x.json')\nf.unlink()",
}
BAD_JS = {
    "fixed folder in HOME": "const OLD = join(homedir(), '.cache/ui/old-page');\nif (existsSync(OLD)) rmSync(OLD, { recursive: true });",
    "temp root": "rmSync(tmpdir(), { recursive: true, force: true });",
    "literal": "await rm('/tmp/claude-0', { recursive: true });",
    "environment": "const s = process.env.HOME, d = join(s, '.codex');\nrmSync(d, {recursive:true});",
    "shell": "execSync('rm -rf ~/.claude/projects');",
    "overwrite": "cpSync(from, join(homedir(), '.claude/skills'), { recursive: true });",
}
GOOD_JS = {
    "mkdtemp": "const d = mkdtempSync(join(homedir(), '.cache', 'aj-'));\nrmSync(d, { recursive: true });",
    "below it": "const d = mkdtempSync(join(tmpdir(), 'aj-')), s = join(d, 'state');\nrmSync(s, { recursive: true });",
    "pid": "const T = join(process.env.TMPDIR || homedir(), `trees-${process.pid}`);\nrmSync(T, { recursive: true });",
    "one file": "rmSync(join(tmpdir(), 'aj-x.json'), { force: true });",
    "only text": "assert.deepEqual(problems('rm -rf ~'), ['destructive_command']);",
}
BAD_SH = {"home": "rm -rf \"$HOME/.codex\"", "variable": "OUT=${OUT:-/tmp/p220}\nrm -rf \"$OUT\"", "literal": "true; rm -rf /tmp/claude-0"}
GOOD_SH = {"mktemp": "ctx=$(mktemp -d)\ntrap 'rm -rf \"$ctx\"' EXIT", "one file": "rm -f /tmp/x.log"}


class SharedDirCleanupGuard(unittest.TestCase):
    def test_removing_a_shared_folder_is_red(self):
        for name, cases in (("x.py", BAD_PY), ("x.mjs", BAD_JS), ("x.sh", BAD_SH)):
            for label, text in cases.items():
                with self.subTest(file=name, case=label):
                    self.assertTrue(hits(name, text))

    def test_removing_the_tests_own_folder_is_green(self):
        for name, cases in (("x.py", GOOD_PY), ("x.mjs", GOOD_JS), ("x.sh", GOOD_SH)):
            for label, text in cases.items():
                with self.subTest(file=name, case=label):
                    self.assertEqual(hits(name, text), [])

    def test_only_the_task_artifact_folder_is_outside_the_scan(self):
        bad = BAD_PY["the original defect"]
        archived = [".jarvis/out/0305-task/qa/drive.py", ".jarvis/out/test_x.py"]
        tests = "/".join(("agentjarvis", "host", "tests"))      # in parts: the public export rewrites the joined spelling
        read = [".jarvis/0305-task/qa/drive.py", ".jarvis/outbox/qa/drive.py", ".jarvis/tests/out/drive.py",
                tests + "/test_x.py", tests + "/.jarvis/out/drive.py", "qa-source/qa/out/drive.py"]
        with tempfile.TemporaryDirectory() as own:
            for rel in archived + read:
                p = Path(own, rel)
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(bad, encoding="utf-8")
            red = [name for name, text in test_files(Path(own)) if hits(name, text)]
        self.assertEqual(sorted(red), sorted(read))

    def test_no_test_removes_a_shared_folder(self):
        seen, bad = 0, []
        for name, text in test_files(repo_top()):
            seen += 1
            bad += [f"{name}:{line}" for line in hits(name, text)]
        self.assertGreater(seen, 100, "the guard found no test sources to read")
        if bad:
            self.fail("whole-folder removal / overwrite of a shared folder:\n  " + "\n  ".join(sorted(bad)) + "\n" + HOW_TO_FIX)


if __name__ == "__main__":
    unittest.main()
