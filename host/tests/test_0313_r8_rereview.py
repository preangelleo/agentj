"""R-0109 R8 re-review nits (评审纠正): N1 a free-route session ends once the owner sets an explicit region; N2 the skill
says what P401 still sends; N3 the notice-only turn asks the owner to resend; N4 a paid → free switch always shows the free
route's notice again (the shown route never mismatches)."""
import _hermetic  # noqa: F401
import re
import time
from pathlib import Path
from unittest.mock import patch

from agentj import default_agent as da, fallback
from agentj import default_agent_gateway as gw
from test_0312_r2_default_agent import FREE, FakeOC, owner_agent
from test_0313_r8_gateway import BANNED, SKILL, GBase, SeatHost


async def take(h):
    a = owner_agent(h)
    with patch.object(fallback, 'diagnose'):
        await fallback.after_failure(h, a)
    return a


class ExplicitRegionMidSession(GBase):
    async def test_free_session_ends_when_region_becomes_explicit(self):
        for region in ('cn', 'global'):
            with patch.object(gw, 'URL', ''):
                self.host = h = SeatHost(self.tmp, 'API Error: 429')
                a = await take(h)
                d = h._da
                self.assertEqual(d.model, FREE)
                await d.turn(a.cur_send)
                n = len(FakeOC.made[-1].prompts)
                h.preferences['agent']['default_agent_region'] = region
                self.assertFalse(await d.turn(a.cur_send))                   # → the main path (P401 on failure)
            self.assertIsNone(getattr(h, '_da', None))
            self.assertEqual(len(FakeOC.made[-1].prompts), n)                # nothing more reached the free model


class PaidToFreeNotice(GBase):
    async def test_switch_shows_the_free_notice_again_and_asks_to_resend(self):
        (Path(self.tmp) / 'default-agent-notice-free-v1').write_text('1\n')  # the free route's notice was shown before
        self.host = h = SeatHost(self.tmp, 'API Error: 429')
        a = await take(h)
        d = h._da
        self.assertEqual(d.model, gw.MODEL)
        await d.turn(a.cur_send)
        self.fake.refuse['open'] = (402, 'budget_exhausted')
        d.gw.exp = time.time() + 100
        self.assertTrue(await d.turn(a.cur_send))
        self.assertEqual(d.model, FREE)
        self.assertEqual(h.notices[-1], da.REGION_NOTE['zh'] + da.TEXT['zh']['again'])
        self.assertIn('再发一次', h.notices[-1])

    def test_resend_wording_gate(self):
        for k in ('zh', 'en'):
            self.assertTrue(da.TEXT[k]['again'].strip())
            self.assertNotRegex(da.TEXT[k]['again'], BANNED)
        self.assertRegex(da.TEXT['en']['again'], re.compile('send', re.I))


class SkillNamesP401(GBase):
    def test_skill_says_p401_sends_a_redacted_error_summary(self):
        text = SKILL.read_text()
        start = text.index('## 默认助手 / Default Agent')
        section = text[start:text.find('\n## ', start + 1)]
        self.assertIn('redacted error summary', section)
        self.assertIn('agent.fallback_skip', section)
        self.assertNotRegex(section, BANNED)


if __name__ == '__main__':
    import unittest
    unittest.main()
