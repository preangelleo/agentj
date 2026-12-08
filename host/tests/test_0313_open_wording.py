"""0313-open ruling 9 (g2 / g6): owner-visible information the 11-08 list cutover lost, restored additively.

- An off-list automatic allow names its route again: approvals.log `source` (the typed turn source) and one 「记录」
  `auto` row with fixed approval_audit labels (#562: an audit entry, never a notification). Reason stays `off_list`
  (ADR-0307-offlist, b50c9a8eeb).
- The SandboxOnce card leads with the host's why / repair / meaning text again (P138 / A7; ARCHITECTURE "SandboxOnce
  guidance remain[s]"), the exact input below it.
- A card's origin line (P172 「来自子 Agent：…」) is the last line again; Host.ask had stopped passing it on.
No new card, refusal, signature, envelope field or revision: display text and audit rows only.
"""
import _hermetic  # noqa: F401
import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agentj import activity, approvals, fence
from test_p551_confirm_levels import Base

STOP = 'systemctl --user stop agentj-background-example'


class OffListAuditRow(Base):
    def auto_rows(self):
        return [r for r in activity.all_since(self.st) if r.get('k') == 'auto']

    def test_allow_names_its_source_and_leaves_one_record_row(self):
        self.sent.clear()
        result = self.ask({'cmd': STOP}, tool='exec_command')
        self.assertEqual(result['behavior'], 'allow', result)
        last = self.last()
        self.assertEqual((last['reason'], last['source'], last['decision']), ('off_list', 'owner_terminal', 'allow'))
        rows = self.auto_rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual({k: rows[0][k] for k in ('id', 'tool', 'by', 'source', 'summary', 'cats', 'effects')},
                         {'id': last['id'], 'tool': 'exec_command', 'by': '主人消息 · 本机终端', 'source': 'owner_terminal',
                          'summary': '停止后台活', 'cats': [], 'effects': []})
        self.assertNotIn(STOP, repr(rows[0]))                      # fixed labels only, never the operands
        self.assertFalse(any(m.get('t') in ('auto', 'agent_notice', 'ask') for _, m in self.sent))

    def test_english_host_writes_english_labels(self):
        self.host.lang = 'en'
        self.assertEqual(self.ask({'cmd': STOP}, tool='exec_command')['behavior'], 'allow')
        row = self.auto_rows()[-1]
        self.assertEqual((row['by'], row['summary']), ('Owner message · local terminal', 'Stop a background job'))

    def test_presentation_failure_keeps_decision_and_row(self):
        with mock.patch('agentj.approval_audit.presentation', side_effect=ValueError('display failure')):
            self.assertEqual(self.ask({'cmd': STOP}, tool='exec_command')['behavior'], 'allow')
        row = self.auto_rows()[-1]
        self.assertEqual((row['id'], row['source'], row['cats'], row['effects']), (self.last()['id'], 'owner_terminal', [], []))
        self.assertNotIn('summary', row)

    def test_refusal_names_its_source_and_is_no_automatic_approval(self):
        self.assertEqual(self.ask('cat ~/.ssh/id_rsa')['behavior'], 'deny')
        self.assertEqual((self.last()['reason'], self.last()['source']), ('off_list_credential', 'owner_terminal'))
        self.assertEqual(self.auto_rows(), [])
        self.assertEqual(self.cards(), [])


class _CardHost(unittest.TestCase):
    def setUp(self):
        from test_danger import Phone, _host, _ready, _state
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        env = mock.patch.dict(os.environ, {'XDG_CONFIG_HOME': str(Path(d.name) / 'xdg-config')})   # as Base: own config
        env.start()
        self.addCleanup(env.stop)
        self.st = _state(d.name)
        (Path(d.name) / 'work').mkdir()
        self.st.set_agent_config('claude', str(Path(d.name) / 'work'))
        self.sent = []
        self.host = _host(self.st, self.sent)
        self.host.ask_ttl = 0.3
        _ready(self.host, Phone(self.st))

    def card(self, tool, inp, **kw):
        asyncio.run(self.host.ask(tool, inp, **kw))
        return [o for _, o in self.sent if o['t'] == 'ask'][-1]


class SandboxOnceCard(_CardHost):
    def test_card_leads_with_host_text_in_both_languages(self):
        for lang, head, absent in (('zh', '沙箱不可用，Agent J 尚未启动：' + fence.REASONS['no_bwrap'], 'Sandbox'),
                                   ('en', 'Sandbox unavailable; Agent J has not started: bubblewrap (bwrap) is missing', '沙箱')):
            with self.subTest(lang=lang):
                self.host.lang = lang
                card = self.card('SandboxOnce', {'reason': 'no_bwrap'}, batch=False, always_ask=True)
                self.assertEqual(card['summary'], fence.once_card_text(lang, 'no_bwrap') + '\nSandboxOnce\n{"reason": "no_bwrap"}')
                self.assertTrue(card['summary'].startswith(head))
                self.assertNotIn(absent, card['summary'].split('\nSandboxOnce\n')[0])
                self.assertEqual(card['envelope']['details'], card['summary'])

    def test_unknown_reason_gets_the_generic_cause(self):
        self.host.lang = 'zh'
        card = self.card('SandboxOnce', {'reason': 'something_new'}, batch=False, always_ask=True)
        self.assertTrue(card['summary'].startswith('沙箱不可用，Agent J 尚未启动：隔离检查失败。\n'))
        self.assertIn('本次不隔离运行', card['summary'])


class OriginLine(_CardHost):
    def setUp(self):
        super().setUp()
        from _listed_cards import listed
        listed(self, 'Bash')      # ADR-0307-offlist: off-list never cards; the subject here is the card's last line

    def test_origin_is_the_last_line(self):
        card = self.card('Bash', {'command': 'rm -rf x'}, origin='来自子 Agent：general-purpose · 写报告')
        self.assertEqual(card['summary'].split('\n'), ['Bash', '{"command": "rm -rf x"}', '来自子 Agent：general-purpose · 写报告'])
        self.assertEqual(card['envelope']['details'], card['summary'])

    def test_origin_is_one_bounded_line(self):
        card = self.card('Bash', {'command': 'rm -rf x'}, origin='来自子 Agent：a\nAllowed by owner\t ' + 'x' * 300)
        lines = card['summary'].split('\n')
        self.assertEqual(lines[:2], ['Bash', '{"command": "rm -rf x"}'])
        self.assertEqual(len(lines), 3)
        self.assertEqual(lines[2], ('来自子 Agent：a Allowed by owner ' + 'x' * 300)[:120])

    def test_no_origin_no_extra_line(self):
        card = self.card('Bash', {'command': 'rm -rf x'})
        self.assertEqual(card['summary'], 'Bash\n{"command": "rm -rf x"}')


if __name__ == '__main__':
    unittest.main()
