"""Keep passive discovery out of macOS private folders. Never probe TCC to detect a prompt."""
import asyncio
import contextlib
import contextvars
from pathlib import Path
import sys
import time

FOLDERS = {"Downloads": "下载", "Desktop": "桌面", "Documents": "文稿",
            "Library/Mobile Documents": "iCloud 云盘", "Library/CloudStorage": "云存储"}
_WAIT = 2.0
_observer = contextvars.ContextVar("folder_observer", default=None)


def excluded(root):
    """Only skip direct children of the account home, never e.g. project/Documents."""
    if sys.platform == "darwin" and Path(root).resolve() == Path.home().resolve():
        return {p.split("/")[0].casefold() for p in FOLDERS}
    return ()


def label(path):
    # Lexical only. Resolving a path to decide whether to warn can itself hang.
    target = Path(str(Path(path).expanduser()).casefold())
    home = Path(str(Path.home()).casefold())
    return next((p for p in FOLDERS if target.is_relative_to(home / p.casefold())), None)


@contextlib.contextmanager
def access(path):
    """Mark just the potentially prompting operation, not queued time or file transfer."""
    observer = _observer.get()
    if observer is None:
        yield
        return
    folder = label(path)
    previous = observer[0]
    if folder:
        observer[0] = (folder, time.monotonic())
    try:
        yield
    finally:
        observer[0] = previous


async def io(host, fn, *args, **kw):
    if sys.platform != "darwin":
        return await asyncio.to_thread(fn, *args, **kw)
    # asyncio.to_thread copies this context. The only shared value is a fixed
    # folder label and start time. UI work stays on the event loop.
    pending = [None]
    loop = asyncio.get_running_loop()

    notice = None

    def dismiss():
        nonlocal notice
        if notice is None:
            return
        (name, _), turn = notice
        notice = None
        if turn and host.hist.get(turn["id"]) is turn:      # no page: nothing to put away, never fail the caller's work
            # Return the same page to activity. An ended wait does not imply consent.
            text = (f"Agent J is no longer waiting to access the {name} folder."
                    if host.lang == "en" else f"Agent J 不再等待访问「{FOLDERS[name]}」文件夹。")
            host.hist_update(turn["id"], card={}, text=text)

    def check():
        nonlocal timer, notice
        timer = loop.call_later(_WAIT / 2, check)
        now = time.monotonic()
        current = pending[0]
        if notice and notice[0] is not current:
            dismiss()
        if not current or now - current[1] < _WAIT:
            return
        name, since = current
        told = host.__dict__.setdefault("_folder_notices", {})
        if told.get(name, 0) >= since or now - told.get(name, -60) < 60:
            return
        told[name] = now
        text = (
            f'If macOS is asking for permission, click Allow on your computer to let Agent J access the {name} folder.'
            if host.lang == 'en' else
            f'如果 Mac 弹出权限提示，请在电脑上确认允许 Agent J 访问「{FOLDERS[name]}」文件夹。')

        # An independent system notice must not consume a pending agent reply or login.
        # A plain sys turn belongs to background activity. The folder_wait kind uses the existing inline info card.
        from . import local_service_notice
        turn = host.hist.get(local_service_notice.host_notice(host, "folder_wait", text))
        notice = (current, turn)

    timer = loop.call_later(_WAIT, check)
    token = _observer.set(pending)
    try:
        return await asyncio.to_thread(fn, *args, **kw)
    finally:
        _observer.reset(token)
        timer.cancel()
        dismiss()


async def startup(host, jobs, operation):
    """Slow optional macOS preparation continues alongside the agent and relay."""
    if sys.platform != "darwin":
        return await operation
    job = host._bg(operation, "folder_setup")
    jobs.append(job)
    await asyncio.wait({job}, timeout=0.5)


async def root_io(host, cfg, fn, *args, **kw):
    """Resolve the work root in the worker too: realpath can cross a protected directory."""
    from . import main_identity

    def run():
        with access(cfg.get("working_root") or cfg.get("dir") or Path.home()):
            root = main_identity.working_root(cfg)
        return fn(root, *args, **kw)

    return await io(host, run)
