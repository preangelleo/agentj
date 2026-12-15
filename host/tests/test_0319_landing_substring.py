"""0.31.19 hotfix: landing file matching in _landing_read() must not match generic basenames as substrings."""
import secrets
import shutil
import tempfile
import unittest
from pathlib import Path

from unittest import mock

from agentj import approval_offlist, elevate, uv_list
from test_0319_secrets import OWNER, _Plain


class LandingSubstringHotfix(_Plain):
    """Generic landing basenames (code, password, .env, gpw, bwm) must not block unrelated scripts."""

    def setUp(self):
        super().setUp()
        p_mode = mock.patch.dict(uv_list.RULE_MODES, {"r0319_landing_read": "enforce"})
        p_mode.start()
        self.addCleanup(p_mode.stop)
        self.secrets_dir = self.tmp / "secrets"
        self.secrets_dir.mkdir()
        self.landings = {}
        for name in ("code", "password", ".env", "gpw", "bwm"):
            p = self.secrets_dir / name
            p.write_text(f"synthetic-{name}-value\n")
            self.landings[name] = p
            elevate.remember(
                self.st,
                secrets.token_hex(16),
                {"name": name.upper(), "result": "saved", "kind": "secret",
                 "where": {"mode": "file", "path": str(p)}},
            )
        # Also place a .env landing in self.proj to mirror ~/coding/.env in the working dir
        self.proj_env = self.proj / ".env"
        self.proj_env.write_text("SYNTHETIC_KEY=0\n")
        elevate.remember(
            self.st,
            secrets.token_hex(16),
            {"name": "PROJ_ENV", "result": "saved", "kind": "secret",
             "where": {"mode": "file", "path": str(self.proj_env)}},
        )

    def test_generic_words_in_scripts_and_args_are_allowed(self):
        py_script = self.proj / "tool.py"
        py_script.write_text(
            "import os\n"
            "MODEL = 'codex'\n"
            "BRAND = 'Claude Code'\n"
            "KIND = '--kind code'\n"
            "SAMPLE = '.env.example'\n"
            "RESET = 'password-reset'\n"
            "FLAG = '--password-store=basic'\n"
            "PAT = r'(?:^|/)\\.env(?:$|\\.)'\n"
            "ENV = dict(os.environ)\n"
            "OTHER = ('gpw_helper', 'bwm_metric')\n"
            f"PREFIX_ONLY = '{self.proj_env}.example'\n"
            f"CODE_PREFIX = '{self.landings['code']}x'\n"
            "print(MODEL, BRAND, KIND, SAMPLE, RESET, FLAG, PAT, len(ENV), OTHER, PREFIX_ONLY, CODE_PREFIX)\n"
        )
        sh_script = self.proj / "dispatch.sh"
        sh_script.write_text(
            "#!/usr/bin/env bash\n"
            "case \"$1\" in code|release|ops) echo codex ;; esac\n"
            "echo '--kind code .env.example password-reset'\n"
        )
        sh_script.chmod(0o755)
        for cmd in (
            f"python3 {py_script}",
            f"python3 {py_script} --kind code --model codex --file .env.example --mode password-reset",
            f"python3 -m py_compile {py_script}",
            f"bash {sh_script} --kind code",
            f"{sh_script} --kind code",
            "python3 -c \"print('codex', '--kind code', '.env.example', 'password-reset')\"",
        ):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.decide("Bash", {"command": cmd}), ("allow", "off_list"))

    def test_real_landing_reads_remain_refused(self):
        refused = ("deny", "off_list_credential")
        # 1. cat <landing abs path>
        for name, p in self.landings.items():
            with self.subTest(cat=name):
                self.assertEqual(self.decide("Bash", {"command": f"cat {p}"}), refused)
        # 2. python3 x.py where x.py embeds landing absolute path
        abs_reader = self.proj / "read_abs.py"
        abs_reader.write_text(f"print(open('{self.landings['code']}').read())\n")
        self.assertEqual(self.decide("Bash", {"command": f"python3 {abs_reader}"}), refused)
        # 3. python3 x.py with relative path resolving to landing (self.proj is self.tmp/home/proj)
        rel_reader = self.proj / "read_rel.py"
        rel_reader.write_text("print(open('../../secrets/password').read())\n")
        self.assertEqual(self.decide("Bash", {"command": f"python3 {rel_reader}"}), refused)
        # Non-matching relative path with same basename is allowed
        non_match_rel = self.proj / "read_other_rel.py"
        non_match_rel.write_text("print(open('../secrets/password').read())\n")
        self.assertEqual(self.decide("Bash", {"command": f"python3 {non_match_rel}"}), ("allow", "off_list"))
        # 4. python3 x.py with standalone basename resolving to landing in cwd (proj/.env)
        cwd_reader = self.proj / "read_cwd_env.py"
        cwd_reader.write_text("print(open('.env').read())\n")
        self.assertEqual(self.decide("Bash", {"command": f"python3 {cwd_reader}"}), refused)
        # 5. python3 -c referencing landing in its own directory via cd
        self.assertEqual(
            self.decide("Bash", {"command": f"cd {self.secrets_dir} && python3 -c \"print(open('code').read())\""}),
            refused,
        )
        # 6. python3 x.py referencing landing via symlink
        link_dir = self.tmp / "linkdir"
        link_dir.symlink_to(self.secrets_dir)
        sym_reader = self.proj / "read_sym.py"
        sym_reader.write_text(f"print(open('{link_dir}/gpw').read())\n")
        self.assertEqual(self.decide("Bash", {"command": f"python3 {sym_reader}"}), refused)
        # 7. cp -r <landing dir> /tmp
        self.assertEqual(self.decide("Bash", {"command": f"cp -r {self.secrets_dir} /tmp/out"}), refused)
        # 8. runner directly given landing path
        self.assertEqual(self.decide("Bash", {"command": f"bash {self.landings['bwm']}"}), refused)
        # 9. ~/ home-relative full path inside script
        home_dir = self.tmp / "home"
        home_secret = home_dir / "mysecret" / "code"
        home_secret.parent.mkdir(parents=True, exist_ok=True)
        home_secret.write_text("synthetic-home-code\n")
        elevate.remember(
            self.st,
            secrets.token_hex(16),
            {"name": "HOME_CODE", "result": "saved", "kind": "secret",
             "where": {"mode": "file", "path": str(home_secret)}},
        )
        tilde_reader = self.proj / "read_tilde.py"
        tilde_reader.write_text("print(open('~/mysecret/code').read())\n")
        self.assertEqual(self.decide("Bash", {"command": f"python3 {tilde_reader}"}), refused)

    def test_security_review_edge_cases_refused(self):
        refused = ("deny", "off_list_credential")
        # F1: renamed symlink to a landing file passed directly to a runner
        renamed_link = self.proj / "run.sh"
        renamed_link.symlink_to(self.landings["code"])
        for cmd in (f"bash {renamed_link}", f"python3 {renamed_link}", str(renamed_link)):
            with self.subTest(f1=cmd):
                self.assertEqual(self.decide("Bash", {"command": cmd}), refused)
        # F2: shell redirection / assignment / --file= / escaped quotes around landing name or path
        for idx, body in enumerate((
            "read -r x<.env\n",
            "f=.env; cat \"$f\"\n",
            "cat .env>/tmp/out\n",
        )):
            sh = self.proj / f"f2_{idx}.sh"
            sh.write_text(body)
            with self.subTest(f2_script=body.strip()):
                self.assertEqual(self.decide("Bash", {"command": f"bash {sh}"}), refused)
        for cmd in (
            "bash -c 'cat <.env'",
            "python3 -c 'print(1)' --file=.env",
            f'python3 -c \'exec("print(open(\\"{self.landings["code"]}\\").read())")\'',
        ):
            with self.subTest(f2=cmd):
                self.assertEqual(self.decide("Bash", {"command": cmd}), refused)
        # F3: ${HOME}/symlink/basename pointing to landing outside real_home
        home_link = self.tmp / "home" / "linkdir"
        home_link.symlink_to(self.secrets_dir)
        brace_reader = self.proj / "read_home_brace.py"
        brace_reader.write_text('echo "${HOME}/linkdir/gpw"\n')
        self.assertEqual(self.decide("Bash", {"command": f"bash {brace_reader}"}), refused)
        # Ensure --kind=code (non-landing in cwd) remains allowed with broadened boundaries
        self.assertEqual(self.decide("Bash", {"command": "python3 -c 'print(1)' --kind=code"}), ("allow", "off_list"))


if __name__ == "__main__":
    unittest.main()
