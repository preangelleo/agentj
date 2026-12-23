"""The clock the Host's approval code reads, held by the test.

Fixtures give a card a very short life (0.06–1 s) so that timeouts are quick to test. On a busy computer the same life
also ran out while an owner who answers at once was still being served. Here the listed modules' `time` stands still, so
an answer can only be late when the test says so (`jump`). Deadlines, their lengths and every other check are the
product's own; a test about a real timeout does not use this."""
import contextlib
import time
from unittest import mock


class ApprovalClock:
    def __init__(self):
        self.mono, self.wall = time.monotonic(), time.time()

    def __getattr__(self, name):                  # strftime, sleep, …
        return getattr(time, name)

    def monotonic(self):
        return self.mono

    def time(self):
        return self.wall

    def jump(self, seconds):
        self.mono += seconds
        self.wall += seconds


@contextlib.contextmanager
def approval_clock(*more):
    """`more`: further modules that read the approval's deadline in this test."""
    from agentj import approval_review, list_approval, serve
    clock = ApprovalClock()
    with contextlib.ExitStack() as stack:
        for module in (approval_review, list_approval, serve, *more):
            stack.enter_context(mock.patch.object(module, "time", clock))
        yield clock
