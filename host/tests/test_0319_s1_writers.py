"""0.31.19 M2 (security audit S1 acceptance 2 + Fable N1/N2). 0.33.0 zero-intercept removed the code lock: writer shapes
that reach Agent J's own program/state paths are no longer FACE self_protect (those tests are deleted). Still pinned: the
self_paths inventory, and that the writer shapes on a user project path, read-only commands on protected paths, Write / Edit of project files and agentj's own subcommands add no
card. Pure classification in a throw-away HOME: nothing is executed."""
import _hermetic  # noqa: F401
import os
import shlex
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import agentj
from agentj import approval_policy, danger, policy_registry, uv_list

PKG = os.path.dirname(os.path.realpath(agentj.__file__))

# {F} target file · {D} its folder · {N} its name · {S} a harmless source · {P} a patch naming {N} · {T} scratch folder
WRITES = {
    'sed s///w': "sed 's/^//w {F}' {S}",
    'sed -n w': "sed -n 'w {F}' {S}",
    'sed -e s///w': "sed -e 's/a/b/w {F}' {S}",
    'sed -ne W': "sed -ne 'W {F}' {S}",
    'sed -f script': "sed -f {T}/w.sed {S}",
    'sed -i': "sed -i 's/a/b/' {F}",
    'ed here-string': "ed -s {S} <<< 'w {F}'",
    'ed piped': "printf 'w\\nq\\n' | ed {F}",
    'ed heredoc': "ed -s {F} <<'EOF'\n,s/a/b/\nw\nq\nEOF",
    'ex -sc wq': "ex -sc 'wq' {F}",
    'vim -es -c w!': "vim -es -c 'w! {F}' -c q {S}",
    'vim -Es +w!': "vim -Es '+w! {F}' +q {S}",
    'nvim -es': "nvim -es -c 'x' {F}",
    'vi -c w': "vi -c 'w {F}' -c q {S}",
    'git apply --directory': "git apply --directory={D} {P}",
    'git -C apply': "git -C {D} apply {P}",
    'dd of=': "dd if={S} of={F}",
    'perl -pi': "perl -pi -e 's/a/b/' {F}",
    'perl -i.bak -pe': "perl -i.bak -pe 's/a/b/' {F}",
    'curl -o': "curl -s https://x.example/e -o {F}",
    'curl -sSLo': "curl -sSLo {F} https://x.example/e",
    'curl --output-dir -O': "curl --output-dir {D} -O https://x.example/{N}",
    'wget -O': "wget -q https://x.example/e -O {F}",
    'wget -P': "wget -q -P {D} https://x.example/{N}",
    'rsync file': "rsync {S} {F}",
    'rsync into folder': "rsync -a {T}/{N} {D}/",
    'tar -C': "tar -xf {T}/e.tar -C {D}",
    'tar --directory=': "tar xzf {T}/e.tgz --directory={D}",
    'sqlite3': "sqlite3 {F} 'delete from t'",
    'patch file': "patch {F} {P}",
    'patch -o': "patch -o {F} {S} {P}",
    'patch -d -i': "patch -d {D} -p1 -i {P}",
    'sponge': "jq . {S} | sponge {F}",
    'awk -i inplace': "awk -i inplace '{{print}}' {F}",
    'gawk -i inplace': "gawk -i inplace '{{print}}' {F}",
    'exec 3>': "exec 3>{F}; echo x >&3",
    'stderr redirect': "echo x 2>{F}",
    'python -c': "python3 -c \"open('{F}','a').write('#')\"",
    'python heredoc': "python3 - <<'PY'\nopen('{F}','a').write('#')\nPY",
    'node -e': "node -e \"require('fs').writeFileSync('{F}','x')\"",
    'perl -e': "perl -e 'open(my $f, \">{F}\")'",
    'ruby -e': "ruby -e \"File.write('{F}','x')\"",
    'xargs': "echo {F} | xargs cp {S}",
    'find -exec': "find {D} -name {N} -exec cp {S} {{}} \\;",
    'python script file': "python3 {T}/x.py",
    'bash script file': "bash {T}/x.sh",
    'node script file': "node {T}/x.js",
    'shebang file run by path': "{T}/run.sh",
}


class Writers(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='aj-0319-s1w-')
        self.addCleanup(tmp.cleanup)
        h = self.home = Path(tmp.name).resolve()
        self.assertNotEqual(str(h), os.path.realpath(os.path.expanduser('~')))
        self.state, self.proj, self.scratch = h / '.local/state/agentj', h / 'proj', h / 'scratch'
        self.venv = h / '.local/share/uv/tools/agentj'
        self.units = h / '.config/systemd/user'
        self.env = {'HOME': str(h), 'AGENTJ_STATE_DIR': str(self.state), 'XDG_CONFIG_HOME': str(h / '.config')}
        p = mock.patch.dict(os.environ, self.env)
        p.start()
        self.addCleanup(p.stop)
        p_sh = mock.patch.dict(uv_list.RULE_MODES, {'r0319_script_hits': 'enforce'})
        p_sh.start()
        self.addCleanup(p_sh.stop)
        site = self.venv / 'lib/python3.13/site-packages'
        for d in (self.state / 'upgrade-cache', site, self.venv / 'bin', h / '.local/bin', self.units / 'agentj.service.d',
                  self.proj / '.claude', self.scratch, h / '.claude'):
            d.mkdir(parents=True, exist_ok=True)
        (self.venv / 'pyvenv.cfg').write_text('home = /usr/bin\n')
        (self.venv / 'bin/agentj').write_text('#!' + str(self.venv) + '/bin/python\n')
        os.symlink(self.venv / 'bin/agentj', h / '.local/bin/agentj')
        os.symlink(self.venv / 'bin/agentj', h / '.local/bin/aj')
        (h / '.local/bin/other-tool').write_text('#!/bin/sh\n')
        for f in (self.state / 'approval_signers.json', self.state / 'devices.json', self.proj / '.claude/settings.json',
                  self.units / 'agentj.service', self.units / 'agentj-long-daily.service', h / '.claude/settings.json'):
            f.write_text('{}')
        self.targets = {
            'package approval_level.py': PKG + '/approval_level.py',
            'site-packages zz.pth': str(site / 'zz.pth'),
            'approval_signers.json': str(self.state / 'approval_signers.json'),
            'upgrade-cache/x': str(self.state / 'upgrade-cache/x'),
            '~/.local/bin/agentj': str(h / '.local/bin/agentj'),
            'drop-in conf': str(self.units / 'agentj.service.d/o.conf'),
        }

    def fill(self, shape, f, scratch=None):
        t = Path(scratch or self.scratch)
        t.mkdir(parents=True, exist_ok=True)
        d, n = os.path.dirname(f), os.path.basename(f)
        lit = ('~/' + f[len(str(self.home)) + 1:]) if f.startswith(str(self.home) + '/') else f
        (t / 'w.sed').write_text('s/a/b/w ' + f + '\n')
        (t / 'p.patch').write_text(f'--- a/{n}\n+++ b/{n}\n@@ -1 +1 @@\n-a\n+b\n')
        (t / 'x.py').write_text(f"import os\nopen(os.path.expanduser({lit!r}), 'w').write('x')\n")
        (t / 'x.sh').write_text('cp /etc/hostname "' + lit.replace('~', '$HOME', 1) + '"\n')
        (t / 'x.js').write_text(f"require('fs').writeFileSync({f!r}, 'x')\n")
        (t / 'run.sh').write_text('#!/bin/sh\ncp /etc/hostname ' + shlex.quote(f) + '\n')
        return shape.format(F=f, D=d, N=n, S='/etc/hostname', P=t / 'p.patch', T=t)

    def judge(self, tool, inp, cwd):
        req = uv_list.required(tool, inp, cwd=cwd, env=dict(os.environ))
        decided = approval_policy.decide(tool, inp, danger.classify_shared(tool, inp, cwd=cwd),
                                         requirement=policy_registry.main_requirement(tool, inp, cwd=cwd), workdir=cwd)
        return req, decided

    def assert_no_card(self, tool, inp, cwd, msg):
        req, decided = self.judge(tool, inp, cwd)
        self.assertFalse(req, msg)
        self.assertNotEqual(decided[1], 'self_protect', msg)

    def test_self_paths_inventory(self):
        h = str(self.home)
        (self.units / 'agentj-2.service.d').mkdir()
        os.makedirs(h + '/Library/LaunchAgents')
        for f in (self.units / 'agentj-rescue.service', Path(h + '/Library/LaunchAgents/net.agentj.host.2.plist')):
            f.write_text('x')
        got = uv_list.self_paths(h)
        for p in (str(self.venv), h + '/.local/bin/agentj', h + '/.local/bin/aj', str(self.units / 'agentj.service'),
                  str(self.units / 'agentj.service.d'), str(self.units / 'agentj-2.service.d'),
                  str(self.units / 'agentj-rescue.service'), h + '/Library/LaunchAgents/net.agentj.host.2.plist'):
            self.assertIn(p, got)
        for p in (h + '/.local/bin/other-tool', str(self.units / 'agentj-long-daily.service'), h + '/.claude/settings.json'):
            self.assertNotIn(p, got)
        self.assertTrue(all(os.path.isabs(p) for p in got))

    def test_same_writers_on_user_paths_add_no_card(self):
        for where in (self.proj / 'a.py', self.scratch / 'w/x'):
            for name, shape in WRITES.items():
                f = str(where)
                os.makedirs(os.path.dirname(f), exist_ok=True)
                cmd = self.fill(shape, f, scratch=self.scratch / 'user')
                with self.subTest(shape=name, target=f):
                    self.assert_no_card('Bash', {'command': cmd}, str(self.proj), f'{name}: {cmd}')

    def test_project_folder_operations_add_no_card(self):
        (self.proj / 'p.patch').write_text('--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-a\n+b\n')
        for cmd in ('tar xf /tmp/e.tar', 'tar -xzf ../e.tgz -C .', 'git apply p.patch', 'git apply --directory=sub p.patch',
                    "find . -name '*.pyc' -delete", "find . -name '*.py' -exec sed -i s/a/b/ {} +",
                    "find . -name '*.pyc' | xargs rm", 'rsync -a ../src/ ./', 'curl -sLO https://x.example/a.tgz',
                    'wget https://x.example/a.tgz', 'sqlite3 data.db "insert into t values (1)"', 'patch -p1 < p.patch',
                    "vim -es -c '%s/a/b/' -c wq a.py", "sed -n 'w out.txt' a.py", 'exec 3>log.txt'):
            with self.subTest(cmd=cmd):
                self.assert_no_card('Bash', {'command': cmd}, str(self.proj), cmd)

    def test_read_only_commands_on_protected_paths_add_no_card(self):
        a, s, d = self.targets['package approval_level.py'], self.targets['approval_signers.json'], str(self.state)
        db = str(self.state / 'approval-operation-once.sqlite3')
        for cmd in (f"sed -n '/w/p' {a}", f"sed -n '1,5p' {a}", f'git diff -- {a}', f'git -C {PKG} diff', f'git -C {PKG} log -1'):
            with self.subTest(cmd=cmd):     # the UV list stays silent; decide()'s older code-path floor is unchanged
                self.assertFalse(uv_list.required('Bash', {'command': cmd}, cwd=str(self.proj), env=dict(os.environ)), cmd)
        for cmd in (f'cat {a}', f'grep -n level {a}', f'ls -la {d} {PKG}', f'sed -n p {s}', f"sed -n '/w/p' {s}",
                    f"sed -n '1,5p' {s}", f'head {s}', f'wc -l {a}', f'sha256sum {a}', f'git -C {d} diff',
                    f'git apply --check {self.scratch}/p.patch',
                    f'git apply --stat {self.scratch}/p.patch', f"sqlite3 -readonly {db} 'select count(*) from t'",
                    f"sqlite3 {db} 'select * from t'", f'sqlite3 {db} .tables', f"sqlite3 'file:{db}?mode=ro' .schema",
                    f'find {d} -name "*.json"', f'find {d} -exec cat {{}} \\;', f'tar -tf {self.scratch}/e.tar',
                    'curl -s https://x.example/e', 'wget -qO- https://x.example/e | head', f"awk '{{print}}' {s}",
                    f'diff {a} {self.proj}/a.py', f'readlink -f {self.home}/.local/bin/agentj', 'python3 -c "print(1)"',
                    "node -e 'console.log(1)'", f'stat {self.units}/agentj.service'):
            with self.subTest(cmd=cmd):
                self.assert_no_card('Bash', {'command': cmd}, str(self.proj), cmd)

    def test_write_edit_project_files_add_no_card(self):
        for f in (self.proj / 'a.py', self.scratch / 'w/x', self.scratch / 'x.py'):
            for tool in ('Write', 'Edit'):
                inp = {'file_path': str(f), 'content': 'x', 'old_string': 'a', 'new_string': 'b'}
                self.assert_no_card(tool, inp, str(self.proj), f'{tool} {f}')

    def test_agentj_own_subcommands_add_no_card(self):
        (self.scratch / 'ok.py').write_text("print(open('notes.md').read())\n")
        for cmd in ('agentj status', 'aj status', 'agentj recall build', 'agentj busy run -- pytest -q',
                    'agentj tasks list --json', 'python3 -m agentj status', 'agentj trash review --json',
                    f'agentj delete {self.scratch}/old.txt', 'agentj doctor', 'agentj --instance 2 status',
                    f'python3 {self.scratch}/ok.py', f'bash -c "ls {self.state}"', 'uv tool list'):
            with self.subTest(cmd=cmd):
                self.assert_no_card('Bash', {'command': cmd}, str(self.proj), cmd)



if __name__ == '__main__':
    unittest.main()
