"""vr-cloud-small-pack2-1223 #6: Claude Code has stored the MCP login, then the card's receipt breaks.

The main sign-in already says 「新登录已保存」 there (test_vr_auth_rescue_hang_1222, `at="receipt"`); the MCP route said the
sign-in had failed. Before anything is stored the same error stays a failure.
"""
import _hermetic  # noqa: F401
import asyncio
from types import SimpleNamespace
import unittest

import test_0312_mcp_auth_hosted as t0312
from agentj import auth_rescue as ar


class Receipt(t0312.McpBase):
    notice_page, wait_stage = t0312.Phone.notice_page, t0312.Phone.wait_stage

    async def run_with(self, pasted):
        page = await self.notice_page()

        async def secret(card):
            if pasted:
                got = await asyncio.to_thread(card["sink"], bytearray(pasted.encode()))
                self.assertEqual(got["result"], "saved")
            raise OSError("no receipt")
        self.host.elevate = SimpleNamespace(request=secret)
        self.assertTrue((await self.request(**self.fields(page)))["ok"])
        await self.wait_stage("failed")
        self.assertFalse(self.rescue._busy())
        return self.rescue.view()["flow"]["why"]

    async def test_a_broken_receipt_after_the_login_was_stored(self):
        why = await self.run_with(t0312.REDIRECT)
        self.assertTrue((self.tmp / "cc" / f"mcp-oauth-{t0312.NAME}").is_file())
        self.assertEqual(why, ar.WHY["zh"]["verify_error"])
        self.assertIn("新登录已保存", why)
        self.assertIn('"partial"', self.st.log_path.read_text())

    async def test_the_same_error_before_that_is_a_failure(self):
        why = await self.run_with(None)
        self.assertFalse((self.tmp / "cc" / f"mcp-oauth-{t0312.NAME}").exists())
        self.assertEqual(why, ar.WHY["zh"]["internal"])


if __name__ == "__main__":
    unittest.main()
