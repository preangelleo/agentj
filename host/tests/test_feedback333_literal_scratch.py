"""Literal initialized error-on-unset syntax has the same scratch operand."""
import _hermetic
import os
import unittest
from unittest.mock import patch
from agentj import approval_level, danger, policy_registry, routine_uv

class LiteralScratch(unittest.TestCase):
    def setUp(self):
        # /tmp is scratch only for an account whose home is not inside it: fix the account, not the caller's HOME.
        self.enterContext(patch.dict(os.environ,HOME='/home/owner'))
    def floor(self,text):
        inp={'command':text}; requirement=policy_registry.main_requirement('Bash',inp)
        return approval_level.full_access_keep('Bash',inp,danger.classify('Bash',inp),requirement=requirement)
    def test_initialized_literal_scratch_assertion_has_no_extra_uv(self):
        for suffix in ('$D','${D}','${D:?}'):
            self.assertIsNone(self.floor('D=/tmp/agentj-feedback333-fixture; rm -rf "'+suffix+'"'))
    def test_temp_folder_that_holds_the_home_is_not_scratch(self):
        with patch.dict(os.environ,HOME='/tmp/agentj-feedback333-home'):
            self.assertEqual(self.floor('D=/tmp/agentj-feedback333-fixture; rm -rf "$D"'),'delete')
    def test_unknown_rebound_non_scratch_and_secret_targets_keep_the_delete_reason(self):
        # Until 0.33.0 the shared requirement was 'uv' and hid the reason. CONSTITUTION「隧道服务提供商原则」3 and
        # PRODUCT_SPEC「隧道服务提供商与安全设置」: the host never gates a tool call by content, so the requirement is
        # 'allow'. The classifier must still tell a real target from a literal scratch folder, and say why.
        for text in ('rm -rf "${D:?}"',
                     'D=/home/owner/documents; rm -rf "${D:?}"',
                     'D=/tmp/agentj-feedback333-fixture; D=/home/owner/documents; rm -rf "${D:?}"',
                     'D=/tmp/.env; rm -rf "${D:?}"',
                     'D=$(unknown); rm -rf "${D:?}"',
                     'D=/tmp/agentj-feedback333-fixture; mv /home/owner/docs "$D"; rm -rf "${D:?}"'):
            with self.subTest(text=text):
                self.assertEqual(policy_registry.main_requirement('Bash',{'command':text}),'allow')
                self.assertEqual(self.floor(text),'delete')
                self.assertFalse(routine_uv.proven_routine('Bash',{'command':text}))
    def test_unproven_service_controls_are_not_routine(self):
        for text in ('agentj service restart','systemctl --user restart other.service','systemctl --user stop other.service'):
            self.assertFalse(routine_uv.proven_routine('Bash',{'command':text}))
