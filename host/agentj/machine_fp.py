"""clone-guard 1206: which computer this is — a keyed hash of the OS machine id, never the id itself.

machine_id() → (raw id | None, source): macOS IOPlatformUUID (ioreg), Windows MachineGuid (registry), WSL the Windows
MachineGuid through reg.exe (a distro exported to another PC keeps /etc/machine-id), Linux /etc/machine-id. Containers
(Olares pods, Docker) get no id: theirs changes on every restart. The source travels with the record so a different
source is "unknown", never "another computer"."""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import platform
import re
import subprocess

TAG = b"agentj-machine-fp-v1"
RELAY_TAG = "agentj-relay-fp-v1\n"
SALT_TAG = b"agentj-relay-fp-salt-v1"     # signed by the host key: a per-identity secret the copy carries, the relay never has
LINUX_PATHS = ("/etc/machine-id", "/var/lib/dbus/machine-id")
WSL_REG = "/mnt/c/Windows/System32/reg.exe"
_GUID = r"([0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12})"
_REG = ["query", r"HKLM\SOFTWARE\Microsoft\Cryptography", "/v", "MachineGuid"]


def _out(argv, runner) -> str:
    try:
        r = runner(argv, capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError, ValueError):
        return ""
    return (r.stdout or "") if r.returncode == 0 else ""


def _guid(argv, runner) -> str | None:
    m = re.search(r"MachineGuid\s+REG_SZ\s+" + _GUID, _out(argv, runner))
    return m.group(1).lower() if m else None


def _linux(paths) -> str | None:
    for p in paths:
        try:
            with open(p, encoding="ascii", errors="replace") as f:
                v = f.read().strip().lower()
        except OSError:
            continue
        if re.fullmatch(r"[0-9a-f]{32}", v) and v != "0" * 32:   # empty / "uninitialized" = first boot, no identity yet
            return None if _transient(p) else v
    return None


def _transient(path: str, mountinfo: str = "/proc/self/mountinfo") -> bool:
    """systemd mounts a fresh id over /etc/machine-id at every boot when /etc is read-only / stateless: not this computer's
    lasting identity (security F4)."""
    try:
        with open(mountinfo, encoding="utf-8", errors="replace") as f:
            return any(line.split()[4:5] == [os.path.realpath(path)] for line in f)
    except OSError:
        return False


def _wsl() -> bool:
    return "microsoft" in platform.release().lower() or bool(os.environ.get("WSL_DISTRO_NAME"))


def machine_id(*, system: str | None = None, runner=subprocess.run, env=None, paths=LINUX_PATHS, wsl: bool | None = None,
               exists=os.path.exists) -> tuple[str | None, str]:
    system = system or platform.system()
    if system == "Darwin":
        m = re.search(r'"IOPlatformUUID"\s*=\s*"' + _GUID + '"', _out(["/usr/sbin/ioreg", "-rd1", "-c", "IOPlatformExpertDevice"], runner))
        return (m.group(1).upper() if m else None), "ioplatformuuid"
    if system == "Windows":
        reg = os.path.join(os.environ.get("SystemRoot") or r"C:\Windows", "System32", "reg.exe")   # never a reg.exe on PATH
        return _guid([reg, *_REG], runner), "machineguid"
    if system != "Linux":
        return None, "unsupported"
    env = os.environ if env is None else env
    if env.get("KUBERNETES_SERVICE_HOST") or exists("/.dockerenv") or exists("/run/.containerenv"):
        return None, "container"
    if (_wsl() if wsl is None else wsl) and exists(WSL_REG):
        g = _guid([WSL_REG, *_REG], runner)
        if g:
            return g, "wsl-machineguid"
    return _linux(paths), "machine-id"


def current() -> tuple[str | None, str]:
    """(fingerprint hex | None, source) of the computer this process runs on."""
    raw, src = machine_id()
    return (hmac.new(TAG, raw.encode(), hashlib.sha256).hexdigest()[:32] if raw else None), src


def relay_fp(fp: str, channel: str, salt: bytes) -> str:
    """The form the relay sees (PROTOCOL §2 auth `fp`): channel-scoped and keyed by `salt`, a secret of this identity, so the
    relay can neither link one computer across channels nor test it against machine ids known elsewhere."""
    d = hmac.new(salt + bytes.fromhex(fp), (RELAY_TAG + channel).encode(), hashlib.sha256).digest()[:16]
    return base64.urlsafe_b64encode(d).rstrip(b"=").decode()
