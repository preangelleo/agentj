"""0.31.13 (R-0109 default-on QA r2, flowA A-02b + base-control-A2): a heartbeat turn on the main harness hit 429 and
后台动态 showed 「Agent J 这一轮没有正常完成：API Error: 429 {"type":"error",…}」. A failure notice keeps
「API Error: <code>」 and one readable reason; the raw JSON body never reaches the owner. Plain-text results are unchanged,
and the Default Agent classifier still reads the condensed text as a 429 (S1)."""
import _hermetic  # noqa: F401,I001
import pathlib
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from agentj import agent as agents, default_agent_signals as das

QA = ('API Error: 429 {"type":"error","error":{"type":"rate_limit_error","message":'
      '"This request would exceed your account\'s rate limit. Please try again later."}}')
OVER = 'API Error: 529 {"type":"error","error":{"type":"overloaded_error","message":"Overloaded"}}'
OTHER = ('API Error: 400 {"type":"error","error":{"type":"invalid_request_error",'
         '"message":"prompt is too long: 210000 tokens > 200000 maximum"},"request_id":"req_x"}')
CREDIT = ('API Error: 400 {"type":"error","error":{"type":"invalid_request_error",'
          '"message":"Your credit balance is too low to access the Anthropic API."}}')


def raw(text):
    return '{' in text or 'rate_limit_error' in text or '"type"' in text


class Host(SimpleNamespace):
    def __init__(self, lang='zh', **kw):
        self.notices, self.captured = [], []
        super().__init__(lang=lang, turn_failed=Mock(), models_changed=Mock(), quota_resume=Mock(), meter_state={},
                         auth_rescue=None, failover=None, st=SimpleNamespace(log=Mock(), root=pathlib.Path('/nonexistent')),
                         agent_notice=self.notices.append,
                         fallback_failure=lambda text, kind=None: self.captured.append(text), **kw)


def claude(host, lang='zh'):
    a = agents.ClaudeAgent(host, {'kind': 'claude', 'dir': '/tmp', 'model': None, 'language': lang})
    a.halting, a.capture, a.turn_done = False, None, None
    a.native_source = {'kind': 'terminal', 'role': 'owner'}
    return a


class ClaudeResult(unittest.TestCase):
    def fail(self, result, lang='zh'):
        h = Host(lang)
        claude(h, lang).on_event({'type': 'result', 'is_error': True, 'result': result})
        self.assertEqual(len(h.notices), 1)
        return h

    def test_qa_429_notice_has_code_and_reason_no_json(self):
        h = self.fail(QA)
        n = h.notices[0]
        self.assertTrue(n.startswith('Agent J 这一轮没有正常完成：API Error: 429'), n)
        self.assertFalse(raw(n), n)
        self.assertIn('稍后再试', n)

    def test_classifier_still_sees_a_429(self):
        h = self.fail(QA)
        self.assertFalse(raw(h.captured[0]))
        sig = das.classify(h.captured[0], harness='claude', now=0)
        self.assertEqual((sig['signal'], sig['reason']), ('S1', 'rate_limit_429'))

    def test_overloaded(self):
        n = self.fail(OVER).notices[0]
        self.assertIn('API Error: 529', n)
        self.assertIn('繁忙', n)
        self.assertFalse(raw(n), n)

    def test_english_reason(self):
        n = self.fail(QA, 'en').notices[0]
        self.assertIn('API Error: 429', n)
        self.assertIn('rate limit', n.lower())
        self.assertFalse(raw(n), n)

    def test_unknown_type_keeps_the_message_only(self):
        n = self.fail(OTHER).notices[0]
        self.assertIn('API Error: 400', n)
        self.assertIn('prompt is too long', n)
        self.assertFalse(raw(n) or 'req_x' in n or 'invalid_request_error' in n, n)

    def test_json_cut_by_the_notice_limit(self):
        n = self.fail('API Error: 429 {"type":"error","error":{"type":"rate_limit_error","message":"' + 'x' * 400 + '"}}').notices[0]
        self.assertIn('API Error: 429', n)
        self.assertFalse(raw(n), n)

    def test_credit_low_json_still_gets_the_credit_help(self):
        n = self.fail(CREDIT).notices[0]
        self.assertIn('API key 计费', n)

    def test_plain_text_results_unchanged(self):
        for r in ('API Error: 429 rate_limit_error', 'API Error: 500 Internal server error', 'Something broke {x}'):
            with self.subTest(r=r):
                self.assertEqual(self.fail(r).notices[0], 'Agent J 这一轮没有正常完成：' + r)


class Central(unittest.TestCase):
    """Every adapter's notice goes through Agent.fail_notice (Codex, ACP harnesses): condensed there, page or 后台动态."""
    def bare(self, host):
        a = object.__new__(agents.Agent)
        a.host, a.cfg = host, {}
        return a

    def test_background_notice(self):
        h = Host()
        a = self.bare(h)
        a.own_turns = lambda: False
        agents.Agent.fail_notice(a, 'OpenCode 这一轮没有正常完成：' + QA + ' · see status page')
        n, = h.notices
        self.assertEqual(n.split('：')[0], 'OpenCode 这一轮没有正常完成')
        self.assertTrue(n.endswith(' · see status page'), n)
        self.assertFalse(raw(n), n)
        self.assertFalse(raw(h.captured[0]))

    def test_owner_page(self):
        seen = []
        h = Host(owner_failure=lambda t: seen.append(t) or True)
        a = self.bare(h)
        a.own_turns = lambda: True
        agents.Agent.fail_notice(a, 'Agent J 这一轮没有正常完成：' + QA)
        self.assertEqual(h.notices, [])
        self.assertIn('API Error: 429', seen[0])
        self.assertFalse(raw(seen[0]), seen[0])

    def test_two_errors_both_condensed(self):
        h = Host()
        a = self.bare(h)
        a.own_turns = lambda: False
        agents.Agent.fail_notice(a, QA + '\n' + OVER)
        n, = h.notices
        self.assertIn('API Error: 429', n)
        self.assertIn('API Error: 529', n)
        self.assertFalse(raw(n), n)


if __name__ == '__main__':
    unittest.main()
