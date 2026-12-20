"""vr-safety-adjudicate-1219. Exercise the actual pre-tool hooks. No command runs."""
import _hermetic  # noqa: F401,I001
import asyncio
import contextlib
import io
import json
import unittest
from unittest import mock

import test_p541_material as p541
from _p541_device import finish_phone_touch
from agentj import approvals, danger, shared_hook, shared_risk, uv_list
from test_p513b_summary import outbound_card

CHARGE = "stripe charges create --amount 5"
FORCE = "git push --force origin main"
WRAPPED = ("systemd-run --user --collect --unit=u2 agentj busy run -- " + FORCE,
           "systemd-run --user --scope -p Nice=5 --setenv A=b --unit u1 agentj busy run -- " + FORCE)
OPAQUE = "nohup " * 20 + "ls"
CREDENTIAL = "cat ~/coding/.env"


def event(command):
    return {"hook_event_name": "PreToolUse", "session_id": "material-session", "tool_name": "Bash",
            "tool_input": {"command": command}}


class NativeBoundary(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await p541.Material.asyncSetUp(self)
        self.addAsyncCleanup(finish_phone_touch, self.host)

    async def test_shared_claude_requires_fresh_uv_before_native_permission(self):
        ids = set()
        for command, response in ((WRAPPED[0], "missing"), (WRAPPED[1], "reject"), (FORCE, "approve")):
            with self.subTest(response=response):
                self.sent.clear()
                task = asyncio.create_task(self.agent.hook_event(event(command)))
                try:
                    card = await outbound_card(self, self.host, self.sent, task)
                    self.assertNotIn(card["id"], ids)
                    ids.add(card["id"])
                    self.assertTrue(card["passkey_required"])
                    self.assertEqual(card["envelope"]["input_sha256"], approvals.input_digest({"command": command}))
                    answer = self.phone.answer(card, response != "reject")
                    if response == "missing":
                        answer.pop("fa")
                    await self.host._app(self.session, answer)
                    result = await asyncio.wait_for(task, 2)
                    if response == "approve":
                        self.assertEqual(result, {})  # never override the harness with an allow
                    else:
                        self.assertEqual(result["hookSpecificOutput"]["permissionDecision"], "deny")
                    self.assertNotIn(card["id"], self.host.asks)
                    rows = [r for r in approvals.read_log(self.st) if r.get("id") == card["id"]]
                    self.assertEqual(len(rows), 1)
                    self.assertEqual(rows[0]["decision"], "allow" if response == "approve" else "deny")
                finally:
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)

    async def test_different_native_call_after_uv_retains_independent_veto(self):
        # Never turn preflight UV into an answer to the native permission prompt.
        seen = []
        for name, approve in (("PreToolUse", True), ("PermissionRequest", False)):
            self.sent.clear()
            request = dict(event(FORCE), hook_event_name=name, tool_use_id="separate-" + name)
            task = asyncio.create_task(self.agent.hook_event(request))
            try:
                card = await outbound_card(self, self.host, self.sent, task)
                self.assertTrue(card["passkey_required"])
                self.assertNotIn(card["id"], seen)
                seen.append(card["id"])
                await self.host._app(self.session, self.phone.answer(card, approve))
                result = await asyncio.wait_for(task, 2)
                if approve:
                    self.assertEqual(result, {})
                else:
                    self.assertEqual(result["hookSpecificOutput"]["decision"]["behavior"], "deny")
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        rows = [r for r in approvals.read_log(self.st) if r.get("id") in seen]
        self.assertEqual([r["decision"] for r in rows], ["allow", "deny"])

    async def test_session_change_rejects_late_preflight(self):
        async def changed(*args, **kwargs):
            ctx = kwargs["_native_context"]
            self.assertEqual(ctx.turn[1], "material-session")
            self.assertEqual((ctx.process.pid, ctx.process.start), self.agent._generation())
            self.assertTrue(ctx.live(self.host))
            self.agent.session = dict(self.agent.session, sessionId="another-session")
            self.assertFalse(ctx.live(self.host))
            return {"behavior": "allow"}
        with mock.patch.object(self.host, "ask", side_effect=changed):
            result = await self.agent.hook_event(event(FORCE))
        self.assertEqual(result["hookSpecificOutput"]["permissionDecision"], "deny")

    async def test_real_waiter_rejects_changed_process_generation(self):
        task = asyncio.create_task(self.agent.hook_event(event(FORCE)))
        try:
            card = await outbound_card(self, self.host, self.sent, task)
            signed = self.phone.answer(card, True)
            self.agent.session["procStart"] = "replacement"
            await self.host._app(self.session, signed)
            result = await asyncio.wait_for(task, 2)
            self.assertEqual(result["hookSpecificOutput"]["permissionDecision"], "deny")
            self.assertNotIn(card["id"], self.host.asks)
            rows = [r for r in approvals.read_log(self.st) if r.get("id") == card["id"]]
            self.assertEqual([(r["decision"], r["reason"]) for r in rows], [("deny", "authority_changed")])
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def test_resume_digest_is_process_bound(self):
        contexts = []
        for start in (101, 101, 102, None, None):
            self.agent.session["procStart"] = start
            self.sent.clear()
            task = asyncio.create_task(self.agent.hook_event(event(FORCE)))
            try:
                card = await outbound_card(self, self.host, self.sent, task)
                contexts.append(self.host.asks[card["id"]].list_resume_context)
                await self.host._app(self.session, self.phone.answer(card, False))
                result = await asyncio.wait_for(task, 2)
                self.assertEqual(result["hookSpecificOutput"]["permissionDecision"], "deny")
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        self.assertEqual(contexts[0], contexts[1])
        self.assertEqual(len(set(contexts)), 4)

    async def test_unresolved_execution_cannot_fall_through_native_guards(self):
        self.assertTrue(danger.unresolved_execution("Bash", event(OPAQUE)["tool_input"]))
        for guard in (self.agent, shared_risk.NativePathGuard(self.agent)):
            with self.subTest(guard=type(guard).__name__):
                out = await guard.hook_event(event(OPAQUE))
                self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertFalse(await shared_risk.RiskGuard(self.agent).check("Bash", event(OPAQUE)["tool_input"]))
        self.assertEqual(self.host.asks, {})
        self.assertFalse([o for _, o in self.sent if o["t"] == "ask"])

    async def test_different_session_child_cannot_borrow_main_owner(self):
        for command in WRAPPED:
            result = await self.agent.hook_event(dict(event(command), session_id="child", _agentj_child=True))
            self.assertEqual(result["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertEqual(await self.agent.hook_event(dict(event("ls"), session_id="child", _agentj_child=True)), {})
        self.assertFalse([o for _, o in self.sent if o["t"] == "ask"])

    async def test_plain_and_direct_credential_read(self):
        self.assertEqual(await self.agent.hook_event(event("ls")), {})
        out = await self.agent.hook_event(event(CREDENTIAL))
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertIn(uv_list.CREDENTIAL_READ_REASON, out["hookSpecificOutput"]["permissionDecisionReason"])
        self.assertFalse([o for _, o in self.sent if o["t"] == "ask"])


    async def test_native_credential_directory_alias(self):
        from pathlib import Path
        from agentj import approval_offlist
        work = Path(self.agent.cfg["dir"])
        target = work / ".ssh" / "config"
        target.parent.mkdir()
        target.write_text("synthetic")
        alias = work / "alias"
        alias.symlink_to(target)
        plain = work / "ordinary"
        plain.write_text("ordinary")
        self.assertEqual(await self.agent.hook_event(event("cat ordinary")), {})
        for name in ("alias", str(alias), ".ssh/config"):
            request = event("cat " + name)
            self.assertEqual(approval_offlist.sensitive(self.host, "Bash", request["tool_input"], str(work)),
                             "credential")
            out = await self.agent.hook_event(request)
            self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertFalse(self.host.asks)

    async def test_charge_requires_uv(self):
        self.assertEqual(uv_list.fingerprint_command("Bash", event(CHARGE)["tool_input"]), "stripe charges create")
        task = asyncio.create_task(self.agent.hook_event(event(CHARGE)))
        try:
            card = await outbound_card(self, self.host, self.sent, task)
            self.assertTrue(card["passkey_required"])
            await self.host._app(self.session, self.phone.answer(card, False))
            result = await asyncio.wait_for(task, 2)
            self.assertEqual(result["hookSpecificOutput"]["permissionDecision"], "deny")
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def test_approved_off_list_actions_remain_native(self):
        # DECISION-vr-safety-adjudicate-1219 §2: keep off-list native decisions.
        with mock.patch.object(self.host, "ask", side_effect=AssertionError("off-list card")) as ask:
            for command in ("ls", "git status", "git push origin main", "sudo ls"):
                with self.subTest(command=command):
                    self.assertIsNone(uv_list.fingerprint_command("Bash", event(command)["tool_input"]))
                    self.assertEqual(await self.agent.hook_event(event(command)), {})
                    self.assertIsNone(shared_hook.fallback("PreToolUse", "claude", event(command), True))
            ask.assert_not_called()
        self.assertFalse([o for _, o in self.sent if o["t"] == "ask"])

    def test_claude_offline_cannot_grant_fingerprint(self):
        for command in (*WRAPPED, FORCE, CHARGE):
            with self.subTest(command=command):
                result = shared_hook.fallback("PreToolUse", "claude", event(command), True)
                self.assertEqual(result["permissionDecision"], "deny")
        self.assertIsNone(shared_hook.fallback("PreToolUse", "codex", event(FORCE), True))

    async def test_non_uv_host_allow_cannot_release_a_fingerprint(self):
        from agentj import approval_offlist
        from test_p0308_fingerprint_scope import TASK
        with mock.patch.object(approval_offlist, 'source', return_value=TASK):
            result = await self.agent.hook_event(event(FORCE))
        self.assertEqual(result['hookSpecificOutput']['permissionDecision'], 'deny')
        self.assertFalse(self.host.asks)
        self.assertFalse([o for _, o in self.sent if o["t"] == "ask"])
        with mock.patch.object(self.host, 'ask', return_value={'behavior':'allow'}):
            result = await self.agent.hook_event(event(CHARGE))
        self.assertEqual(result['hookSpecificOutput']['permissionDecision'], 'deny')

    async def test_revocation_after_verified_wrapper_before_return(self):
        from agentj import peer_origin
        async def after_approval(host, command):
            self.assertEqual(command, WRAPPED[0])
            host.stopping.set()
        with mock.patch.object(peer_origin, 'harness_note', side_effect=after_approval) as note:
            task = asyncio.create_task(self.agent.hook_event(event(WRAPPED[0])))
            try:
                card = await outbound_card(self, self.host, self.sent, task)
                self.assertTrue(card['passkey_required'])
                await self.host._app(self.session, self.phone.answer(card, True))
                result = await asyncio.wait_for(task, 2)
                note.assert_awaited_once()
                self.assertEqual(result['hookSpecificOutput']['permissionDecision'], 'deny')
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    async def test_missing_session_and_unrelated_session(self):
        self.assertEqual(await self.agent.hook_event(dict(event(FORCE), session_id='unrelated')), {})
        self.agent.cfg['shared_session_id'] = self.agent.session['sessionId']
        self.agent.session = None
        self.assertEqual(await self.agent.hook_event(event('ls')), {})
        result = await self.agent.hook_event(event(FORCE))
        self.assertEqual(result['hookSpecificOutput']['permissionDecision'], 'deny')
        self.assertFalse(self.host.asks)

    async def test_host_only_fingerprint_relative_to_event_directory(self):
        from agentj import preferences
        root = self.st.root
        work = root.parent / 'alternate'
        work.mkdir()
        prefs = {'api_keys': {'extra_env_files': [str(work / 'service.conf')]}}
        self.host.preferences = prefs
        req = dict(event(''), cwd=str(work), tool_name='Write',
                   tool_input={'file_path':'service.conf', 'content':'sample'})
        self.assertTrue(uv_list.fingerprint_command('Write', req['tool_input'], host=self.host, cwd=str(work)))
        with mock.patch.object(preferences, 'read', return_value=('', prefs)):
            blocked = shared_hook.fallback('PreToolUse', 'claude', req, True, root=root)
        self.assertEqual(blocked['permissionDecision'], 'deny')
        with mock.patch.object(self.host, 'ask', return_value={'behavior':'deny'}) as ask:
            result = await self.agent.hook_event(req)
        ask.assert_awaited_once()
        self.assertEqual(ask.await_args.kwargs['_native_context'].cwd, str(work.resolve()))
        self.assertEqual(result['hookSpecificOutput']['permissionDecision'], 'deny')
        self.assertFalse((work / 'service.conf').exists())

    def test_offline_instance_selection_and_broken_preferences(self):
        import json
        import os
        from agentj import instance, service, shared_tts
        home = self.st.root.parent / 'desktop'
        with mock.patch.dict(os.environ, {'HOME': str(home), 'XDG_CONFIG_HOME': str(home / '.config'),
                                          'AGENTJ_INSTANCE': '1'}):
            root = instance.state_root(2)
            config = instance.prefs_dir(2) / 'config.json5'
            config.parent.mkdir(parents=True)
            dest = str(home / 'service.conf')
            config.write_text(json.dumps({'version': 1, 'api_keys': {'extra_env_files': [dest]}}))
            def offline(request):
                return shared_hook.fallback('PreToolUse', 'claude', request, True, root=root)
            request = dict(event(''), tool_name='Write', tool_input={'file_path':dest, 'content':'sample'})
            self.assertEqual(offline(request)['permissionDecision'], 'deny')
            self.assertIsNone(offline(event('ls')))
            for path in (instance.prefs_dir(2) / shared_tts.CREDENTIAL_BASENAME,
                         service.env_file(instance.service_name(2))):
                overwrite = dict(request, tool_input={'file_path': str(path), 'content': 'sample'})
                self.assertEqual(offline(overwrite)['permissionDecision'], 'deny')
            config.write_text('{')
            self.assertIsNone(offline(event('ls')))
            self.assertIsNone(offline(event('git status')))
            self.assertIsNone(offline(event('mkdir -p ./sample')))
            self.assertEqual(offline(event('shred ' + dest))['permissionDecision'], 'deny')
            self.assertEqual(offline(request)['permissionDecision'], 'deny')
            self.assertEqual(offline(event(FORCE))['permissionDecision'], 'deny')

    async def test_proof_does_not_survive_disconnect_or_device_removal(self):
        from agentj import peer_origin
        for mode in ('disconnect', 'remove'):
            with self.subTest(mode=mode):
                self.sent.clear()
                gone = asyncio.get_running_loop().create_future()
                async def withdraw(host, command):
                    if mode == 'disconnect':
                        gone.set_result(None)
                    else:
                        self.assertTrue(self.st.remove_device(self.phone.did))
                with mock.patch.object(peer_origin, 'harness_note', side_effect=withdraw) as note:
                    task = asyncio.create_task(self.agent.hook_event(dict(event(FORCE), _agentj_gone=gone)))
                    try:
                        card = await outbound_card(self, self.host, self.sent, task)
                        await self.host._app(self.session, self.phone.answer(card, True))
                        result = await asyncio.wait_for(task, 2)
                        note.assert_awaited_once()
                        self.assertEqual(result['hookSpecificOutput']['permissionDecision'], 'deny')
                    finally:
                        task.cancel()
                        await asyncio.gather(task, return_exceptions=True)

    async def test_rejected_authentication_never_opens_fingerprint(self):
        import json
        channel = shared_hook.Channel(self.agent, self.st.root / 'shared-claude.sock')
        for command in (FORCE, 'ls'):
            reader = asyncio.StreamReader()
            reader.feed_data(json.dumps(event(command)).encode() + b'\n')
            reader.feed_eof()
            writer = mock.Mock()
            writer.drain = mock.AsyncMock()
            writer.wait_closed = mock.AsyncMock()
            with mock.patch.object(shared_hook, 'peer_pid', return_value=(None, None)):
                await channel.receive(reader, writer)
            response = json.loads(writer.write.call_args.args[0])
            if command == FORCE:
                self.assertEqual(response['hookSpecificOutput']['permissionDecision'], 'deny')
            else:
                self.assertEqual(response, {})
        self.assertFalse(self.host.asks)


class LocalHook(unittest.TestCase):
    def test_shared_offline(self):
        for command in (*WRAPPED, FORCE, OPAQUE, CREDENTIAL):
            with self.subTest(command=command):
                result = shared_hook.fallback("PreToolUse", "claude", event(command), True)
                self.assertEqual(result["permissionDecision"], "deny")
        self.assertIsNone(shared_hook.fallback("PreToolUse", "claude", event("ls"), True))

    def test_independent_claude(self):
        for command, expected in ((CREDENTIAL, "deny"), (OPAQUE, "deny"), (WRAPPED[1], "ask"), ("ls", None)):
            with self.subTest(command=command):
                with mock.patch("sys.stdin", io.StringIO(json.dumps(event(command)))), contextlib.redirect_stdout(io.StringIO()) as out:
                    self.assertEqual(danger.hook_main([danger.encode_extra([]), "policy-only", "harness"]), 0)
                result = json.loads(out.getvalue() or "{}").get("hookSpecificOutput", {})
                self.assertEqual(result.get("permissionDecision"), expected)
                if command == CREDENTIAL:
                    self.assertIn(uv_list.CREDENTIAL_READ_REASON, result["permissionDecisionReason"])
