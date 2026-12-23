"""What the owner says yes to with `agentj unlink`: who is unlinked, and from what.

Only these fields are compared before and after the confirmation. `last_seq` and `no_language` stay out: this host's own reports
write them every minute and at every phone connection, and an owner may take longer than that. The tenant's display name decides
nothing, and neither does what a remote's record says beyond being on the list (last seen, name, passkey counter)."""
from __future__ import annotations

from . import cloud
from .approval_review import digest as _digest

NAMES = {"account": ("账号", "the account"), "host": ("主机身份", "this host's identity"), "seat": ("席位", "the seat"),
         "generation": ("绑定代次（重新绑定过）", "the binding (it was bound again)"),
         "remotes": ("遥控器名单", "the list of remotes")}


def of(st, link: dict | None) -> dict:
    """`link` = the account record (cloud.read_cloud) or None. A remote's id is the hash of its key, so ids are the whole list."""
    link = link or {}
    try:
        remotes = sorted(st.devices())
    except (OSError, ValueError, AttributeError):
        remotes = None                  # an unreadable list: equal only to an unreadable list
    return {"account": [link.get("api"), (link.get("tenant") or {}).get("slug")], "host": cloud.channel_of(st),
            "seat": [link.get("host_id"), link.get("via")], "generation": link.get("linked_at"), "remotes": remotes}


def digest(subject: dict) -> str:
    return _digest(subject)


def changes(before: dict, now: dict) -> list[str]:
    return [k for k in NAMES if before[k] != now[k]]


def refusal(before: dict, now: dict, changed: list[str]) -> str:
    """Nothing was unlinked: what changed, and what to do next. `changed` may name what has changed back since."""
    if before["account"][1] and not now["account"][1]:
        return ("✗ 没有解绑：确认期间，这台Agent J 主机上的账号记录已经没有了（可能在账户页被解绑，或另一个终端已经解绑）。\n"
                "  下一步：运行 `agentj status` 核对；确实已经解绑就不用再做，要换账号直接运行 `agentj login`。\n"
                "✗ Not unlinked here: during the confirmation the account record of this Agent J host went away (unbound on the account "
                "page, or unlinked in another terminal).\n  Next: check `agentj status`. If it is unlinked there is nothing left to do; "
                "`agentj login` adds it to another account.")
    zh, en = [], []
    for k in changed:
        z, e = NAMES[k]
        if k == "account" and before[k] != now[k]:
            was, new = before[k][1] or "—", now[k][1] or "—"
            if was == new:              # the same name on another server
                was, new = f"{was} @ {before[k][0]}", f"{new} @ {now[k][0]}"
            z, e = f"{z}（{was} → {new}）", f"{e} ({was} → {new})"
        elif k == "remotes" and before[k] is not None and now[k] is not None:
            more, less = len(set(now[k]) - set(before[k])), len(set(before[k]) - set(now[k]))
            if more or less:            # it may have changed back since
                z = f"{z}（{'，'.join([f'新增 {more} 个'] * (more > 0) + [f'移除 {less} 个'] * (less > 0))}）"
                e = f"{e} ({', '.join([f'{more} added'] * (more > 0) + [f'{less} removed'] * (less > 0))})"
        zh.append(z)
        en.append(e)
    return (f"✗ 没有解绑：确认期间变了的是：{'、'.join(zh)}。这次没有动账号记录。\n"
            "  下一步：用 `agentj status` 核对账号、用 `agentj devices` 核对遥控器；都对，再运行一次 `agentj unlink`，在手机上重新确认。"
            "不是你改的，先别解绑，用 `agentj revoke` 移除不认识的遥控器。\n"
            f"✗ Not unlinked: this changed during the confirmation: {', '.join(en)}. This command left the account record alone.\n"
            "  Next: check the account with `agentj status` and the remotes with `agentj devices`. If both are right, run `agentj unlink` "
            "again and confirm it on the phone. If it was not you, do not unlink yet; remove remotes you do not know with `agentj revoke`.")
