"""vr-button-local-1222: `agentj button` lists and prints the buttons a reply can carry. It reads one bundled file, and runs,
signs and sends nothing."""
import _hermetic  # noqa: F401,I001
import contextlib
import io
import json
import pathlib
import sys
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from agentj import cli, reply_buttons as rb  # noqa: E402

ENABLED = ['repair', 'reset-link', 'fix-link', 'resume', 'hold', 'hostupg', 'refresh', 'theme', 'speak', 'updates']


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), mock.patch('socket.socket.connect', side_effect=AssertionError('network')), \
            mock.patch('subprocess.Popen', side_effect=AssertionError('process')):
        try:
            code = cli.main(['button', *argv])
        except SystemExit as e:
            code = e.code
    return code or 0, out.getvalue(), err.getvalue()


class Command(unittest.TestCase):
    def test_list_shows_the_enabled_buttons_only(self):
        code, out, _ = run('list')
        self.assertEqual(code, 0)
        refs = [line.split('\t')[0] for line in out.splitlines()]
        self.assertEqual([*dict.fromkeys(r.split('=')[0] for r in refs)], ENABLED)
        self.assertIn('theme=dark\t换成深色', out)
        self.assertNotIn('restart-agent', out)
        code, out, _ = run('list', '--json')
        rows = json.loads(out)
        self.assertEqual([r['id'] for r in rows], ENABLED)
        self.assertEqual(rows[4], {'id': 'hold', 'name': rb.registry()['hold']['name']['zh'], 'values': ['on', 'off'], 'fingerprint': False})

    def test_show_prints_the_line_to_paste(self):
        self.assertEqual(run('show', 'repair', 'theme=dark')[:2], (0, '[一键修复](settings:do/repair) [换成深色](settings:do/theme=dark)\n'))
        self.assertEqual(json.loads(run('show', 'speak=on', '--json')[1]), ['[打开自动朗读](settings:do/speak=on)'])

    def test_a_wrong_id_or_value_fails_with_the_three_closest(self):
        for ref, near in (('repare', 'repair'), ('theme=purple', 'theme='), ('theme', 'theme='), ('restart-agent', ''), ('repair=now', 'repair'), ('__proto__', '')):
            code, out, err = run('show', ref)
            self.assertEqual((code, out), (2, ''), ref)
            self.assertEqual(err.count(' · '), 2, err)
            self.assertIn(near, err.split('。最接近的：')[1])
        self.assertEqual(run('show')[0], 2)
        self.assertEqual(run('run', 'repair')[0], 2, 'there is no way to run one')

    def test_one_root_parser_name(self):
        self.assertEqual(sum(p.read_text('utf-8').count("add_parser('button'") + p.read_text('utf-8').count('add_parser("button"')
                             for p in (HERE.parent / 'agentj').glob('*.py')), 1)

    def test_the_bundled_file_is_the_page_s_registry(self):
        src = json.loads((HERE.parent.parent / 'web' / 'button-registry.json').read_text('utf-8'))
        mine = rb.registry()
        self.assertEqual([r['id'] for r in src], list(mine))
        for r in src:
            self.assertEqual((r['name'], r['values'], r['fingerprint'], r['enabled'], r['faces']),
                             tuple(mine[r['id']][k] for k in ('name', 'values', 'fingerprint', 'enabled', 'faces')))


if __name__ == '__main__':
    unittest.main()
