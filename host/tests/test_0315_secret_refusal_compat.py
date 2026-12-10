"""R-0084 compatibility: structured details belong only to known background overlap."""
import _hermetic  # noqa: F401
from contextlib import redirect_stderr
import io
from types import SimpleNamespace
import unittest

from agentj import elevate


class SecretRefusalCompatibility(unittest.TestCase):
    def test_unverified_sources_keep_the_original_result_and_plain_output(self):
        agent = SimpleNamespace(bg_live={"fixture": "shell"})
        for chat, fallback in (
            ("scope_unproven", "scope_unproven"),
            ("source_record_unavailable", "secret_request_not_owner"),
            ("not_checked", "native_main_call_missing"),
        ):
            with self.subTest(chat=chat, fallback=fallback):
                res = elevate._secret_source_result(agent, chat, fallback)
                self.assertEqual(res, {"result": "refused", "why": "secret_source", "detail": elevate.SECRET_SOURCE_DETAIL})
                with redirect_stderr(io.StringIO()) as output:
                    self.assertEqual(elevate._secret_report(res, False), elevate.EXIT_CARD)
                self.assertIn("SECRET_RESULT: refused", output.getvalue())
                self.assertNotIn("Blocking tasks", output.getvalue())
                self.assertNotIn(chat, output.getvalue())

    def test_attested_overlap_still_returns_blocker_and_retry(self):
        for chat, fallback in (("scope_unproven", "background_nonowner_overlap"),
                               ("background_nonowner_overlap", "scope_unproven")):
            with self.subTest(chat=chat, fallback=fallback):
                res = elevate._secret_source_result(SimpleNamespace(bg_live={"fixture": "shell"}), chat, fallback)
                self.assertEqual(res["result"], "refused")
                self.assertEqual(res["reason_code"], "background_nonowner_overlap")
                self.assertEqual(res["blocking_tasks"], ["Background command 1"])
                self.assertEqual(res["retry_after"], "background_tasks_end_and_owner_turn")
