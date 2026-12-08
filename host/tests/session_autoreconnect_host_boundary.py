"""Independent Host/PTY process fixture. Its JSON frames feed the paired browser test."""
import _hermetic
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from unittest.mock import AsyncMock, patch

from agentj import shared, shared_pty
from agentj.names import ctl_call
from agentj.serve import Host
from agentj.state import State

SID = '11111111-1111-1111-1111-111111111111'
OTHER = '22222222-2222-2222-2222-222222222222'
NATIVE = """
import json, os, pathlib, socket, sys, time
root = pathlib.Path(sys.argv[1])
peer = socket.socket(socket.AF_UNIX)
peer.bind(str(root / 'native.sock'))
peer.listen(10)
row = dict(pid=os.getpid(), cwd=str(root), sessionId=sys.argv[2], kind='interactive',
           messagingSocketPath=str(root/'native.sock'), status=sys.argv[3], startedAt=int(time.time()*1000))
registry = pathlib.Path(os.environ['CLAUDE_CONFIG_DIR'])/'sessions'
registry.mkdir(parents=True, exist_ok=True)
(registry/'native.json').write_text(json.dumps(row))
while True:
    conn, _ = peer.accept()
    conn.close()
"""

async def stage(root, phase, native_status):
    os.environ["CLAUDE_CONFIG_DIR"] = str(root / 'claude')
    st = State(root)
    if phase == 'start':
        st.init(relay='ws://127.0.0.1:1', web='http://127.0.0.1:1')
        st.set_agent_session('claude', SID)
        st.set_agent_session('claude' + shared.OWN_NATIVE, SID)
        transcript = shared.claude_transcript(str(root), SID)
        transcript.parent.mkdir(parents=True)
        transcript.touch()
    st.sock_path.unlink(missing_ok=True)
    host = Host(st, read_stdin=False)
    a = shared.SharedClaudeAgent(host, {'dir':str(root), 'kind':'claude', 'session_mode':'shared',
                                       'shared_session_id':SID, 'high_risk_warnings':False})
    host.agent = a
    a.loop = asyncio.get_running_loop()  # prepare_channel is stubbed below
    server = await asyncio.start_unix_server(host.on_ctl, path=str(st.sock_path))
    async with server:
        if phase == 'start':
            native, fd = await shared_pty.start(root,[sys.executable,'-c',NATIVE,str(root),SID,native_status],
                                                cwd=root,env=os.environ.copy())
            a.native = native
            os.close(fd)
            for _ in range(100):
                if shared.claude_sessions(str(root), SID, True):
                    break
                await asyncio.sleep(.02)
        if phase in ('duplicate', 'changed'):
            registry = root / 'claude/sessions'
            entry = registry / 'native.json'
            row = json.loads(entry.read_text())
            if phase == 'duplicate':
                (registry/'duplicate.json').write_text(json.dumps(row))
            else:
                (registry / "duplicate.json").unlink()
                entry.write_text(json.dumps({**row, 'sessionId': OTHER}))
            a._attach_wait_since = time.monotonic() - 4
        with patch.object(a, 'prepare_channel', new=AsyncMock()), patch.object(a, 'refresh_models', new=AsyncMock()):
            attached = await a.attach(allow_start=False)
        msg = host._status_msg()
        maintenance = await asyncio.to_thread(ctl_call, st, {'cmd':'upgrade_ready','purpose':'maintenance'})
        session = a.session or {}
        print(json.dumps({'phase':phase,'host_pid':os.getpid(),'attached':attached,'pid':session.get('pid'),
                          'sid':session.get('sessionId'),'pty_pid':a.native.pid if a.native else None,
                          'status':msg['s'], 'session_help':msg['session_help'],'maintenance_ready':maintenance['ready'],
                          'live_ids':[r['sessionId'] for r in shared.claude_sessions(str(root), owner_only=True)]}),flush=True)
        if phase == 'resume':
            auth = host.auth_rescue
            auth.state['claude'] = {'cls':'login'}
            auth.invalid_health = False
            auth.checking = False
            assert host._status_msg()['session_help'] == 'credentials_invalid'
        os._exit(0)

def parent():
    failures = []
    for mode in ('idle','working'):
        with tempfile.TemporaryDirectory(prefix='a-',dir='/tmp') as temp:
            root=Path(temp)
            def run(phase):
                out=subprocess.check_output([sys.executable,__file__,phase,str(root),mode],text=True,timeout=12)
                frame = json.loads(next(line for line in out.splitlines() if line.startswith('{')))
                print(json.dumps(frame), flush=True)
                return frame
            try:
                old = run('start')
                fresh = run('resume')
                assert fresh['host_pid'] != old['host_pid']
                assert old['pid'] == fresh['pid'] == fresh['pty_pid']
                assert old['sid'] == fresh['sid'] == SID
                assert fresh['attached'] and fresh['status'] == mode and fresh['session_help'] is False
                assert fresh['maintenance_ready'] == (mode == 'idle')
                print(f'PASS {mode}: new Host PID, same session and Claude PID, quiet attach, maintenance gate and login reason')
                if mode == 'idle':
                    duplicate = run('duplicate')
                    assert set(duplicate['live_ids']) == {SID}
                    if (not duplicate['attached'] or duplicate['session_help'] is not False
                            or duplicate['status'] != 'idle' or duplicate['pid'] != old['pid']
                            or duplicate['sid'] != SID or duplicate['pty_pid'] != old['pid']
                            or duplicate['live_ids'] != [SID]):
                        failures.append('Duplicate registry rows for one live PID and the same SID incorrectly produced session_changed')
                    changed = run('changed')
                    assert changed['session_help'] == 'session_changed'
                    print('PASS replacement session ID produces session_changed')
            finally:
                shared_pty.shutdown(root)
    for failure in failures:
        print('FAIL ' + failure, flush=True)
    raise SystemExit(bool(failures))

if len(sys.argv) > 1:
    asyncio.run(stage(Path(sys.argv[2]),sys.argv[1],sys.argv[3]))
else:
    parent()
