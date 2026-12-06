"""0311 test support: the main-Agent isolation choice of a fixture host, written the way the host keeps it.

A new primary install is off (chairman 2026-11-30). A test whose subject is the fence, or something that only exists
inside it (failover of the main conversation, the web terminal's kept password, fenced tasks …), says so:
`isolation_on(st)` gives the fixture what a host has that kept isolation on over the upgrade — the trusted choice
record, not strict (a fence that cannot start still offers the one-launch card). Call it before the Host is built.
"""
import json

from agentj import isolation
from agentj.state import _write_private


def isolation_on(st, value=True, *, strict=False):
    path = isolation.choice_path(st)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    _write_private(path, json.dumps(isolation.record(value, strict=strict)).encode())
    return st
