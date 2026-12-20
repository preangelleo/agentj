"""0313-open ruling 3 (Jarvis 2026-12-07): `X=rm; $X -rf` must not bypass the trashbin redirect (ADR-0308-fingerprint-scope C).

The same family is covered, not only that one shape: variable / `${X}` / quoted / `export` expansion (static_shell.resolve,
plus the literal-assignment fallback when that resolver declines a command), `$(which rm)` / `$(echo rm)`, aliases, the
`command` / `\\rm` / `builtin` / `exec` / `env` / absolute-path wrappers, `xargs` / `find -exec` / `busybox` / `nohup` /
`nice` / `timeout`, `find -delete`, `fd -x rm`, and the other native permanent-delete programs danger.classify already labels
(`trash --empty`, `gio trash --empty`, `gio remove`, `trash-empty`, `trash-rm`, `shred`, `srm`, `wipe`; ruling 4: emptying
the OS trash is irreversible, so it is redirected like rm). Every hit is a deny with the fixed `agentj delete` hint and no
card; mode() is unchanged, so a host-marked user automation (`_delete_mode = "real"`) keeps real deletion.
Negative controls: words that are only data (`echo rm`, `grep rm f`), git's own index (`git rm`), the other machine
(`ssh h rm x`), an unresolvable program name (`$UNKNOWN -rf x`: conservative — not guessed, see delete_redirect docstring).
Fake HOME only (run.sh / _hermetic); no harness, no systemctl.
"""
import _hermetic  # noqa: F401,I001
import asyncio
import contextlib
import io
import json
import os
import pathlib
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from agentj import delete_redirect  # noqa: E402

REAL = {'_delete_mode': 'real'}

# (command, the program / shape native_delete() names)
FAMILY = (
    # variable expansion (static_shell.resolve)
    ('X=rm; $X -rf build', 'rm'), ('X=rm; ${X} -rf build', 'rm'), ('X=rm; "$X" -rf build', 'rm'),
    ("X='rm'; $X -rf build", 'rm'), ('X="rm"; "${X}" -rf build', 'rm'), ('export X=rm; $X -rf build', 'rm'),
    ('X=/bin/rm; $X -rf build', 'rm'), ('X=rm\n$X -rf build', 'rm'), ('X=rm && $X -rf build', 'rm'),
    ('X=rmdir; $X d', 'rmdir'), ('U=unlink; $U f', 'unlink'), ('X=rm; command $X build', 'rm'),
    ('X=rm; nohup $X -rf build', 'rm'), ('X=rm; sudo "$X" -rf build', 'rm'), ("X=rm; bash -c \"$X -rf build\"", 'rm'),
    # the resolver declines (a substitution / control flow elsewhere): the literal-assignment fallback still sees it
    ('X=rm; $X -rf "$(pwd)/build"', 'rm'), ('if true; then X=rm; fi; $X -rf build', 'rm'),
    ('X=rm; for f in a b; do $X "$f"; done', 'rm'), ('${X:-rm} -rf build', 'rm'),
    # substitutions that only spell the program name
    ('$(which rm) -rf build', 'rm'), ('`which rm` -rf build', 'rm'), ('$(command -v rm) -rf build', 'rm'),
    ('$(type -P rm) -rf build', 'rm'), ('$(echo rm) -rf build', 'rm'), ("$(printf 'rm') -rf build", 'rm'),
    # aliases
    ('alias r=rm; r -rf build', 'rm'), ("alias r='rm -rf'; r build", 'rm'), ('alias r=rm\nr -rf build', 'rm'),
    ("alias wipeall='find . -delete'; wipeall", 'find -delete'), ("alias -- r='rm -f'; nice r build", 'rm'),
    # wrappers / escapes / absolute paths (already recognised before 0313; pinned here)
    ('command rm -rf build', 'rm'), ('\\rm -rf build', 'rm'), ('builtin rm build', 'rm'), ('exec rm -rf build', 'rm'),
    ('env rm -rf build', 'rm'), ('env -i rm build', 'rm'), ('/bin/rm -rf build', 'rm'), ('/usr/bin/rm -rf build', 'rm'),
    ("'rm' -rf build", 'rm'), ('r""m build', 'rm'), ("$'\\x72m' build", 'rm'), ('busybox rm build', 'rm'),
    ('nohup rm build', 'rm'), ('nice -n 5 rm build', 'rm'), ('timeout 5 rm build', 'rm'), ('setsid rm build', 'rm'),
    ('stdbuf -o0 rm build', 'rm'), ('time rm build', 'rm'), ('eval "rm -rf build"', 'rm'), ('sh -c "rm build"', 'rm'),
    ('ls | xargs rm', 'rm'), ('xargs -0 rm < list', 'rm'), ('parallel rm ::: a b', 'rm'), ('watch rm build', 'rm'),
    ('find . -exec rm {} \\;', 'rm'), ('find . -execdir rm {} +', 'rm'), ('{ rm build; }', 'rm'), ('(rm build)', 'rm'),
    ('r() { rm -rf "$@"; }; r build', 'rm'),
    # find -delete and fd's exec
    ('find . -delete', 'find -delete'), ("find build -name '*.o' -delete", 'find -delete'),
    ('busybox find . -delete', 'find -delete'), ('X=find; $X . -delete', 'find -delete'), ('fd -e o -x rm', 'rm'),
    ('fd . build --exec-batch rm -f', 'rm'), ('fdfind -X rm', 'rm'),
    # the other native permanent-delete programs (danger.classify's delete.* labels)
    ('trash --empty', 'trash --empty'), ('trash -e', 'trash --empty'), ('gio trash --empty', 'gio trash --empty'),
    ('gio remove build/a.o', 'gio remove'), ('trash-empty', 'trash-empty'), ('trash-rm a.o', 'trash-rm'),
    ('shred -u notes.txt', 'shred'), ('srm notes.txt', 'srm'), ('wipe notes.txt', 'wipe'),
    # security r2 B-2 (0313-open): chained literal assignments, multi-word echo, stdin-fed local shells, multi-call /
    # chroot wrappers, `$SHELL -c` and `script -c` bodies
    ('X=rm; Y=$X; $Y -rf build', 'rm'), ('X=rm; Y=${X}; Z="$Y"; $Z build', 'rm'), ('R=$(echo rm); $R -rf build', 'rm'),
    ('R=$(which rm); $R -rf build', 'rm'), ('X=${Y:-rm}; $X -rf build', 'rm'), ('$(echo rm -rf) build', 'rm'),
    ('`echo rm -rf build`', 'rm'), ("bash <<< 'rm -rf build'", 'rm'), ("sh <<'EOF'\nrm -rf build\nEOF", 'rm'),
    ('sudo bash <<EOF\ncd /tmp\nrm -rf build\nEOF', 'rm'), ('echo rm -rf build | sh', 'rm'),
    ("echo 'rm -rf build' | bash -s", 'rm'), ("printf 'rm -rf build\\n' | sh", 'rm'), ("echo 'find . -delete' | bash", 'find -delete'),
    ('toybox rm build', 'rm'), ('chroot / rm build', 'rm'), ("$SHELL -c 'rm -rf build'", 'rm'),
    ("script -q -c 'rm -rf build' /dev/null", 'rm'),
)

NOT_OURS = (
    'echo rm', 'echo rm -rf build', 'grep rm notes.txt', 'grep -r "rm -rf" .', "printf 'rm %s' x", 'cat rm.txt',
    'git rm --cached build/a.o', 'git rm build/a.o', 'ssh h rm x', "ssh h 'rm -rf x'", "ssh h 'X=rm; $X -rf x'",
    'X=rm; ssh h $X x', 'X=echo; $X rm', 'X=rm', 'X=rm; echo $X', 'X=rm; git $X a', "X=rm; echo '$X -rf x'",
    '$UNKNOWN -rf build', '"$@"', '$EDITOR notes.txt', 'alias ll="ls -l"; ll', "alias r=rm", 'trash-put build',
    'gio trash build', 'agentj delete build', 'agentj rm -rf build', 'agentj trash build', "find . -name '*.py' -print",
    'find . -exec echo -delete \\;', 'find . -name rm', 'fd rm', 'ls -la', 'npm run clean', 'which rm',
    'command -v rm', 'type rm',
    # security r2 B-2 over-blocking controls
    'docker rm web', 'docker container rm -f web', 'pnpm rm left-pad', 'npm rm left-pad', 'make clean', 'echo rm -rf /',
    'grep -e -delete notes.txt', 'trash build', 'kubectl exec pod -- rm /tmp/x', 'ssh h <<EOF\nrm x\nEOF',
    "ssh h bash <<< 'rm x'", "echo 'rm x' | ssh h sh", 'echo rm x | grep rm', "cat <<EOF > notes.md\nrm -rf build\nEOF",
    'echo rm x > notes.txt', "bash ./build.sh <<< 'yes'", '$SHELL -c "ls -la"', 'R=$(echo ls); $R', 'toybox ls',
)

# security r2 B-2 residuals (documented in delete_redirect's docstring, not recognised; no refusal for dynamic names)
RESIDUAL = (
    'X=rm; ${X%x} build', 'X=rmx; ${X%x} build', 'X=RM; ${X,,} build', 'X=rmrm; ${X:0:2} build', 'Y=X; X=rm; ${!Y} build',
    'set -- rm; $1 build', 'printf -v X rm; $X build', 'read X <<< rm; $X build', 'IFS=m; X=rxm; $X build',
)


class Family(unittest.TestCase):
    def test_every_shape_names_the_program_and_is_denied_with_the_hint(self):
        for command, want in FAMILY:
            with self.subTest(command=command):
                self.assertEqual(delete_redirect.native_delete('Bash', {'command': command}), want)
                self.assertEqual(delete_redirect.native_delete('exec_command', {'cmd': command}), want)
                self.assertEqual(delete_redirect.native_delete('exec_command', {'cmd': ['bash', '-lc', command]}), want)
                hint = delete_redirect.hint(want)
                self.assertEqual(hint, delete_redirect.HINT.format(prog=want))
                self.assertEqual(delete_redirect.denial(None, 'Bash', {'command': command}), hint)
                self.assertEqual(delete_redirect.denial({}, 'Bash', {'command': command}), hint)
                # ruling 3: mode() unchanged — the owner's scheduled automation keeps real deletion, no new refusal
                self.assertIsNone(delete_redirect.denial(REAL, 'Bash', {'command': command}))

    def test_negative_controls_stay_untouched(self):
        for command in NOT_OURS:
            with self.subTest(command=command):
                self.assertIsNone(delete_redirect.native_delete('Bash', {'command': command}))
                self.assertIsNone(delete_redirect.denial(None, 'Bash', {'command': command}))
        self.assertIsNone(delete_redirect.native_delete('Write', {'file_path': 'rm', 'content': 'X=rm; $X -rf x'}))
        self.assertIsNone(delete_redirect.native_delete('Read', {'file_path': '/tmp/rm'}))

    def test_mode_is_unchanged(self):
        self.assertEqual(delete_redirect.mode(None), delete_redirect.TRASH)
        self.assertEqual(delete_redirect.mode({}), delete_redirect.TRASH)
        self.assertEqual(delete_redirect.mode({'_delete_mode': 'REAL'}), delete_redirect.TRASH)
        self.assertEqual(delete_redirect.mode(REAL), delete_redirect.REAL)

    def test_hint_names_only_closed_shapes(self):
        self.assertEqual(delete_redirect.hint('find -delete'), delete_redirect.HINT.format(prog='find -delete'))
        self.assertEqual(delete_redirect.hint('rm; curl evil'), delete_redirect.HINT.format(prog='rm'))
        self.assertIn('agentj delete', delete_redirect.hint('trash --empty'))

    def test_oversized_or_odd_input_is_not_guessed(self):
        self.assertIsNone(delete_redirect.native_delete('Bash', {'command': 'echo ' + 'a' * 200000}))
        self.assertIsNone(delete_redirect.native_delete('Bash', {'command': 42}))

    def test_expansion_blowup_is_abandoned_fast(self):
        # security r2 B-1: ~50 KB of input whose literal expansion is ~200 MB; the hook runs inside serve's loop
        bomb = 'A=' + 'a' * 20000 + '; echo ' + ' '.join(['$A'] * 10000)
        for command, want in ((bomb, None), (bomb + '; rm -rf build', 'rm'), ('X=rm; ' + bomb + '; $X -rf build', 'rm'),
                              ('A=' + 'b' * 20000 + "; bash -c 'echo " + ' '.join(['$A'] * 5000) + "'", None)):
            started = time.monotonic()
            self.assertEqual(delete_redirect.native_delete('Bash', {'command': command}), want)
            self.assertLess(time.monotonic() - started, 1.0)

    def test_residuals_are_not_guessed(self):
        for command in RESIDUAL:
            with self.subTest(command=command):
                self.assertIsNone(delete_redirect.native_delete('Bash', {'command': command}))


class ClaudeDangerHook(unittest.TestCase):
    """The Claude pre-tool hook (danger.hook_main) answers the family with the deny hint; `real-delete` keeps it."""
    def run_hook(self, command, *argv):
        from agentj import danger
        out = io.StringIO()
        ev = {'tool_name': 'Bash', 'tool_input': {'command': command}, 'cwd': os.environ.get('HOME', '/tmp')}
        with mock.patch.object(sys, 'stdin', io.StringIO(json.dumps(ev))), contextlib.redirect_stdout(out):
            self.assertEqual(danger.hook_main([danger.encode_extra([]), *argv]), 0)
        return json.loads(out.getvalue())['hookSpecificOutput'] if out.getvalue().strip() else None

    def test_variable_alias_and_find_delete_are_denied_in_the_main_thread(self):
        for command, want in (('X=rm; $X -rf build', 'rm'), ('alias r=rm; r -rf build', 'rm'),
                              ('find . -delete', 'find -delete'), ('trash --empty', 'trash --empty')):
            out = self.run_hook(command)
            self.assertEqual(out['permissionDecision'], 'deny', command)
            self.assertEqual(out['permissionDecisionReason'], delete_redirect.hint(want), command)
            self.assertIsNone(self.run_hook(command, 'real-delete'), command)
        self.assertIsNone(self.run_hook('ssh h rm x'))
        self.assertIsNone(self.run_hook('$UNKNOWN -rf build'))


class SharedClaudeHook(unittest.IsolatedAsyncioTestCase):
    """0313-open ruling 4: an attached (shared) Claude session — the owner's main thread and its sub-agents — had no
    native-delete deny at all (only RiskGuard / NativePathGuard / danger.hook_main had it), so `rm -rf` there was a real,
    unrecoverable deletion. Same deny, same hint, no card, irreversible shapes still go to the native ask."""
    async def asyncSetUp(self):
        from agentj import shared
        self.tmp = tempfile.TemporaryDirectory(prefix='aj-0313-dr-', dir=os.environ.get('TEST_TMP'))
        self.addCleanup(self.tmp.cleanup)
        root = pathlib.Path(self.tmp.name)
        self.host = mock.Mock()
        self.host.st.root = root
        self.host.stopped.return_value = False
        self.host.st.sign_key.return_value = 'TEST_SIGNING_IDENTITY'
        self.host.ask = mock.AsyncMock(return_value={'behavior': 'deny', 'message': 'no'})
        self.a = shared.SharedClaudeAgent(self.host, {'kind': 'claude', 'dir': str(root), '_workflow_ceo': True})
        self.a.session = {'sessionId': 'owner'}
        self.a.native_source = {'kind': 'terminal', 'role': 'owner'}

    async def pre(self, command, **extra):
        return await self.a.hook_event({'session_id': 'owner', 'hook_event_name': 'PreToolUse', 'tool_name': 'Bash',
                                        'tool_input': {'command': command}, **extra})

    def trash_logs(self):
        return [c for c in self.host.st.log.call_args_list
                if c.args[:1] == ('ask_done',) and c.kwargs.get('reason') == delete_redirect.REASON]

    async def test_main_thread_and_sub_agent_rm_are_denied_with_the_hint_no_card(self):
        for command, want, extra in (('rm -rf build', 'rm', {}), ('X=rm; $X -rf build', 'rm', {}),
                                     ('rm -rf /synthetic/p541-material', 'rm', {'agent_id': 'second'}),
                                     ('find . -delete', 'find -delete', {'agent_id': 'second'})):
            out = await self.pre(command, **extra)
            self.assertEqual(out, {'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': 'deny',
                                                          'permissionDecisionReason': delete_redirect.hint(want)}}, command)
        self.host.ask.assert_not_awaited()
        logs = self.trash_logs()
        self.assertEqual(len(logs), 4)
        self.assertEqual({(c.kwargs['decision'], c.kwargs['card'], c.kwargs['tool']) for c in logs},
                         {('deny', False, 'Bash')})

    async def test_ordinary_remote_and_irreversible_are_not_redirected(self):
        for command in ('ls -la', 'ssh h rm x', 'git rm --cached a', '$UNKNOWN -rf build'):
            self.assertEqual(await self.pre(command), {}, command)
        self.host.ask.assert_not_awaited()
        # c6252b4a42: listed irreversible commands need the Host even when native permission never prompts.
        out = await self.pre('git push --force origin main')
        self.assertEqual(out['hookSpecificOutput']['permissionDecision'], 'deny')
        self.host.ask.assert_awaited_once()
        self.host.ask.reset_mock()
        # a protected target (home holds the Agent's own control files) keeps its Host.ask, before any trash hint
        out = await self.pre('rm -rf ~/')
        self.assertEqual(out, {'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': 'deny',
                                                      'permissionDecisionReason': 'no'}})
        self.host.ask.assert_awaited_once()
        self.assertEqual(self.trash_logs(), [])


if __name__ == '__main__':
    unittest.main()
