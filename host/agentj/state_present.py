"""Is a state file there? One question, in a module of its own.

An upgrade replaces the files under a running older Agent J, which then loads some of the new files beside modules it already has in memory.
A new name in an old module (state_paths) is missing there and the import fails; a new module is always found."""
import errno
import pathlib


def _present(p: pathlib.Path) -> bool:
    """Path.exists() as up to Python 3.13: a denied look raises. Since 3.14 it answers False, and an unseen identity counted as absent."""
    try:
        p.stat()
    except OSError as e:
        if e.errno in (errno.ENOENT, errno.ENOTDIR, errno.EBADF, errno.ELOOP):
            return False
        raise
    return True
