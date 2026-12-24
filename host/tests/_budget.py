"""P293 (2026-10-14, Leo): package-size budgets are an internal growth guard, not a red line.

measured ≤ ceiling          → PASS (the margin is still recorded)
ceiling < measured ≤ +10 %  → WARN: the test passes, prints `BUDGET-SOFT …` and records it; the ticket writes ONE ADR line
                              (agentjarvis/ARCHITECTURE.md, `budget-soft: <label>` + reason) — never drop a feature or stop for it
measured > +10 %            → FAIL, as before (Jarvis decides)

Only byte budgets go through here (test_l3 WheelInstall.test_wheel_contents). Red lines stay hard elsewhere: identity
INLINE_MAX / HOOK_MAX (test_p159_reminder), security, credentials, permissions, data correctness.
$AJ_BUDGET_LEDGER (set by the release gate runner) receives one JSON line per budget so precheck can show the margins.
"""
from __future__ import annotations

import json
import os
import sys

SOFT = 0.10
MIN_CEILING = 4096          # smaller numbers in that test are counts, not byte budgets
# One named row may pass above its 10 % band only up to an exact byte cap Jarvis approved for one release.
# P0268_BUDGET_WAIVER (贾维斯 11-03 定，0.26.8 具名豁免，瘦身另单): combined measured 4,440,764 B on the 0.26.8 integration
# (0dac0b0b1 base 4,382,675 B, +10.0 %); cap = measured + 8 KiB. Remove this row in the slimming ticket.
# P0268_BUDGET_WAIVER (0.26.8a2 hotfix row, 贾维斯 11-04 定，瘦身另单): same named row, combined measured 4,480,053 B at 78c6fa0fb9 (Olares, test_l3 -k
# test_wheel_contents; 0.26.8a1 head 7d49d4339 4,441,609 B); new exact cap = measured + 8 KiB = 4,488,245 B.
# (0.26.8a2 row superseded on the same label by P0269_BUDGET_WAIVER below once both branches merged.)
# P0269_BUDGET_WAIVER (supersedes the 0.26.8 cap for the same row): 0.26.9 selfheal (#461 watchdog, #463 full PTY terminal,
# #462/#464 login rescue, #468 signed-task assist, #471 Codex steer) per 贾维斯 2026-11-04; slimming is a separate ticket.
# Combined measured 4,523,248 B on the merged selfheal-0269 tree ec144c4771 (wave-1 base d2020a1155 4,499,229 B);
# re-measured after merging hotfix-0268a2: 4,550,642 B at 0da33f33d9 (Olares, l0-budgets);
# cap = measured + 8 KiB (8,192 B) = 4,558,834 B.
# Re-measured after all lanes (0.26.9 selfheal #461 #462 #463 #464 #468 #471 #472 #473 #469 per 贾维斯 2026-11-04;
# slimming separate ticket): 4,572,169 B at d269abbdda (Olares, l0-budgets); cap = measured + 8 KiB = 4,580,361 B.
# Re-measured at release (0.26.9 selfheal #461 #462 #463 #464 #468 #471 #472 #473 #469 + #476 #477 + paid #475/#459/#478/#465/#466/
# #479/#480 + #482 per 贾维斯 2026-11-04; slimming separate ticket): the 0.26.9 freeze wheel (version 0.26.9, on 0164eeb023) is
# 4,587,732 B (combined = wheel bytes, hatchling reproducible); cap = measured + 8 KiB = 4,595,924 B. Final tip after the four
# regression fixes (w3-policy rm card, approval_policy.py): 4,587,777 B → cap = measured + 8 KiB = 4,595,969 B.
# Remove this row in the slimming ticket.
# P0306_BUDGET_WAIVER (贾维斯 2026-11-10 追认，0.30.6 集成单): P170 mail row carries the 0.30.5 A4 signed mail-settings fix,
# Gmail auto-pin and servid_status (a6ff2dfaaa, 92503677f9): measured 43,151 B on release/0306-integrate 448637c8f4 (+17.05 %
# over 36,864); cap = measured + 1 KiB = 44,175 B. Remove in the slimming ticket.
# P0369_BUDGET_WAIVER (董事长经贾维斯 2026-11-22 批示，0.30.69 集成单转达):「P114/P155/core 三项豁免放行，今晚照常上线；另开减体积单排
# 下一版，core 本轮多出的约 1.4 万字节在那张单里减回去」。All three rows were already over the 10 % band on the 0.30.68 release
# source 065646d3d3 (same l0-budgets run, clean worktree): P114 60,300 / 49,152 (+22.7 %), P155 41,328 / 36,864 (+12.1 %),
# core 4,785,338 / 4,229,529 (+13.1 %). Measured on the 0.30.69 candidate 418d3a3c52: P114 and P155 unchanged, core 4,799,823 B
# (+14,485 B from the audit fix round). No ceiling is raised. Exact caps: P114 and P155 = measured + 1 KiB; core = measured +
# 8 KiB (version files and the release summary are rewritten at build). Remove these three rows in the slimming ticket.
# slim-1122 (2026-11-22 减体积单，第一轮): core measured 4,792,144 B on fix/slim-1122 (−7,767 B: serve.py S6 follow-up helpers,
# en.phone.xz re-encoded); core cap lowered to measured + 4 KiB = 4,796,240 B. P114 60,300 B and P155 41,328 B are unchanged,
# so their caps stay. No row is back inside its ceiling yet, so all three rows remain (ARCHITECTURE「slim-1122」lists what is left).
# 0.30.81 after compressing release history: P118 = 4,807,541 B. Retain 4,809,589 B (measured + 2 KiB).
# RULING-0381-core-budget-jarvis-20261128.md authorizes the exact fallback after one slimming pass.
# 0.30.83 automatic harness failover and stepwise execution measured 4,828,751 B on 6034c09b6f.
# Jarvis approved raising the P118 cap from 4,809,589 B to 4,845,135 B, with 16 KiB headroom.
# 0.30.85: the signed 0.30.84 core was 4,836,864 B; l0-budgets on 04d82e2f0a measured 4,848,813 B.
# Deferring Gemini media recovers 10,175 B. Retain the P118 cap of 4,845,135 B and add 4 KiB to P114
# for the measured browser allocation growth from paired Ego Lite profile consent.
# 0.30.88 r2 (card data command, shared read-aloud + key import, permission regrant, settings locate/inline,
# Olares shared /proc): P118 measured 4,915,349 B; Jarvis approved measured + 8 KiB = 4,923,541 B
# (APPROVAL-0388-p118-budget-1202 for the 4,908,433 B round, superseded by APPROVAL-0388-p118-budget-r2-1202).
# 0.30.88 r3 (English Words level + daily count): main + ticket measured 4,925,571 B; Jarvis approved measured
# + 8 KiB = 4,933,763 B (APPROVAL-0388-p118-budget-r3-1202, superseding r2).
# 0.30.90 r4 (paid ticket XSyV switch-on-401 hotfix): main measured 4,935,927 B; Jarvis approved measured + 8 KiB
# = 4,944,119 B (APPROVAL-0390-p118-budget-r4-1203, superseding r3).
# 0.31.0 r5 (minor-version step): integ/0.31.0 measured on the bump path with Ego Lite merged — core 4,944,206 B,
# P114 browser row 75,391 B; Jarvis approved core measured + 4 KiB = 4,948,302 B and P114 measured + 512 B =
# 75,903 B (APPROVAL-031-p118-budget-r5-1204, superseding r4 and the 74,096 B browser cap).
# 0.31.1 r6 (paid ticket st_jfj7 step 2 + N-1 fix on main 2b963e1798): merged candidate measured core 4,951,724 B;
# r7 after the 20-regression fix (bf642f115b) and the security F1 fix (a9a120f57a) re-measured 4,951,866 B (≤ the
# approval's 4,953,000 B limit); Jarvis approved core measured + 4 KiB = 4,955,962 B (APPROVAL-0311-p118-budget-r6-1205, superseding the r5 core row;
# P114 browser cap unchanged at 75,903 B).
# 0.31.1 r7 (P0 SECURITY-1205b fence/systemd environment merged onto main bebbd84186, after the 0312 Fable 5.2 replay and 0311 harness-probe-fence):
# merged candidate measured core 4,957,642 B (≤ the approval's 4,966,000 B ceiling); Jarvis approved core measured
# + 4 KiB = 4,961,738 B (APPROVAL-0311-p118-budget-r7-1205, superseding the r6 core row; P114 browser cap unchanged).
# 0.31.1 r8 (0311-old-updater-guidance + N4 revoke-log epoch, merged onto main 6c85577c35): measured core 4,958,490 B
# (≤ the approval's 4,968,000 B ceiling); Jarvis approved core = merged candidate measured + 4 KiB = 4,962,586 B
# (APPROVAL-0311-p118-budget-r8-1205, superseding r7; P114 browser cap unchanged).
# 0.31.1 r9 (0311-shared-window-dialog-blocked merged with main 97d1896849): measured core 4,966,391 B
# (≤ the approval's 4,985,000 B ceiling); Jarvis approved core = merged candidate measured + 4 KiB = 4,970,487 B
# (APPROVAL-0311-p118-budget-r9-1205, superseding r8; P114 browser cap unchanged).
# 0.31.1 r10 (0311-isolation-default-off merged with main 787381f49d): measured core 4,985,171 B (≤ 4,995,000 B);
# core = merged candidate measured + 4 KiB = 4,989,267 B (APPROVAL-0311-p118-budget-r10-1206).
# 0.31.1 r10 (0311-work-root-phone-fix merged with main fcb03ddf2c): measured core 4,990,487 B; core = 4,994,583 B.
# 0.31.1 r11 (0311-cli-login-card + 0311-compact-busy-stuck merged with main c739d0b78b): measured core 5,001,624 B
# (≤ 5,015,000 B); core = merged candidate measured + 4 KiB = 5,005,720 B (APPROVAL-0311-p118-budget-r11-1206, supersedes r10).
# 0.31.2 r12 (fix/0312-clone-guard + replaced-duel + st_4RaO move guidance merged with main 86421637c3): measured core
# 5,020,524 B; core = merged candidate measured + 4 KiB = 5,024,620 B (APPROVAL-0312-p118-budget-clone-guard-1206-SIGNED, batch A, supersedes r11).
# 0.31.2 r13 (fix/0312-core-slim merged after srccard + usage-card + signup/win-install on main 27bb4040c3): the three
# Ubuntu web fonts lose their Cyrillic glyphs (brand/tools/subset-fonts.py, gate p0312-fonts). Measured core 4,958,740 B
# (≤ 4,965,000 B void line); core = merged measured + 4 KiB = 4,962,836 B, tightened (APPROVAL-0312-p118-budget-night-1207, batch A).
WIDER = {'combined bounded allocations': 4595969,   # P0269_BUDGET_WAIVER
         'P170 e-mail channel allocation (+ P206 A mail expect) is bounded': 44175,   # P0306_BUDGET_WAIVER
         'P114 browser package allocation is bounded': 80775,                          # 0.31.3: measured 76,679 B + 4 KiB (贾维斯 12-08 0.31.3 裁决)
         'P155 harness-switch allocation (+ P282 + P312) is bounded': 42352,           # P0369_BUDGET_WAIVER
         # the label is the first 120 characters of the test message
         'P118 approved bounded core ceiling + 0.18.x increments + P165 (0.20.0) + P198 (0.20.1) + 0.20.2 increments (P201 P203 P2': 5340374}   # 0.33.4, temporary (vr-0334-release-1224, Jarvis's release ticket 12-24): the release tree with its version, notes and manual measured 5,339,350 B on Olares, 76,530 B over the 0.32.0 cap 5,262,820, + 1 KiB; 0.33.5 takes it back to at most 5,262,820. Before: 5,336,570 B + 1 KiB (vr-0334-integ1-1224), without the release notes. Before: 0.33.3, temporary (vr-0333-integ3-1223, Jarvis 12-23): final merged tree measured 5,285,806 B on Olares, 22,986 B over the 0.32.0 cap 5,262,820, + 1 KiB; the slimming ticket #78 takes it back to at most 5,262,820. Before: 5,274,054 B + 1 KiB (vr-0333-integ2-1223). 0.32.0: 5,258,724 B + 4,096 B (vr-032-release-1221-r1). 0.31.24: final merged tree Olares measured 5,246,410 B + 4 KiB (DECISION-vr-0324-release-1220b-p118, hard cap 5,260,000 B). vr-card-tts-1219b approved measured core 5,201,022 B (DECISION-vr-card-tts-1219b). 0.31.23: final merged tree measured 5,192,622 B + 4 KiB (APPROVAL-0323-p118-1216); 0.31.20: measured 5,188,028 B + 2 KiB (APPROVAL-0320-p118-1215); 0.31.19: final tree measured 5,173,075 B + 4 KiB (vr-0319-selfmod-1215, APPROVAL-0319-p118-r4-1215; r3 5,167,964, r2 5,167,955, r1 5,166,025); 0.31.18: merged measured 5,135,645 B + 4 KiB (贾维斯 12-14, APPROVAL-0318-p118-1214); 0.31.17: 5,128,848 B + 4 KiB (APPROVAL-0317-audit-rulings-1213); before: st_oxUoy: prior 5,115,062 + measured net 3,299 B (decisions.jsonl:37 ts1797079349.88); R0115: prior cap + measured catalog net 3,712 B; decisions.jsonl:31 ts1797055657.361 (+8KB max); DECISION-vr0314-budget-retention-1212


def judge(measured: int, ceiling: int, strict: bool, label: str = '') -> str:
    """'pass' | 'soft' | 'fail' for measured against ceiling (strict: measured must be < ceiling, else ≤)."""
    if measured < ceiling or (not strict and measured == ceiling):
        return 'pass'
    cap = next((v for k, v in WIDER.items() if label == k), None)
    return 'soft' if measured <= ceiling * (1 + SOFT) or (cap is not None and measured <= cap) else 'fail'


def _record(row: dict) -> None:
    path = os.environ.get('AJ_BUDGET_LEDGER')
    if path:
        with open(path, 'a') as f:
            f.write(json.dumps(row, ensure_ascii=False) + '\n')


class _Soft:
    """Wraps a TestCase: assertLess / assertLessEqual on two ints (ceiling ≥ 4 KiB) become soft byte budgets."""

    def __init__(self, case):
        self._case = case

    def __getattr__(self, name):
        return getattr(self._case, name)

    def _budget(self, a, b, msg, strict):
        if not (isinstance(a, int) and isinstance(b, int) and b >= MIN_CEILING):
            return (self._case.assertLess if strict else self._case.assertLessEqual)(a, b, msg)
        label = (msg or '').split(';')[0][:120]
        verdict = judge(a, b, strict, label)
        _record({'label': label, 'measured': a, 'ceiling': b, 'over': a - b, 'over_pct': round((a - b) * 100 / b, 2),
                 'verdict': verdict, 'test': self._case.id()})
        if verdict == 'soft':
            print(f'BUDGET-SOFT {label}: {a} > {b} (+{a - b} B, +{(a - b) * 100 / b:.1f}%) — '
                  'passes; write one ADR line `budget-soft: <label>` in agentjarvis/ARCHITECTURE.md', file=sys.stderr)
            return None
        if verdict == 'fail':
            self._case.fail(f'{msg}: {a} > {b} (+{a - b} B, +{(a - b) * 100 / b:.1f}%, over the {SOFT:.0%} soft band)')
        return None

    def assertLess(self, a, b, msg=None):
        return self._budget(a, b, msg, True)

    def assertLessEqual(self, a, b, msg=None):
        return self._budget(a, b, msg, False)


def soft(case):
    return _Soft(case)
