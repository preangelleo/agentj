"""Ticket st_OASFAk (0.31.18): when the old-host bridge refuses, host.log names the closed check that failed.

End to end with the real ship/v0.31.3 scheduler + updater against this tree's recovery worker (driver of
test_4ptr_legacy_upgrade_e2e). The refusal itself is unchanged; only one fixed-code line per check is added."""
import unittest

import test_4ptr_legacy_upgrade_e2e as e2e


class _Run(e2e.LegacyUpgrader):
    pass


for _name in [n for n in dir(e2e.LegacyUpgrader) if n.startswith("test_")]:
    setattr(_Run, _name, None)


@unittest.skipUnless(e2e._have(e2e.OLD_0313) and e2e._have(e2e.OLD_03055), "ship tags not available (exported tree)")
class RefusalReasons(_Run):
    def test_refusals_name_the_closed_check(self):
        board = e2e.BOARD_ONLY
        for kw, serve, code in (({"local_hour": 14}, board, "window"),
                                ({"local_hour": 0, "phone_touch_in_worker": True}, board, "phone"),
                                ({"local_hour": 0}, {**board, "impact": [{"k": "bg", "n": 1}]}, "impact"),
                                ({"local_hour": 0}, {**board, "tasks": 0}, "board_empty"),
                                ({"local_hour": 0}, {**board, "generic": False}, "generic_busy")):
            with self.subTest(code=code):
                out = self.upgrade(e2e.OLD_0313, serve, **kw)
                self.assertRefused(out)
                refused = [g for g in out["gate"] if g.get("status") == "not_bridged"]
                self.assertIn(code, [g["reason"] for g in refused], out["gate"])
                for g in refused:
                    self.assertLessEqual(set(g), {"ts", "ev", "status", "reason"}, g)

    def test_customer_case_still_bridges_without_a_refusal_line(self):
        out = self.upgrade(e2e.OLD_0313, e2e.BOARD_ONLY, local_hour=0)
        self.assertUpgraded(out)
        self.assertEqual([g["status"] for g in out["gate"]], ["bridged"], out["gate"])


del _Run
