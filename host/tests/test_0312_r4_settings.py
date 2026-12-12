"""R-0109 R4: Default Agent settings — on/off (default on; off = 0.31.11's P401), data region auto / cn / global with region(),
a one-time region notice that survives a restart, and a gate: no model / provider name in any Default Agent owner text."""
import _hermetic  # noqa: F401
import re
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from agentj import default_agent as da, fallback, preferences, switch_quick
from agentj.preference_data import SCHEMA
from test_0312_r2_default_agent import Base, Host, owner_agent

BANNED = re.compile(r'(?i)deepseek|openrouter|\bglm|qwen|kimi|\bv4|opencode|zhipu|moonshot|试用|\btrial')
SKILL = Path(da.__file__).with_name('skills') / 'agentj-config' / 'SKILL.md'


class Settings(Base):
    def test_schema_defaults_and_values(self):
        self.assertIs(SCHEMA[da.KEY]['default'], True)
        d = preferences.defaults()
        self.assertIs(d['agent']['default_agent'], True)
        # 0.31.13: on by default again (QA r1 + r2 passed); the owner's false still switches it off
        from types import SimpleNamespace as NS
        self.assertTrue(da.on(NS(preferences=d, st=NS(perm_dir=None))))
        self.assertFalse(da.on(NS(preferences={'agent': {'default_agent': False}}, st=NS(perm_dir=None))))
        preferences.validate({'agent': {'default_agent': False}})
        # security review FIX-5 held in 0.31.12; R8 (0.31.13) routes by it: an `agentj config` preference, auto by default
        self.assertEqual(SCHEMA[da.REGION]['enum'], ['auto', 'cn', 'global'])
        self.assertEqual(d['agent']['default_agent_region'], 'auto')
        self.assertIn('default_agent_region', SKILL.read_text())

    def test_region_rules(self):
        h = lambda zone=None, region=None: {'zone': zone, 'locale': None, 'region': region}
        self.assertEqual(da.region({'agent': {'default_agent_region': 'global'}}, 'zh', h('Asia/Shanghai', 'CN')), 'global')
        self.assertEqual(da.region({'agent': {'default_agent_region': 'cn'}}, 'en', h('Europe/Berlin')), 'cn')
        self.assertEqual(da.region({}, 'en', h('Asia/Shanghai', 'CN')), 'cn')
        for r in ('HK', 'MO'):
            self.assertEqual(da.region({}, 'zh', h('Asia/Hong_Kong', r)), 'global')
        self.assertEqual(da.region({}, 'zh', h('Europe/Berlin')), 'global')
        self.assertEqual(da.region({}, 'zh', h()), 'cn')
        self.assertEqual(da.region({}, 'zh', h('Etc/UTC')), 'cn')
        self.assertEqual(da.region({}, 'en', h('UTC')), 'global')
        self.assertEqual(da.region({}, 'zh-CN', h()), 'cn')
        self.assertEqual(da.region({}, 'zh-TW', h()), 'global')
        self.assertEqual(da.region({}, 'en', h()), 'global')
        with patch('agentj.ai_route.hint', lambda: h('Asia/Shanghai', 'CN')):
            self.assertEqual(da.region(), 'cn')


class OnOff(Base):
    async def test_off_is_the_p401_path(self):
        self.host = h = Host(self.tmp, 'API Error: 429')
        h.preferences['agent'] = {'default_agent': False}
        a = owner_agent(h)
        with patch.object(fallback, 'diagnose', return_value='这是兜底模型的回答') as diag, \
                patch.object(switch_quick, 'installed', lambda kinds: list(kinds)):
            await fallback.after_failure(h, a)
        diag.assert_called_once()
        self.assertEqual(h.texts, ['这是兜底模型的回答'])
        self.assertIsNone(getattr(h, '_da', None))
        self.assertFalse(any('默认助手' in n for n in h.notices))

    async def test_region_notice_once_across_restart(self):
        self.host = h = Host(self.tmp, 'API Error: 429')
        await fallback.after_failure(h, owner_agent(h))
        self.assertEqual(len(h.notices), 2)
        self.assertIn('不留存、不训练', h.notices[1])
        self.assertIn('设置', h.notices[1])
        await h._da.end()
        self.assertTrue((Path(self.tmp) / 'default-agent-notice-free-v1').exists())   # versioned: R8 shows its own once
        h2 = Host(self.tmp, 'API Error: 429')                           # a restarted serve on the same state dir
        self.host = h2
        await fallback.after_failure(h2, owner_agent(h2))
        self.assertEqual(len(h2.notices), 1)
        self.assertIsNotNone(h2._da)

    async def test_english_notice(self):
        self.host = h = Host(self.tmp, 'API Error: 429')
        h.lang = 'en'
        await fallback.after_failure(h, owner_agent(h))
        self.assertIn('Default Agent', h.notices[0])
        self.assertIn('no retention or training', h.notices[1])


class NoModelNames(unittest.TestCase):
    """Gate: every owner-visible Default Agent string (i18n tables, rendered lines, settings text, skill section)."""

    def texts(self):
        out = [v for t in da.TEXT.values() for v in t.values()] + list(da.REGION_NOTE.values()) + [da.NOTE, da.PROMPT]
        for lang in ('zh', 'en'):
            for signal, reason in (('S0', 'no_harness'), ('S1', 'rate_limit_5h'), ('S1', 'rate_limit_429'), ('S2', 'weekly_limit'),
                                   ('S3', 'login'), ('S4', 'plan'), ('S5', 'not_started')):
                s = da.Session(SimpleNamespace(lang=lang), SimpleNamespace(kind='claude'), {'signal': signal, 'reason': reason,
                                                                                            'retry_at': 4102444800})
                out.append(s.line())
        for k in (da.KEY,):
            out += [SCHEMA[k]['description'], *SCHEMA[k]['aliases']]
        text = SKILL.read_text()
        start = text.index('## 默认助手 / Default Agent')
        end = text.find('\n## ', start + 1)
        out.append(text[start:end if end > 0 else None])
        return out

    def test_no_model_or_provider_names(self):
        for t in self.texts():
            self.assertNotRegex(t, BANNED)

    def test_gate_catches_a_name(self):
        self.assertRegex('默认助手（DeepSeek V4）', BANNED)


if __name__ == '__main__':
    unittest.main()
