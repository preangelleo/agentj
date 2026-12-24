"""P543 (#308): an owner-channel message (WeChat, mail, Telegram) on the phone = what was sent, not the manifest path:
the channel's label and the attached files as §13 media of the Web App page."""
from __future__ import annotations

import os

LABEL = {"wechat": ("来自微信", "From WeChat"), "mail": ("来自邮件", "From email"),
         "telegram": ("来自 Telegram", "From Telegram")}


def label(source: str, lang: str) -> str:
    zh, en = LABEL[source]
    return en if lang == "en" else zh


def media_refs(files) -> str:
    """The attachments as explicit Markdown links: what media.Media.scan reads to make §13 items of them."""
    return "\n".join("[" + os.path.basename(p).replace("[", "(").replace("]", ")") + "](<" + p + ">)" for p in files
                     if "<" not in p and ">" not in p and "\n" not in p)


def attach(host, page, files):
    """P557: files / images an avatar answer carried → §13 media of its Web App page (serve.channel_media)."""
    fn = getattr(host, "channel_media", None)
    if callable(fn) and files and isinstance(page, dict) and type(page.get("id")) is int:
        return fn(page, list(files))
