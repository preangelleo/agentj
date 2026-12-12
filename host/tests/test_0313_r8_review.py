"""R-0109 R8 security review (评审纠正): F1 an explicit data region (cn / global) never hands the Default Agent's chats to
the free service — a failed gateway open or renewal goes to P401 instead; `auto` keeps paid → free → P401. F3 a renewal
that falls back to the free model only shows that route's notice in that turn (nothing forwarded before it was seen).
F8 an open answer without `expires_at` is a failed open; a stand-in notice alone never renews the token."""
import _hermetic  # noqa: F401
import time
from unittest.mock import patch

from agentj import default_agent as da, fallback
from agentj import default_agent_gateway as gw
from test_0312_r2_default_agent import FREE, FakeOC, owner_agent
from test_0313_r8_gateway import GBase, SeatHost, until


class ExplicitRegion(GBase):
    async def take(self, h):
        a = owner_agent(h)
        with patch.object(fallback, 'diagnose', return_value=None) as diag:
            await fallback.after_failure(h, a)
        return a, diag

    async def test_explicit_region_without_gateway_never_uses_the_free_model(self):
        for region in ('cn', 'global'):
            self.host = h = SeatHost(self.tmp, 'API Error: 429')
            h.preferences['agent']['default_agent_region'] = region
            with patch.object(gw, 'URL', ''), patch.object(da, 'free_model', side_effect=AssertionError('free route')):
                _, diag = await self.take(h)
            self.assertIsNone(getattr(h, '_da', None))
            diag.assert_called_once()                                        # P401: diagnosis / local Qwen / report
            self.assertFalse(any('不留存' in n for n in h.notices))

    async def test_explicit_region_gateway_refused_goes_to_p401(self):
        self.host = h = SeatHost(self.tmp, 'API Error: 429')
        h.preferences['agent']['default_agent_region'] = 'global'
        self.fake.refuse['open'] = (403, 'seat_unknown')
        with patch.object(da, 'free_model', side_effect=AssertionError('free route')):
            _, diag = await self.take(h)
        self.assertIsNone(getattr(h, '_da', None))
        diag.assert_called_once()

    async def test_explicit_region_failed_renewal_ends_without_the_free_model(self):
        self.host = h = SeatHost(self.tmp, 'API Error: 429')
        h.preferences['agent']['default_agent_region'] = 'cn'
        a, _ = await self.take(h)
        d = h._da
        self.assertEqual(d.model, gw.MODEL)
        await d.turn(a.cur_send)
        self.fake.refuse['open'] = (402, 'budget_exhausted')
        d.gw.exp = time.time() + 100
        with patch.object(da, 'free_model', side_effect=AssertionError('free route')):
            self.assertFalse(await d.turn(a.cur_send))                       # main path → P401 on failure
        self.assertIsNone(getattr(h, '_da', None))
        self.assertTrue(await until(lambda: 'close' in self.fake.kinds()))

    async def test_auto_keeps_paid_then_free(self):
        self.host = h = SeatHost(self.tmp, 'API Error: 429')
        self.fake.refuse['open'] = (503, 'busy')
        await self.take(h)
        self.assertEqual(h._da.model, FREE)


class SkillSaysWhatRegionDoes(GBase):
    def test_skill_scopes_the_region_to_the_service_route(self):
        from test_0313_r8_gateway import SKILL
        text = SKILL.read_text()
        start = text.index('## 默认助手 / Default Agent')
        section = text[start:text.find('\n## ', start + 1)]
        self.assertIn('applies only to the Agent J service route', section)
        self.assertIn('never uses the free service', section)
        self.assertNotIn('the next session uses the new region.', section)


class RenewNoticeFirst(GBase):
    async def test_free_fallback_notice_is_the_whole_turn(self):
        self.host = h = SeatHost(self.tmp, 'API Error: 429')
        a = owner_agent(h)
        with patch.object(fallback, 'diagnose'):
            await fallback.after_failure(h, a)
        d = h._da
        await d.turn(a.cur_send)
        prompts = len(FakeOC.made[0].prompts)
        self.fake.refuse['open'] = (402, 'budget_exhausted')
        d.gw.exp = time.time() + 100
        self.assertTrue(await d.turn(a.cur_send))                            # handled: the notice is the reply
        self.assertIn('不留存、不训练', h.notices[-1])
        self.assertEqual(len(FakeOC.made), 1)                                # no free-model stand-in started yet
        self.assertEqual(len(FakeOC.made[0].prompts), prompts)               # nothing forwarded in that turn
        self.assertTrue(await d.turn(a.cur_send))                            # the next message goes to the free model
        self.assertEqual(len(FakeOC.made), 2)
        self.assertEqual(len(FakeOC.made[1].prompts), 1)


class OpenAnswerAndNotice(GBase):
    def test_open_without_expiry_is_a_failed_open(self):
        h = SeatHost(self.tmp)
        orig = self.fake.handle

        def no_exp(path, auth, e):
            st, o = orig(path, auth, e)
            o.pop('expires_at', None) if path.endswith('/open') else None
            return st, o
        self.fake.handle = no_exp
        g = gw.Gate(h, 'S1', 'global')
        self.assertFalse(g.open())
        self.assertIsNone(g.token)
        self.assertNotIn('heartbeat', self.fake.kinds())

    async def test_a_stand_in_notice_alone_does_not_renew(self):
        self.host = h = SeatHost(self.tmp, 'API Error: 429')
        a = owner_agent(h)
        with patch.object(fallback, 'diagnose'):
            await fallback.after_failure(h, a)
        d = h._da
        await d.turn(a.cur_send)
        tok = d.gw.token
        d.noted = True
        await d.turn(a.cur_send)
        self.assertEqual(d.gw.token, tok)
        self.assertEqual(self.fake.kinds().count('open'), 1)
        self.assertEqual(len(FakeOC.made), 1)


if __name__ == '__main__':
    import unittest
    unittest.main()
