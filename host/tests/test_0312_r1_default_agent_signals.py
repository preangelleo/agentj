"""R-0109 R1: the host classifies a failed owner turn into S0–S5 for the Default Agent; S6 and non-owner turns never trigger."""
import _hermetic  # noqa: F401
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from agentj import default_agent_signals as das

NOW = datetime(2026, 12, 11, 10, 0).timestamp()          # local 10:00
H = 3600


def at(hour):                                            # the next local hour:00 after NOW
    d = datetime.fromtimestamp(NOW).replace(hour=hour, minute=0, second=0, microsecond=0)
    return (d if d.timestamp() > NOW else d + timedelta(days=1)).timestamp()


def sig(error='', **kw):
    kw.setdefault('now', NOW)
    return das.classify(error, **kw)


class Signals(unittest.TestCase):
    def check(self, error, signal, reason, retry_at=None, **kw):
        with self.subTest(error=error, **{k: v for k, v in kw.items() if k != 'quota'}):
            self.assertEqual(sig(error, **kw), {'signal': signal, 'reason': reason, 'retry_at': retry_at})

    def test_s0_no_usable_harness(self):
        self.check('', 'S0', 'no_harness', harness_ready=False)
        # install time: nothing installed wins over the missing-binary words it also produces
        self.check('这台Agent J 主机上没找到 Claude Code（claude 命令）。装好并登录后再试。', 'S0', 'no_harness',
                   harness_ready=False, started=False)

    def test_s1_window_and_429(self):
        self.check('5-hour limit reached ∙ resets 3pm', 'S1', 'rate_limit_5h', at(15), harness='claude')
        self.check("You've hit your session limit · resets 1pm", 'S1', 'rate_limit_5h', at(13))
        self.check('API Error: 429 {"type":"error","error":{"type":"rate_limit_error","message":"This request would exceed '
                   'your account\'s rate limit. Please try again later."}}', 'S1', 'rate_limit_429', harness='claude')
        self.check('exceeded retry limit, last status: 429 Too Many Requests, request id: <id>', 'S1', 'rate_limit_429',
                   harness='codex')
        self.check("You've hit your usage limit. try again in 2 hours.", 'S1', 'usage_limit', NOW + 2 * H, harness='codex')
        self.check('Claude AI usage limit reached|1765450800', 'S1', 'usage_limit', 1765450800.0, harness='claude',
                   now=1765450800 - 3 * H)
        # Claude's rejected rate event names the window exactly (host-observed, not the model's words)
        self.check('Claude AI usage limit reached', 'S1', 'rate_limit_5h', NOW + H, harness='claude',
                   rate={'status': 'rejected', 'rateLimitType': 'five_hour', 'resetsAt': NOW + H})

    def test_s2_weekly(self):
        self.check("You've hit your weekly limit · resets 9am", 'S2', 'weekly_limit', at(9), harness='claude')
        self.check('usage_limit_reached: weekly limit, try again in 2 hours', 'S2', 'weekly_limit', NOW + 2 * H,
                   harness='codex')
        self.check('Opus weekly limit reached ∙ resets 9am', 'S2', 'model_limit', at(9), harness='claude')
        # an unnamed limit resetting further away than any 5-hour window is the weekly one
        self.check("You've hit your usage limit. Upgrade to Pro (https://chatgpt.com/explore/pro), or try again in "
                   "2 days 4 hours.", 'S2', 'weekly_limit', NOW + 52 * H, harness='codex')
        # an unnamed limit with the week used up per the quota report row (codex shape) → S2, reset from the reading
        row = {'harness': 'codex', 'status': 'ok', 'used_pct': 100.0, 'reset_at': NOW + 30 * H,
               'h5': {'used_pct': 20.0, 'reset_at': NOW + 2 * H}}
        self.check("You've hit your usage limit.", 'S2', 'weekly_limit', NOW + 30 * H, harness='codex', quota=row)
        self.check('Claude AI usage limit reached', 'S2', 'weekly_limit', NOW + 40 * H, harness='claude',
                   rate={'status': 'rejected', 'rateLimitType': 'seven_day', 'resetsAt': NOW + 40 * H})
        # live meters shape; unrecognised text but the week is used up and the turn failed (v1 §1.1 S2)
        meters = {'h5': {'pct': 10, 'reset': NOW + H}, 'week': {'pct': 97, 'reset': NOW + 20 * H}}
        self.check('', 'S2', 'weekly_limit', NOW + 20 * H, quota=meters)

    def test_s3_login(self):
        self.check('Not logged in · Please run /login', 'S3', 'login', harness='claude')
        self.check('OAuth token has expired. Please obtain a new token or refresh your existing token.', 'S3', 'login',
                   harness='claude')
        self.check('Invalid API key · Please run /login', 'S3', 'login', harness='claude')
        self.check('ERROR: unexpected status 401 Unauthorized: refresh token was revoked; sign in again', 'S3', 'login',
                   harness='codex')
        # the org turned subscriptions off: auth_rescue's rule — sign in with another account (0269 #462)
        self.check('Your organization has disabled Claude subscription access', 'S3', 'login', harness='claude')

    def test_s4_billing(self):
        self.check('Credit balance is too low', 'S4', 'credit_low', harness='claude')
        self.check('api_credit_low', 'S4', 'credit_low')                 # agent.fail_notice's reduced signal
        self.check('stream error: 429 {"error":{"code":"insufficient_quota","message":"You exceeded your current quota, '
                   'please check your plan and billing details."}}', 'S4', 'credit_low', harness='codex')
        self.check('To use Codex with your ChatGPT plan, upgrade to Plus: https://chatgpt.com/explore/plus.', 'S4', 'plan',
                   harness='codex')

    def test_s5_process(self):
        self.check('', 'S5', 'not_started', started=False)
        self.check('Credit balance is too low', 'S5', 'not_started', started=False)   # it never ran: start fact first
        self.check('这台Agent J 主机上没找到 Claude Code（claude 命令）。装好并登录后再试。', 'S5', 'binary_missing',
                   harness='claude')
        self.check('bash: codex: command not found', 'S5', 'binary_missing', harness='codex')
        self.check('spawn codex ENOENT', 'S5', 'binary_missing', harness='codex')
        self.check('Codex（app-server）没有启动', 'S5', 'not_started', harness='codex')
        self.check('Kimi Code（acp）没有启动（OSError）。', 'S5', 'not_started', harness='kimi')

    def test_s6_offline_and_non_owner_never_trigger(self):
        for error in ('5-hour limit reached ∙ resets 3pm', 'API Error: 429 rate_limit_error', 'Not logged in · Please run '
                      '/login', 'Credit balance is too low', ''):
            with self.subTest(error=error):
                self.assertIsNone(sig(error, online=False))
                self.assertIsNone(sig(error, online=False, harness_ready=False, started=False))
                self.assertIsNone(sig(error, owner_turn=False))
                self.assertIsNone(sig(error, owner_turn=False, harness_ready=False, started=False))

    def test_unrecognised_failures_do_not_trigger(self):
        full = {'week': {'pct': 100, 'reset': NOW + 9 * H}}
        for error, quota in (('Agent J 出错（ValueError），这条没有完成。', None), ('', None),
                             ('unable to connect to API (ECONNREFUSED)', full),      # provider unreachable ≠ a used-up week
                             ('Opus 4.7 does not support this effort level', None)):
            with self.subTest(error=error):
                self.assertIsNone(sig(error, quota=quota))
        # a window whose reset already passed is not "used up": the unnamed limit stays S1 with no reset time
        self.assertEqual(sig("You've hit your usage limit", quota={'week': {'pct': 100, 'reset': NOW - 60}}),
                         {'signal': 'S1', 'reason': 'usage_limit', 'retry_at': None})

    def test_retry_at_only_when_reliable(self):
        self.assertIsNone(sig("You've hit your usage limit. Upgrade or try again later.")['retry_at'])
        self.assertIsNone(sig('5-hour limit reached ∙ resets Oct 19')['retry_at'])      # no time of day
        self.assertIsNone(sig('Claude AI usage limit reached|1765450800', now=1765450800 + 60)['retry_at'])  # past
        self.assertIsNone(sig('5-hour limit reached', quota={'h5': {'pct': 50, 'reset': NOW + H}})['retry_at'])

    def test_owner_turn_helper(self):
        agent = SimpleNamespace(cfg={})
        with patch('agentj.provenance.untrusted_turn', return_value=False), \
                patch('agentj.provenance.unattended_turn', return_value=None):
            self.assertTrue(das.owner_turn(agent))
            self.assertFalse(das.owner_turn(SimpleNamespace(cfg={'_workflow_ceo': True})))
        with patch('agentj.provenance.untrusted_turn', return_value=True), \
                patch('agentj.provenance.unattended_turn', return_value=None):
            self.assertFalse(das.owner_turn(agent))
        with patch('agentj.provenance.untrusted_turn', return_value=False), \
                patch('agentj.provenance.unattended_turn', return_value='scheduled_task'):
            self.assertFalse(das.owner_turn(agent))


class Recovered(unittest.TestCase):
    def test_window_signals_recover_at_retry_at(self):
        for s in ('S1', 'S2'):
            x = {'signal': s, 'reason': 'usage_limit', 'retry_at': NOW + 100}
            with self.subTest(signal=s):
                self.assertFalse(das.recovered(x, now=NOW))
                self.assertTrue(das.recovered(x, now=NOW + 100))
                self.assertTrue(das.recovered(x, now=NOW + 9 * H))

    def test_readings_show_a_new_window(self):
        s1 = {'signal': 'S1', 'reason': 'rate_limit_5h', 'retry_at': NOW + H}
        self.assertTrue(das.recovered(s1, quota={'h5': {'pct': 3, 'reset': NOW + 6 * H}}, now=NOW))      # new window
        self.assertFalse(das.recovered(s1, quota={'h5': {'pct': 99, 'reset': NOW + H}}, now=NOW))        # same window
        self.assertFalse(das.recovered(s1, quota={'h5': {'pct': 30, 'reset': NOW + H}}, now=NOW))        # stale reading
        self.assertFalse(das.recovered(s1, quota={'week': {'pct': 3, 'reset': NOW + 90 * H}}, now=NOW))  # wrong window
        s2 = {'signal': 'S2', 'reason': 'weekly_limit', 'retry_at': NOW + 30 * H}
        row = {'status': 'ok', 'used_pct': 2.0, 'reset_at': NOW + 190 * H}
        self.assertTrue(das.recovered(s2, quota=row, now=NOW))
        self.assertFalse(das.recovered(s2, quota={**row, 'reset_at': NOW + 30 * H, 'used_pct': 99.0}, now=NOW))

    def test_unknown_reset_waits_for_a_real_turn(self):
        x = {'signal': 'S1', 'reason': 'rate_limit_429', 'retry_at': None}
        self.assertFalse(das.recovered(x, quota={'h5': {'pct': 1, 'reset': NOW + 4 * H}}, now=NOW + 99 * H))

    def test_non_window_signals_never_self_recover(self):
        for s in ('S0', 'S3', 'S4', 'S5'):
            with self.subTest(signal=s):
                self.assertFalse(das.recovered({'signal': s, 'reason': 'x', 'retry_at': NOW}, now=NOW + 99 * H,
                                               quota={'h5': {'pct': 0, 'reset': NOW + 100 * H}}))
        self.assertFalse(das.recovered(None))
        self.assertFalse(das.recovered({}))


if __name__ == '__main__':
    unittest.main()
