"""0.31.2 (test_0312_unknown_source_secret_card): a Claude / OpenCode rescue (auth_rescue.CARD_KINDS) opens its secret card
only for the paired remote that started it; without one it opens nothing. The fake-host flow tests (P258 / P288 / P462 /
#427 accounts) therefore start those rescues from this stand-in remote. Only the Settings-binding seam is stubbed here; the
real list_approval.SettingsContext on a real Host is exercised by test_0312_unknown_source_secret_card and test_0300_avon."""
from types import SimpleNamespace
from unittest import mock


class _Context:
    """What auth_rescue reads of a SettingsContext: live for the whole test, one fixed binding."""
    until = float("inf")
    binding = "fixture-binding"

    def current(self, host):
        return self.binding

    def live(self, host):
        return True

    def discard(self):
        pass


def pair(test, host):
    """The one paired remote of a fake host; `test` owns the patch (cleanup). Never on a real Host / Elevator: the stub
    would hide the real Settings binding (security review N4)."""
    from agentj.elevate import Elevator
    if isinstance(getattr(host, "elevate", None), Elevator) or any(
            c.__module__ == "agentj.serve" and c.__name__ == "Host" for c in type(host).__mro__):
        raise AssertionError("_rescue_phone.pair is for fake hosts only; use a real phone + SettingsContext on a real Host")
    remote = SimpleNamespace(device="fixture-phone", cid=1, pub=b"\x01" * 32)
    host._paired_live = lambda s: s is remote
    p = mock.patch("agentj.list_approval.SettingsContext.capture", lambda *_a, **_k: _Context())
    p.start()
    test.addCleanup(p.stop)
    return remote
