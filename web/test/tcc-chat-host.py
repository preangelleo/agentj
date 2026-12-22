"""Capture the paired handset's actual history pushes, before and after macOS unblocks."""
import asyncio
import json
from copy import deepcopy

from test_vr_tcc_intake_1221 import MacIntake


async def capture():
    case = MacIntake()
    try:
        case.setUp()
        entered, release = case.block(case.work)
        try:
            await case.h._queue_relay_frame(case.phones[0].frame(dict(t="wf_list", r="list")))
            await case.until(entered.is_set)
            await case.until(lambda: len(case.hints()) == 2)
            # Repeated timer ticks during the same wait must not add another notice.
            await asyncio.sleep(.15)
            case.assertFalse(release.is_set())
            case.assertEqual(sorted(cid for cid, _ in case.hints()), [1, 2])
            frames = [deepcopy(m) for cid, m in case.sent if cid == 1 and m["t"] == "hist_turn"]
            case.assertEqual(len(frames), 1)
            case.sent.clear()
        finally:
            release.set()
            await case.until(lambda: not getattr(case.h, "_folder_pending", {}))
        await case.until(lambda: not case.h._history_delivery.scheduled)
        frames.extend(m for cid, m in case.sent if cid == 1 and m["t"] == "hist_turn")
        case.assertLessEqual(len(frames), 2)  # pre-fix hosts never dismissed the notice
        print(json.dumps(frames))
    finally:
        case.doCleanups()


asyncio.run(capture())
