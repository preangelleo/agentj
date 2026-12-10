"""R-0084: a refused secret request returns diagnostics but creates no card."""
import _hermetic  # noqa: F401
import asyncio
from contextlib import redirect_stderr
import io
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from agentj import approval_material, elevate
import test_0335_secret_validation as validation


class SecretRefusalReceipt(unittest.IsolatedAsyncioTestCase):
    setUp = validation.SecretValidation.setUp
    asyncSetUp = validation.SecretValidation.asyncSetUp
    asyncTearDown = validation.SecretValidation.asyncTearDown
    _turn = validation.SecretValidation._turn
    req = validation.SecretValidation.req
    of = validation.SecretValidation.of

    async def test_origin_refusal_reaches_socket_json_and_cli(self):
        self.host.agent.bg_live = {"sample-a": "shell", "sample-b": "subagent"}
        self.host.busy = SimpleNamespace(mem={"fixture": {"label": "OTHER_OWNER_PRIVATE_TASK"}})

        def proof(_, __):
            return approval_material._source_failure("background_nonowner_overlap")

        with (patch.object(approval_material, "verified_secret_chat", side_effect=proof),
              patch.object(approval_material, "secret_request_origin", side_effect=proof),
              patch("agentj.ctl_auth.refusal", return_value="agent")):
            r, w = await asyncio.open_unix_connection(str(self.el.sock_path))
            try:
                w.write((json.dumps(self.req()) + "\n").encode())
                await w.drain()
                res = json.loads(await asyncio.wait_for(r.readline(), 5))
            finally:
                w.close()
                await w.wait_closed()
        self.assertEqual((res["result"], res["why"]), ("refused", "secret_source"))
        self.assertEqual(res.get("reason_code"), "background_nonowner_overlap")
        self.assertEqual(res.get("blocking_tasks"), ["Background command 1", "Sub-agent 1"])
        self.assertEqual(res.get("retry_after"), "background_tasks_end_and_owner_turn")
        self.assertFalse(self.of("elev"))
        self.assertFalse((self.d / "value").exists())
        with redirect_stderr(io.StringIO()) as out:
            self.assertEqual(elevate._secret_report(res, False), elevate.EXIT_CARD)
        self.assertIn("Host refused: background_nonowner_overlap", out.getvalue())
        self.assertIn("Background command 1", out.getvalue())
        self.assertNotIn("OTHER_OWNER_PRIVATE_TASK", json.dumps(res) + out.getvalue())
