"""Import in a fixture server (argv[1] = its own folder): /proc/locks shows only the processes this fixture started.

local_record.recording() looks at every file lock of the computer; a process it cannot see through makes it leave fresh folders
alone. That is right on a real host and made these tests red whenever other agentj tests ran at the same time (#72, 3.14)."""
import pathlib
import sys

_real, _root = pathlib.Path.read_text, sys.argv[1].encode()


def _ours(pid):
    try:
        return _root in (pathlib.Path('/proc') / pid / 'cmdline').read_bytes()
    except OSError:
        return False


def _read_text(path, *a, **k):
    text = _real(path, *a, **k)
    if str(path) != '/proc/locks':
        return text
    return '\n'.join(row for row in text.splitlines() if (cells := row.split())[1] != '->' and _ours(cells[4]))


pathlib.Path.read_text = _read_text
