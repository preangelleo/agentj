"""R-0113 re-review nits (APPROVE-WITH-NITS). N1: a `repeat` audit row with a non-integer ts is `bad`, not a TypeError; two
rows sharing one repeat id cannot merge in the `--verify` index to dodge the one-repeat-per-grant count. N2: a tool_use_id
longer than 128 characters gives no reuse (no truncated shared key). N3: phone restart and credential revocation drop the
same-call reuse book next to `_parked_ok`. Real Host + real list_approval; synthetic state, HOME, device and hosts only."""
import _hermetic  # noqa: F401
import contextlib
import inspect
import io
import json
import os
import types
import unittest
from unittest import mock

from agentj import approvals, cli, credential_revoke, phone_restart
import test_r0113_card_storm as storm
import test_r0113_same_call as same


class Nits(same.SameCallBase):
    async def reused(self):
        send = self.marked_owner_turn()
        await self.call(send, storm.CLOSE, 'toolu_A')
        await self.call(send, storm.CLOSE, 'toolu_A')
        rows = self.rows()
        return rows, {r['id']: r for r in rows}, self.repeats()[0]

    async def test_n1_string_ts_is_bad_not_an_error(self):
        rows, index, rep = await self.reused()
        for ts in (str(rep['ts']), None, 1.5):
            self.assertEqual('bad', approvals.check_record(self.st, {**rep, 'ts': ts}, index), ts)
        grant = index[rep['grant']]
        self.assertEqual('bad', approvals.check_record(self.st, rep, {**index, grant['id']: {**grant, 'ts': str(grant['ts'])}}))

    async def test_n1_duplicate_repeat_ids_are_bad_in_verify(self):
        rows, index, rep = await self.reused()
        self.st.append_private(self.st.approvals_path, json.dumps(rep))        # a forged copy with the same id
        out = io.StringIO()
        with mock.patch.dict(os.environ, {'AGENTJ_STATE_DIR': str(self.st.root)}), contextlib.redirect_stdout(out), \
                contextlib.suppress(SystemExit):
            cli.cmd_approvals(types.SimpleNamespace(last=0, verify=True, json=True, card=None, interruptions=False))
        verdicts = [json.loads(x).get('verify') for x in out.getvalue().splitlines() if '"repeat"' in x]
        self.assertEqual(['bad', 'bad'], verdicts)
        signed = [json.loads(x).get('verify') for x in out.getvalue().splitlines() if '"reason": "device"' in x]
        self.assertTrue(signed and all(v in ('ok', 'ok_removed') for v in signed), signed)

    async def test_n2_long_tool_use_id_never_reuses(self):
        send = self.marked_owner_turn()
        long_id = 'toolu_' + 'x' * 200
        self.assertEqual(1, (await self.call(send, storm.CLOSE, long_id))[0])
        self.assertEqual(1, (await self.call(send, storm.CLOSE, long_id[:128] + 'y' * 60))[0])
        self.assertEqual(1, (await self.call(send, storm.CLOSE, long_id))[0])
        self.assertEqual([], self.repeats())


class N3(unittest.TestCase):
    def test_restart_and_revoke_drop_the_reuse_book(self):
        for fn in (phone_restart._reopen, credential_revoke.Revocations.apply):
            src = inspect.getsource(fn)
            self.assertIn('_parked_ok', src, fn.__name__)
            self.assertRegex(src, r"pop\(\s*'_approval_repeat'\s*,\s*None\s*\)", fn.__name__)


if __name__ == '__main__':
    unittest.main()
