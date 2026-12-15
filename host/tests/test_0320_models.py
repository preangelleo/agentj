"""Display-only evidence from the two additional runner CLIs."""
import _hermetic
import unittest
from unittest.mock import patch
import test_p508_busy_provenance as fixtures
from agentj import busy_probe


class Models(unittest.TestCase):
    setUp = fixtures.Provenance.setUp
    add = fixtures.Provenance.add
    sample = fixtures.Provenance.sample

    def test_cli_only(self):
        for name, flags, model, effort in (
            ('agy',['--model','alpha','--print','--model=prompt'],'alpha',None),
            ('grok',['--cwd','work','-m','beta','--effort','high','-p','--model=prompt'],'beta','high'),
            ('grok',['--model=token-fake','-p','message'],None,None),
            ('agy',['--','--model=prompt'],None,None)):
            self.add(11,10,name,[name,*flags])
            with patch.object(busy_probe,'document',side_effect=AssertionError):
                f = self.sample({'pid':10,'harness':name,'model':'reported','self_reported':True})
            self.assertEqual((f['harness'],f['model'],f['detected']['effort']),(name,model,effort))
            self.assertIsNone(f['detected']['account'])
            self.assertEqual(f['reported']['model'],'reported')
            self.assertEqual(f['conflict'], bool(model))
