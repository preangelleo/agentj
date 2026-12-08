"""Private Claude and Host setup for the real systemd/Chromium regression."""
import json
import os
import socket
import sys
import time
from pathlib import Path

SID = "11111111-1111-4111-8111-111111111111"
ROOT = Path(os.environ["AGENTJ_RESTART_TEST_ROOT"])


def record(path, **row):
    with (ROOT / path).open("a") as stream:
        stream.write(json.dumps(row) + "\n")


def setup():
    from agentj import preferences, session_choice, shared
    from agentj.state import State

    st = State(ROOT / "state")
    st.set_agent_config("claude", str(ROOT / "work"), record_root=False)
    _, prefs = preferences.read()
    prefs.setdefault("agent", {}).update(session_mode="shared", shared_session_id=SID)
    st.write_private(preferences.path(), json.dumps(prefs).encode())
    session_choice.record(st, "shared")
    st.set_agent_session("claude", SID)
    transcript = shared.claude_transcript(str(ROOT / "work"), SID)
    transcript.parent.mkdir(parents=True, exist_ok=True)
    transcript.touch()
    os.utime(transcript, (1, 1))


def native(args):
    if "--version" in args:
        print("2.1.200 (Claude Code)")
        return
    assert "--resume" in args and args[args.index("--resume") + 1] == SID and os.isatty(0)
    from agentj import shared, shared_hook

    pid = os.getpid()
    start = Path("/proc/self/stat").read_text().rsplit(")", 1)[1].split()[19]
    address = ROOT / f"c-{pid}.sock"
    directory = Path(os.environ["CLAUDE_CONFIG_DIR"]) / "sessions"
    directory.mkdir(parents=True, exist_ok=True)
    registry = directory / f"{pid}.json"
    row = dict(pid=pid, procStart=start, cwd=str(ROOT / "work"), sessionId=SID, kind="interactive",
               entrypoint="cli", version="2.1.200", messagingSocketPath=str(address), status="idle",
               startedAt=int(time.time() * 1000))
    if (ROOT / "native.jsonl").exists():
        delay_ms = int(os.environ.get("AJ_RESTART_NATIVE_DELAY_MS", "0"))
        assert 0 <= delay_ms <= 20_000
        time.sleep(delay_ms / 1000)
    with socket.socket(socket.AF_UNIX) as listener:
        listener.bind(str(address))
        listener.listen()
        listener.settimeout(.12)
        shared.claude_transcript(row["cwd"], SID).touch()
        registry.write_text(json.dumps(row))
        record("native.jsonl", pid=pid, start=start, session=SID)
        last_hook = ""
        while not (ROOT / "exit-native").exists():
            try:
                peer, _ = listener.accept()
                peer.close()
            except TimeoutError:
                pass
            hook_file = ROOT / "hook-request"
            request = hook_file.read_text() if hook_file.exists() else ""
            if request and request != last_hook:
                try:
                    token = shared_hook.token_path(ROOT / "state", pid).read_text().strip()
                    shared_hook._exchange(str(ROOT / "state/shared-claude.sock"), {
                        "hook_event_name": "UserPromptSubmit", "session_id": SID, "cwd": row["cwd"],
                        "prompt": "Session restart regression", "agentj_token": token,
                    }, 3)
                except OSError:
                    continue
                last_hook = request
                record("hook.jsonl", pid=pid, request=request)


def cutover():
    from datetime import datetime
    from local_install import Backend

    service = os.environ["AGENTJ_SERVICE_NAME"]
    assert service == "agentj-restart-" + ROOT.name.split("-")[-1]
    state = ROOT / "state"
    # Exercise the installed-client migration in the supported explicit night window,
    # since the legacy Host cannot see this already paired browser's draft activity.
    now = datetime.now()
    (state / f"night-report-{now.date()}.md").write_text(f"GOOD NIGHT {now:%Y-%m-%d %H:%M}\n")
    Backend(service=service + ".service", state=state).restart(gray=True, gray_cutover=True)


def serve():
    from types import SimpleNamespace
    from agentj import cli, google, state_paths
    from agentj.serve import Host
    from agentj.state import State

    state_paths.account_home = lambda: str(ROOT / "home")
    google.ensure_background = lambda *args, **kwargs: None
    if os.environ.get('AJ_RESTART_CHECK_ACTIVITY') == '1':
        from agentj import restart_gate
        restart_gate.GRAY_IDLE = 12  # real timer/service; shorten only the isolated activity lease
        restart_gate.gray_night = lambda state, now: False
        selected = ROOT / 'gray-fixture/selected'
        if selected.exists():
            payload = Path(selected.read_text()) / 'agentj/payload-test.py'
            record('gray-started.jsonl', pid=os.getpid(), payload=payload.read_text().strip())
    cli._serve_main(SimpleNamespace(events="quiet", no_stdin=True), State(ROOT / "state"), Host)


if sys.argv[1] == "native":
    native(sys.argv[2:])
else:
    {"setup": setup, "serve": serve, "cutover": cutover}[sys.argv[1]]()
