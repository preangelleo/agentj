"""R-0113 re-review nits (APPROVE-WITH-NITS). N3: phone restart and credential revocation drop the same-call reuse book
next to `_parked_ok`. N1/N2 were removed in vr-033-zero-intercept: their only vehicle was a fingerprinted harness Bash
call (a charge), and no harness Bash call carries UV any more, so no shared-call repeat row can be produced."""
import _hermetic  # noqa: F401
import inspect
import unittest

from agentj import credential_revoke, phone_restart


class N3(unittest.TestCase):
    def test_restart_and_revoke_drop_the_reuse_book(self):
        for fn in (phone_restart._reopen, credential_revoke.Revocations.apply):
            src = inspect.getsource(fn)
            self.assertIn('_parked_ok', src, fn.__name__)
            self.assertRegex(src, r"pop\(\s*'_approval_repeat'\s*,\s*None\s*\)", fn.__name__)


if __name__ == '__main__':
    unittest.main()
