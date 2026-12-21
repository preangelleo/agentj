"""#488: the original launcher inputs must reach a real Host refusal, even in full access.

0.33.0 zero-intercept: launcher commands of the harness are no longer judged; only the pass-through outcome is pinned."""
import _hermetic  # noqa: F401
from unittest import mock

from test_p551_confirm_levels import Base


class LauncherHostRefusal(Base):
    # 0.33.0 zero-intercept: harness launcher commands are no longer refused as unresolved_execution (test deleted).

    def test_known_inner_command_retains_actual_uv_and_plain_command_is_automatic(self):
        self.harness()
        self.assertEqual(self.ask('env -S "ls -la"')["behavior"], "allow")
        for command in ("git push --force origin main", "env --split-string='git push --force origin main'"):
            with self.subTest(command=command):
                before = len(self.cards())
                with mock.patch("subprocess.Popen", side_effect=AssertionError("classification only")) as execute:
                    result = self.ask(command, batch=False)
                # 0.33.0 zero-intercept: the harness command passes the tunnel unjudged: no card, no UV, reason "harness".
                self.assertEqual(result["behavior"], "allow")
                self.assertEqual(len(self.cards()), before)
                self.assertEqual(self.last()["reason"], "harness")
                execute.assert_not_called()
