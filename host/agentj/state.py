"""Host state directory: keys, config, allowlist, metadata log. Everything 0700 / 0600; plaintext messages never land here."""
from __future__ import annotations

import contextlib
import copy
import fcntl
import hashlib
import hmac
import json
import os
import pathlib
import threading
import time

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from . import diskq, wire
from .devnames import device_label, device_names, platform_of  # noqa: F401  (P179; re-exported)
from .envcompat import getenv
from .noise import Keypair
from .text import agent_name_problem, normalise_agent_name

from .state_paths import (DEFAULT_RELAY, DEFAULT_WEB, OLD_DEFAULT_RELAY, OLD_DEFAULT_WEB,
                          DEFAULT_STATE, LEGACY_STATE, state_dir, default_state, legacy_state)
from .state_present import _present
MAX_DEVICES = 10
#                   = 8, plus room); enforced here, in the one writer of the allowlist


class DeviceLimit(Exception):
    """The allowlist already holds MAX_DEVICES devices and the caller did not allow an eviction (State.pair_device)."""


def _num(v) -> int:
    return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else 0


def evict_order(devs: dict, online=frozenset()) -> list[str]:
    """Who goes first when a new remote needs a place (0.15.1): offline before online, then the longest unseen (last
    resume, else pairing time), then the earliest paired. Stable over the allowlist order for exact ties."""
    def key(kv):
        did, v = kv
        v = v if isinstance(v, dict) else {}
        return (did in online, max(_num(v.get("seen")), _num(v.get("paired_at"))), _num(v.get("paired_at")))
    return [k for k, _ in sorted(devs.items(), key=key)]


def _brief(did: str, v, online=frozenset()) -> dict:
    v = v if isinstance(v, dict) else {}
    return {"id": did, "name": str(v.get("name", "")), "paired_at": _num(v.get("paired_at")), "online": did in online}


_WRITES = [0]


def _write_private(path: pathlib.Path, data: bytes) -> None:
    diskq.write(path, data)
    _WRITES[0] += 1


class _Sessions:
    """What this process changed in one agent.json and the disk does not have yet (None: the key goes away)."""

    def __init__(self):
        self.lk = threading.RLock()                  # memory only: nobody touches the disk while holding it
        self.changes: dict[str, str | None] = {}
        self.depth = self.failed = 0


_SESSIONS: dict[str, _Sessions] = {}                 # agent.json path → shared by every State of this process
_GONE = object()


def together(st):
    """`with together(st):` every set_agent_session inside reaches the disk in one replace, or not at all (`/clear` moves the
    current id to `.prev`: never only half of it). No await and no agent_session inside. Another kind of `st` writes as ever."""
    return st._together() if isinstance(st, State) else contextlib.nullcontext()


class State:
    def __init__(self, root: pathlib.Path | None = None):
        self.root = root or state_dir()

    # ------------------------------------------------------------ paths
    @property
    def x25519_path(self): return self.root / "host_x25519.key"
    @property
    def ed25519_path(self): return self.root / "host_ed25519.key"
    @property
    def config_path(self): return self.root / "config.json"
    @property
    def devices_path(self): return self.root / "devices.json"
    @property
    def log_path(self): return self.root / "host.log"
    @property
    def sock_path(self): return self.root / "control.sock"
    @property
    def cloud_path(self): return self.root / "cloud.json"   # Dashboard link (PROTOCOL §7); metadata only, no secret
    @property
    def cloud_lock_path(self): return self.root / "cloud.lock"   # flock for cloud.json mutations (CLI ↔ serve), empty
    @property
    def devices_lock_path(self): return self.root / "devices.lock"
    @property
    def config_lock_path(self): return self.root / "config.lock"   # flock for config.json read-modify-writes (CLI ↔ serve ↔ admin)
    @property
    def unbind_path(self): return self.root / "remote_unbind.json"   # Dashboard unbind decisions: times + request ids only
    @property
    def removed_path(self): return self.root / "removed.json"
    @property
    def perm_dir(self): return self.root / "agentperm"   # the only part of the state dir the fenced agent can see (L2)
    @property
    def perm_sock_path(self): return self.perm_dir / "perm.sock"   # serve ↔ the agent's permission tool (PROTOCOL §8), 0600
    @property
    def approver_path(self): return self.root / "approver.json"   # remote pairing password: scrypt hash + failure ledger (L2)
    @property
    def approvals_path(self): return self.root / "approvals.log"   # one line per approval decision, signed, no tool input
    @property
    def agent_path(self): return self.root / "agent.json"   # the agent's session id (to resume after a restart), nothing else
    @property
    def push_path(self): return self.root / "push.json"   # Web Push subscriptions per device (PROTOCOL §9)
    @property
    def vapid_path(self): return self.root / "push_vapid.key"   # this host's VAPID P-256 private key (PROTOCOL §9)
    @property
    def estop_path(self): return self.root / "estop.json"   # the stop-everything switch (controls.py), survives restarts
    @property
    def controls_path(self): return self.root / "controls.log"   # one line per signed phone command, hashes only
    @property
    def tasks_path(self): return self.root / "tasks.json"   # which scheduled tasks the human enabled + last runs (tasks.py)
    @property
    def migrated_path(self): return self.root / "migrated.json"   # the 0.9 → 0.10 move: from where, when, replaced URLs

    def exists(self) -> bool:
        try:
            # all looked at: a missing one must not hide a denied one
            return all([_present(p) for p in (self.x25519_path, self.ed25519_path, self.config_path)])
        except PermissionError:
            from . import fence
            if fence.inside():
                return False
            raise

    # ------------------------------------------------------------ init
    def init(self, relay: str = DEFAULT_RELAY, web: str = DEFAULT_WEB, force: bool = False, *, _setup_root=None) -> dict:
        # Only a genuinely absent/empty state can bootstrap a selected root.
        # A damaged former identity and --force must never become a fresh setup.
        self._initial_root_setup = None
        from .migrate import _consume_fresh_setup
        migration_setup = _consume_fresh_setup(self.root)
        fresh = not force and migration_setup is not False and (bool(migration_setup) or not _present(self.root)
                              or (self.root.is_dir() and not any(self.root.iterdir())))
        if self.exists() and not force:
            raise FileExistsError(f"already initialised: {self.root}")
        keep_devices = _present(self.devices_path) and not force
        self.root.mkdir(parents=True, exist_ok=True)
        os.chmod(self.root, 0o700)
        kp = Keypair.generate()
        ed = Ed25519PrivateKey.generate()
        _write_private(self.x25519_path, kp.private_bytes())
        _write_private(self.ed25519_path, ed.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                                                           serialization.NoEncryption()))
        cfg = {"v": 1, "relay": relay, "web": web, "channel": wire.channel_id(self._ed_pub(ed)), "created": int(time.time())}
        from . import instance, olares_supervisor
        # 0311 (F4): on Olares the supervisor socket and setup codes are kept from the Agent by the fence → stays on
        self._initial_isolation_default = fresh and instance.current() == 1 and not olares_supervisor.enabled()
        if self._initial_isolation_default:
            cfg["isolation_default"] = False
        _write_private(self.config_path, json.dumps(cfg, indent=1).encode())
        if not keep_devices:
            _write_private(self.devices_path, b"{}")
        from . import clone_guard          # clone-guard 1206: the computer this identity belongs to
        clone_guard.record(self, "init")
        self.log("init", channel=cfg["channel"])
        try:
            from . import trash
            trash.ensure()
        except Exception:  # noqa: BLE001 — never fails the install; `agentj delete` creates it later
            pass
        if fresh and _setup_root is not None and (migration_setup is None or migration_setup.live(self.root, initialised=True)):
            from .working_root import _InitialRootSetup
            self._initial_root_setup = _InitialRootSetup(self, _setup_root)
        return cfg

    @staticmethod
    def _ed_pub(ed: Ed25519PrivateKey) -> bytes:
        return ed.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)

    # ------------------------------------------------------------ load
    def check_perms(self) -> None:
        st = self.root.stat()
        if st.st_mode & 0o077:
            raise PermissionError(f"{self.root} must be 0700")
        for p in (self.x25519_path, self.ed25519_path, self.devices_path, self.config_path, self.log_path, self.cloud_path,
                  self.cloud_lock_path, self.config_lock_path, self.devices_lock_path, self.unbind_path,
                  self.approvals_path, self.agent_path, self.push_path, self.vapid_path, self.approver_path,
                  self.estop_path, self.controls_path, self.tasks_path, self.migrated_path, self.root / "machine.json"):
            if _present(p) and p.stat().st_mode & 0o077:
                raise PermissionError(f"{p} must be 0600")

    def config(self) -> dict:
        return json.loads(self.config_path.read_text())

    def host_keypair(self) -> Keypair:
        return Keypair.from_private(self.x25519_path.read_bytes())

    def signing_key(self) -> Ed25519PrivateKey:
        return Ed25519PrivateKey.from_private_bytes(self.ed25519_path.read_bytes())

    def signing_pub(self) -> bytes:
        return self._ed_pub(self.signing_key())

    # ------------------------------------------------------------ allowlist
    DEVICES_TTL = 2.0
    def devices(self, strict: bool = False) -> dict:
        """P292: every phone frame asks `is_allowed` — the parsed allowlist is kept, keyed by the file's identity (inode, size,
        mtime, ctime) and this process's own private-write count, and read again at least every DEVICES_TTL s. Every writer
        replaces the file by rename (a new inode, a new ctime), so a change by any process is seen at the next call; the count
        covers this process reusing a freed inode inside one timestamp tick, the TTL anything stranger. An unchanged file costs
        one stat instead of a read + parse on the event loop."""
        try:
            stt = os.stat(self.devices_path)
        except FileNotFoundError:
            return {}
        key = (stt.st_ino, stt.st_size, stt.st_mtime_ns, stt.st_ctime_ns, _WRITES[0])
        hit = getattr(self, "_devices_cache", None)
        if hit is not None and hit[0] == key and time.monotonic() - hit[2] < self.DEVICES_TTL:
            return self._live_devices(copy.deepcopy(hit[1]), strict)
        try:
            d = json.loads(self.devices_path.read_text())
        except FileNotFoundError:
            return {}
        if not isinstance(d, dict):
            raise ValueError("devices.json is not an object")      # unreadable, as broken JSON is
        self._devices_cache = (key, d, time.monotonic())
        return self._live_devices(copy.deepcopy(d), strict)

    @contextlib.contextmanager
    def denied(self, dids):
        """While a thread writes that these remotes are gone: refused at once by this process, not when a busy disk is done.
        If the write fails, they stay refused until a later one of the same kind succeeds (or the service restarts)."""
        deny = self.__dict__.setdefault("_denied", {})
        deny.update(dict.fromkeys(dids))
        yield
        for did in dids:
            deny.pop(did, None)

    def _live_devices(self, devices, strict=False):
        from . import credential_revoke
        try:
            journal, deny = credential_revoke.read(self), self.__dict__.get("_denied", ())
            return {k:v for k,v in devices.items() if k not in deny and not credential_revoke.blocked(self,k,v,journal)}
        except (OSError, ValueError, TypeError):
            if strict:
                raise  # this list is about to be written back
            return {}  # damaged tombstone journal fails closed

    @contextlib.contextmanager
    def devices_lock(self, *, blocking=True):
        """Exclusive lock around every allowlist read-modify-write, across threads and processes (serve approving, `agentj
        revoke` / `agentj admin` editing offline): two concurrent revokes can never resurrect each other's device."""
        fd = os.open(self.devices_lock_path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX if blocking else fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield
        finally:
            os.close(fd)

    def rename_device(self, device: str, name: str, via: str = "account") -> bool:
        """Owner metadata only, under the same allowlist lock as pairing/revocation. P179: the new name is the owner's
        (`owner_name` + when + through which entry: "account" = account page passkey, "phone" = that remote itself);
        the device's own pairing label stays in `self_name`."""
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 64 or any(ord(c) < 32 or ord(c) == 127 for c in name):
            raise ValueError("invalid device name")
        with self.devices_lock():
            devices = self.devices()
            if device not in devices:
                return False
            rec = devices[device]
            n = device_names(rec)
            if n["self_name"] is not None:
                rec["self_name"] = n["self_name"]
            rec["name"] = rec["owner_name"] = name.strip()
            rec["owner_named_at"] = int(time.time())
            rec["owner_named_via"] = via if via in ("account", "phone") else "account"
            self.write_private(self.devices_path, json.dumps(devices).encode())
        return True

    def migrate_device_names(self) -> int:
        """P179, once per record: a pre-P179 allowlist entry has only `name`. If the audit log shows the owner set exactly
        that name (an allowed account-page `device_name` decision for this device and this name), it is the owner's name
        and the device's own label is unknown; otherwise it is the device's own label. Returns how many records changed."""
        def legacy(v):
            return isinstance(v, dict) and "self_name" not in v and "owner_name" not in v
        if not any(legacy(v) for v in self.devices().values()):
            return 0
        approved = set()
        with contextlib.suppress(OSError):
            for line in self.approvals_path.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if isinstance(r, dict) and r.get("tool") == "device_name" and r.get("decision") == "allow":
                    approved.add(r.get("input_sha256"))
        changed = 0
        with self.devices_lock():
            d = self.devices()
            for did, v in d.items():
                if not legacy(v):
                    continue
                name = str(v.get("name", ""))
                digest = hashlib.sha256(json.dumps({"device": did, "name": name}, sort_keys=True).encode()).hexdigest()
                if name.strip() and digest in approved:
                    v["owner_name"], v["owner_named_at"], v["owner_named_via"], v["self_name"] = name, 0, "account", None
                else:
                    v["self_name"] = name
                changed += 1
            if changed:
                _write_private(self.devices_path, json.dumps(d, indent=1, ensure_ascii=False).encode())
        return changed

    def add_device(self, pub: bytes, name: str, sign_pub: bytes | None = None) -> str:
        """sign_pub = the device's Ed25519 approval key (PROTOCOL §8), sent inside the encrypted pairing msg1."""
        return self.pair_device(pub, name, sign_pub)["device"]

    def pair_device(self, pub: bytes, name: str, sign_pub: bytes | None = None, *, iid: str | None = None,
                    evict: bool = False, online: frozenset | set = frozenset(), source: str = "local") -> dict:
        """Add (or re-pair) one device in ONE locked read-modify-write (0.15.1, P55). → {"device", "replaced": rec|None,
        "evicted": rec|None} where rec = {"id", "name", "paired_at", "online"}.
        - same static key → update its label and supplied approval key in place; keep credentials and revocation lineage;
        - same browser install (`iid`, a per-host hash the page sends in its pairing msg1) under another key — the browser
          lost its key, the human paired it again → the old record is replaced, not kept as a second remote;
        - a NEW device on a full allowlist: evict=False → DeviceLimit; evict=True → the stalest remote goes (offline before
          online, then the longest unseen). The human who typed the code + passphrase for the new device agreed to it."""
        did = wire.device_id(pub)
        replaced = evicted = None
        with self.devices_lock():
            d = self.devices()
            from .security_rotation import read as rotation_state
            rotation = rotation_state(self)
            if rotation and not rotation.get('done') and did not in d:
                if len(d) >= MAX_DEVICES or (iid and any(v.get('iid')==iid for v in d.values() if isinstance(v,dict))):
                    raise DeviceLimit(len(d))
            earlier = d.get(did)
            if did not in d and iid:
                twin = next((k for k, v in d.items() if isinstance(v, dict) and v.get("iid") == iid), None)
                if twin:
                    earlier = d.pop(twin)
                    replaced = _brief(twin, earlier, online)
            if did not in d and len(d) >= MAX_DEVICES:
                if not evict:
                    raise DeviceLimit(len(d))
                victim = evict_order(d, online)[0]
                evicted = _brief(victim, d.pop(victim), online)
            # A repeated QR for an already allowed static key repairs that remote,
            # rather than erasing its passkey, renewal ticket or revocation lineage.
            # A different key with the same browser iid is a replacement: never copy
            # its credentials. The complete pub check also excludes a device-id collision.
            same_key = did in d and isinstance(earlier, dict) and earlier.get("pub") == wire.b64u(pub)
            rec = dict(earlier) if same_key else {"paired_at": int(time.time())}
            # A same-key repair also starts a new pairing generation for in-flight private delivery.
            rec.update(pub=wire.b64u(pub), name=name, self_name=name, source=source, pair_revision=os.urandom(16).hex())
            kept = device_names(earlier) if isinstance(earlier, dict) else None
            if kept and kept["named_by"] == "owner":
                rec["name"] = rec["owner_name"] = kept["owner_name"]
                rec["owner_named_at"] = kept["owner_named_at"]
                rec["owner_named_via"] = earlier.get("owner_named_via", "account")
            if sign_pub:
                rec["sk"] = wire.b64u(sign_pub)
            if iid:
                rec["iid"] = iid
            d[did] = rec
            _write_private(self.devices_path, json.dumps(d, indent=1, ensure_ascii=False).encode())
        for gone in (replaced, evicted):
            if gone:
                self.note_removed(gone["id"], "replaced")
        self.forget_removed(did)
        return {"device": did, "replaced": replaced, "evicted": evicted}

    def evict_candidate(self, online: frozenset | set = frozenset(), new: str | None = None) -> dict | None:
        """Who pair_device(evict=True) would take for a new device right now (None = there is room / it is listed)."""
        d = self.devices()
        if new in d or len(d) < MAX_DEVICES:
            return None
        k = evict_order(d, online)[0]
        return _brief(k, d[k], online)

    def touch_seen(self, did: str) -> None:
        """A device resumed: remember when (decides who is "longest unseen" when the list is full). ≤ 1 write a minute."""
        now = int(time.time())
        with self.devices_lock():
            d = self.devices()
            rec = d.get(did)
            if not isinstance(rec, dict) or now - _num(rec.get("seen")) < 60:
                return
            rec["seen"] = now
            _write_private(self.devices_path, json.dumps(d, indent=1, ensure_ascii=False).encode())

    # why a device left: "replaced" (a newer pairing took its place) or "revoked" (a human removed it). A removed device that
    # resumes is told which (PROTOCOL §3 `removed`), so its page never says "the computer removed you" when it did not.
    REMOVED_KEEP = 64

    def removed_ledger(self) -> dict:
        try:
            d = json.loads(self.removed_path.read_text())
        except (FileNotFoundError, ValueError, UnicodeDecodeError):
            return {}
        return {k: v for k, v in d.items() if isinstance(k, str) and isinstance(v, dict) and v.get("why") in ("replaced", "revoked")} \
            if isinstance(d, dict) else {}

    def note_removed(self, did: str, why: str, moved: bool = False) -> None:
        """moved (0.30.7 preview-frset): the SAME phone's other identity took this record over (passkey / renewal-ticket
        restore) — e.g. Safari and the iOS Home Screen app, which keep separate storage. Lets that page say so."""
        with self.devices_lock():
            d = self.removed_ledger()
            d.pop(did, None)
            d[did] = {"why": why, "at": int(time.time()), **({"moved": True} if moved else {})}
            keep = sorted(d.items(), key=lambda kv: _num(kv[1].get("at")))[-self.REMOVED_KEEP:]
            _write_private(self.removed_path, json.dumps(dict(keep)).encode())

    def forget_removed(self, did: str) -> None:
        with self.devices_lock():
            d = self.removed_ledger()
            if d.pop(did, None) is not None:
                _write_private(self.removed_path, json.dumps(d).encode())

    def removed_why(self, did: str) -> str | None:
        v = self.removed_ledger().get(did)
        return v["why"] if v else None

    def removed_moved(self, did: str) -> bool:
        v = self.removed_ledger().get(did)
        return bool(v and v["why"] == "replaced" and v.get("moved") is True)

    def sign_key(self, did: str) -> bytes | None:
        v = self.devices().get(did, {}).get("sk")
        try:
            b = wire.unb64u(v) if isinstance(v, str) else b""
        except ValueError:
            return None
        return b if len(b) == 32 else None

    def set_sign_key_if_absent(self, pub: bytes, sign_pub: bytes) -> bool:
        """A device paired before L1 adds its approval key on its next resume (the IK handshake already proved the device's
        static key, so this is as strong as pairing). Never replaces a key that is already there."""
        did = wire.device_id(pub)
        with self.devices_lock():
            d = self.devices()
            rec = d.get(did)
            if not rec or rec.get("pub") != wire.b64u(pub) or rec.get("sk"):
                return False
            rec["sk"] = wire.b64u(sign_pub)
            _write_private(self.devices_path, json.dumps(d, indent=1, ensure_ascii=False).encode())
        return True

    def is_allowed(self, pub: bytes) -> bool:
        rec = self.devices().get(wire.device_id(pub))
        return bool(rec) and rec.get("pub") == wire.b64u(pub)

    def remove_device(self, did: str, why: str = "revoked") -> bool:
        with self.devices_lock():
            d = self.devices()
            if did not in d and did not in self.__dict__.get("_denied", ()):     # `revoke` refuses it already, hence filtered
                return False
            d = self.devices(strict=True)
            d.pop(did, None)
            _write_private(self.devices_path, json.dumps(d, indent=1, ensure_ascii=False).encode())
        self.note_removed(did, why)
        return True

    def remove_all_devices(self, expected: list[str], cutoff: int = 0) -> list[str] | None:
        """#560: compare the reviewed full set and revoke it in one locked allowlist write.
        Passkeys, approval keys and renewal tickets live in these records. A changed
        roster leaves every record and the revocation cutoff untouched.
        """
        from . import credential_revoke
        with self.devices_lock():
            devices = self.devices()
            if sorted(devices) != expected:
                return None
            # Old queued account pairing approvals must not recreate an old pairing.
            journal = credential_revoke.read(self)
            journal['cutoff'] = max(journal.get('cutoff', 0), cutoff)
            # This first durable barrier also denies old records if the allowlist write fails.
            journal['devices'] = sorted(set(journal['devices']) | set(expected))
            self.write_private(self.root/'credential_revocations.json', json.dumps(journal).encode())
            self.write_private(self.devices_path, b'{}')
        for did in expected:
            self.note_removed(did, 'revoked')
        return list(expected)

    def device_full(self) -> bool:
        return len(self.devices()) >= MAX_DEVICES

    # ------------------------------------------------------------ F20 passkey (PROTOCOL §12): lives INSIDE the device record,
    # so every way a record leaves the allowlist (revoke, eviction, iid replace, unbind) takes its passkey with it; nothing
    # else (removed.json, logs) ever holds a credential id or key.
    def passkey_of(self, cred_id: str) -> tuple[str, dict] | None:
        """(device id, its pk record) for a credential id, or None (unknown — or its device was removed)."""
        for did, v in self.devices().items():
            pk = v.get("pk") if isinstance(v, dict) else None
            if isinstance(pk, dict) and isinstance(pk.get("id"), str) and hmac.compare_digest(pk["id"], cred_id):
                return did, pk
        return None

    def passkey_of_device(self, did: str) -> dict | None:
        """The pk record of a listed device, or None (no passkey: its F17 cards need no Face ID — ADR-A163)."""
        rec = self.devices().get(did)
        pk = rec.get("pk") if isinstance(rec, dict) else None
        if not isinstance(pk, dict) or not isinstance(pk.get("id"), str):
            return None
        out = dict(pk)
        if "local" not in out and out.get("dev", did) == did:
            out["local"] = True
        return out

    def passkey_state(self, did: str | None) -> str:
        """P539: none | local | borrowed | unknown for a listed device (passkey.pk_state of its record; advisory only)."""
        from . import passkey
        return passkey.pk_state(self.passkey_of_device(did) if did else None)

    def passkey_local(self, did: str, cred_id: str, local: bool) -> bool:
        """P555: after a verified self-check assertion, note where this device's key lives (advisory, like P539's `local`)."""
        with self.devices_lock():
            d = self.devices()
            pk = (d.get(did) or {}).get("pk")
            if not isinstance(pk, dict) or pk.get("id") != cred_id:
                return False
            pk["local"] = bool(local)
            _write_private(self.devices_path, json.dumps(d, indent=1, ensure_ascii=False).encode())
        return True

    def passkey_count(self, did: str, cred_id: str, count: int) -> bool:
        """Remember a verified non-zero signCount (a cloned authenticator then fails on the next use, ADR-A163).
        Every verified assertion of this device's own key lands here: P555 — a key whose place was never noted (「未确认」)
        just worked from this device, so it is noted as this device's (the display follows what works; advisory only)."""
        noted = False
        if not count and self.passkey_state(did) != "unknown":
            return False
        with self.devices_lock():
            d = self.devices()
            pk = (d.get(did) or {}).get("pk")
            if not isinstance(pk, dict) or pk.get("id") != cred_id:
                return False
            if "local" not in pk and pk.get("dev", did) != did:
                pk["local"] = noted = True
            if count:
                pk["sc"] = count
            _write_private(self.devices_path, json.dumps(d, indent=1, ensure_ascii=False).encode())
        if noted and callable(cb := getattr(self, "on_passkey_noted", None)):
            with contextlib.suppress(RuntimeError):     # no running loop (a CLI / thread caller): the next resume repaints
                cb(did)
        return bool(count)

    def set_passkey(self, pub: bytes, pk: dict, *, replacement: dict | None = None, challenge: bytes | None = None,
                    peer_ok: bool = False) -> bool:
        """Store (or replace: one passkey per device) the passkey of the device with this static key, if still listed.
        A replacement needs the old key's assertion — or (P547) `peer_ok`: serve passes True ONLY for the one pk_offer it
        itself marked approved by another remote's key for this device (pkpeer.Desk.approved); the lineage is kept alike.
        P547 (review minor 4): the record notes `dev`, the device id that registered it — only that device may approve
        another's Face ID set-up (a restored record under a new id holds a key that lives elsewhere)."""
        did = wire.device_id(pub)
        from . import credential_revoke
        if credential_revoke.blocked(self,did,{"pk":pk}):
            return False
        with self.devices_lock():
            d = self.devices()
            rec = d.get(did)
            if not isinstance(rec, dict) or rec.get("pub") != wire.b64u(pub):
                return False
            if isinstance(rec.get("pk"), dict) and peer_ok is not True:
                # Verify against the current trust root under the same lock as the write.
                from . import passkey
                try:
                    f = passkey.approval_fields(replacement)
                    if not challenge or f["id"] != rec["pk"]["id"]:
                        return False
                    passkey.verify_assertion(rec["pk"], f, challenge)
                except (passkey.PasskeyError, ValueError):
                    return False
            if isinstance(rec.get("pk"),dict) and rec["pk"].get("id")!=pk.get("id"):
                lineage=credential_revoke.ancestors(rec)|{credential_revoke.target(rec['pk'])}
                if len(lineage)>credential_revoke.MAX_TARGETS: return False  # never forget an old grant to make room
                credential_revoke.note_replaced(self,rec["pk"])
                rec['pk_ancestors']=sorted(lineage)
            rec["pk"] = dict(pk, dev=did)
            _write_private(self.devices_path, json.dumps(d, indent=1, ensure_ascii=False).encode())
        return True

    def passkey_restore(self, old: str, cred_id: str, pub: bytes, sign_pub: bytes, count: int = 0,
                        iid: str | None = None, local: bool | None = None) -> str | None:
        """A verified passkey restore, in ONE locked write: the record `old` (still listed, still holding this credential)
        takes the new X25519 key (→ a new device id) and the new approval key — the old ones died with the old browser
        context — keeps its name, paired_at and passkey, and is marked seen. → the new device id, or None (the record left
        the allowlist meanwhile, or the new key belongs to another listed record). The caller ends the old id's sessions."""
        new = wire.device_id(pub)
        with self.devices_lock():
            d = self.devices()
            rec = d.get(old)
            pk = rec.get("pk") if isinstance(rec, dict) else None
            if not isinstance(pk, dict) or pk.get("id") != cred_id or (new != old and new in d):
                return None
            rec = dict(rec, pair_origin=rec.get("pair_origin", old), pub=wire.b64u(pub), sk=wire.b64u(sign_pub), seen=int(time.time()),
                       pk=dict(pk, dev=pk.get("dev") if isinstance(pk.get("dev"), str) else old))
            rec.pop("rt", None)
            if count:
                rec["pk"]["sc"] = count
            if local is not None:
                rec["pk"]["local"] = bool(local)
            if iid:
                rec["iid"] = iid
            else:
                rec.pop("iid", None)      # the old browser's install hash must not match (and replace) this record later
            d.pop(old)
            d[new] = rec
            _write_private(self.devices_path, json.dumps(d, indent=1, ensure_ascii=False).encode())
        if new != old:
            self.note_removed(old, "replaced", moved=True)
        self.forget_removed(new)
        return new

    def ticket_of(self, tid: str) -> tuple[str, dict] | None:
        """(device id, its rt record) for a ticket id, or None (unknown, rotated away, or its device was removed)."""
        for did, v in self.devices().items():
            rt = v.get("rt") if isinstance(v, dict) else None
            if isinstance(rt, dict) and isinstance(rt.get("i"), str) and hmac.compare_digest(rt["i"], tid):
                return did, rt
        return None

    def set_ticket(self, pub: bytes, rt: dict) -> bool:
        """Store (or replace: one ticket per device) the renewal ticket of the device with this static key, if still listed."""
        did = wire.device_id(pub)
        with self.devices_lock():
            d = self.devices()
            rec = d.get(did)
            if not isinstance(rec, dict) or rec.get("pub") != wire.b64u(pub):
                return False
            rec["rt"] = dict(rt)
            _write_private(self.devices_path, json.dumps(d, indent=1, ensure_ascii=False).encode())
        return True

    # ------------------------------------------------------------ remote unbind switch (A3.1, PROTOCOL §7 sync)
    def remote_unbind(self) -> bool:
        """May the Dashboard's owner ask this host to remove a device? Default on; `agentj remote-unbind off` turns it off."""
        try:
            return self.config().get("remote_unbind", True) is not False
        except (OSError, ValueError):
            return False

    def set_remote_unbind(self, on: bool) -> None:
        with self.config_lock():
            cfg = self.config()
            cfg["remote_unbind"] = bool(on)
            _write_private(self.config_path, json.dumps(cfg, indent=1, ensure_ascii=False).encode())

    def report_machine(self) -> bool:
        """Report this machine's hostname to the Dashboard (`machine`)? Default on; `agentj report-hostname off`."""
        try:
            return self.config().get("report_machine", True) is not False
        except (OSError, ValueError):
            return False

    def set_report_machine(self, on: bool) -> None:
        with self.config_lock():
            cfg = self.config()
            cfg["report_machine"] = bool(on)
            _write_private(self.config_path, json.dumps(cfg, indent=1, ensure_ascii=False).encode())

    @contextlib.contextmanager
    def file_lock(self, name: str):
        """P142 (B19): flock `<state>/<name>.lock` — one read-modify-write of one state file at a time, across threads and
        processes (serve's scheduler, the phone's card, the account page and the terminal all edit tasks.json)."""
        fd = os.open(self.root / f"{name}.lock", os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)

    @contextlib.contextmanager
    def config_lock(self):
        """Exclusive lock around every config.json read-modify-write, across threads and processes (`serve` adopting a
        synced name, `agentj name`, `agentj admin`, `agentj remote-unbind` never interleave)."""
        fd = os.open(self.config_lock_path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)

    # ------------------------------------------------------------ Agent name (A3.2): a display string, nothing else
    def agent_name(self) -> str | None:
        """The local Agent name, or None (unset, or a hand-edited value that breaks the §1 rules)."""
        try:
            v = self.config().get("agent_name")
        except (OSError, ValueError):
            return None
        return normalise_agent_name(v) if isinstance(v, str) and agent_name_problem(v) is None else None

    def set_agent_name(self, name: str) -> str:
        """Validate (§1) and store; returns the normalised name. Raises ValueError("bad_name" | "name_required")."""
        err = agent_name_problem(name)
        if err:
            raise ValueError(err)
        name = normalise_agent_name(name)
        with self.config_lock():
            cfg = self.config()
            cfg["agent_name"] = name
            _write_private(self.config_path, json.dumps(cfg, indent=1, ensure_ascii=False).encode())
        return name

    # ------------------------------------------------------------ agent bridge (L1, PROTOCOL §8)
    AGENT_KINDS = ("claude", "codex", "opencode", "kimi", "qwen", "dsh", "core")

    def agent_config(self, *, prefs=None) -> dict | None:
        """{"kind": "claude"|"codex"|"opencode", "dir": absolute path, "model": str|None} or None (no agent: terminal chat as in A2)."""
        try:
            a = self.config().get("agent")
        except (OSError, ValueError):
            return None
        if not isinstance(a, dict) or a.get("kind") not in self.AGENT_KINDS or not isinstance(a.get("dir"), str):
            return None
        m = a.get("model")
        e = a.get("effort")
        # docker (G-A56): the container engines stay hidden unless `--allow-docker` or agent.allow_docker=true
        # effort (PROMPT-33 §10.11): the phone's pill; a short word the harness validates, or None (its default)
        from . import approval_level, isolation, preferences, session_choice, shared_pin
        prefs = preferences.effective(self) if prefs is None else prefs
        root = preferences.get(prefs, "agent.working_root")
        directory = os.path.realpath(os.path.expanduser(root)) if root else a["dir"]
        owner_pin = preferences.get(prefs, "agent.shared_session_id", "")
        mode = session_choice.mode_in(self, prefs)
        return {"kind": a["kind"], "dir": directory, "working_root": directory,
                **({"opencode_binary":a["opencode_binary"]} if a["kind"] == "opencode" and "opencode_binary" in a else {}),
                "instructions": preferences.get(prefs, "agent.instructions", ""),
                "private_instructions_file": preferences.get(prefs, "agent.private_instructions_file", ""),
                "shared_identity": preferences.get(prefs, "agent.shared_identity", True) is not False,
                "language": preferences.get(prefs, "appearance.language", "zh"),
                "model": m if isinstance(m, str) and m else None,
                "effort": e if isinstance(e, str) and e.isalpha() and len(e) <= 16 else None,
                "fence": preferences.get(prefs, "agent.isolation", True) is True,
                "_isolation_strict": (isolation.choice(self) or {}).get("strict") is True,
                "docker": a.get("docker") is True or preferences.get(prefs, "agent.allow_docker", False) is True,
                "session_mode": mode,
                "shared_session_id": shared_pin.resolve(self, a["kind"], owner_pin, directory),
                "shared_pin_owner": owner_pin if isinstance(owner_pin, str) else "",
                "shared_opencode_port": preferences.get(prefs, "agent.shared_opencode_port", 0) if mode == "shared" else 0,
                "high_risk_warnings": preferences.get(prefs, "agent.high_risk_warnings", False),
                "main_thread_guard": preferences.get(prefs,"agent.main_thread_guard",True),
                "main_thread_work_calls": preferences.get(prefs,"agent.main_thread_work_calls",8),
                "main_thread_seconds": preferences.get(prefs,"agent.main_thread_seconds",180),
                "approvals": approval_level.shared_mode(prefs, self),
                "follow_harness": approval_level.follow_harness(prefs, self),
                "region": a.get("region") if a.get("region") in ("mainland-cn", "global") else None}

    def set_agent_config(self, kind: str | None, directory: str | None = None, model: str | None = None,
                         fence: bool = True, docker: bool = False, effort: str | None = None, record_root: bool = True, opencode_binary=None,
                         narrow: bool = False, expected: dict | None = None) -> None:
        entry = None
        if kind is not None:
            if kind not in self.AGENT_KINDS:
                raise ValueError("bad_agent")
            d = os.path.realpath(os.path.expanduser(directory or os.getcwd()))
            if not os.path.isdir(d):
                raise ValueError("bad_dir")
            from .fence import protected_paths
            for p in protected_paths(self):    # the agent's folder must not be (inside) what the fence hides
                if d == p or d.startswith(p.rstrip(os.sep) + os.sep):
                    raise ValueError("protected_dir")
            entry = {"kind": kind, "dir": d, "model": model or None, "fence": bool(fence)}
            if kind == "opencode" and opencode_binary is not None:
                from .opencode_binary import valid
                if not valid(opencode_binary):
                    raise ValueError("binary_changed")
                entry["opencode_binary"] = opencode_binary
            if effort:
                entry["effort"] = effort
            if docker:
                entry["docker"] = True
            # An explicit folder is a human/API root selection, not a legacy fallback. Record it in the one JSON5 owner
            # first: a refused (or failed) record must leave config.json byte-for-byte as it was — agent.dir is what
            # agent_config() falls back to without a stored root.
            if record_root and directory is not None:
                from . import working_root
                working_root.record(self, pathlib.Path(d))
        with self.config_lock():
            cfg = self.config()
            if expected is not None and cfg.get("agent") != expected:
                raise ValueError("config_changed")
            if entry is None:
                cfg.pop("agent", None)
            else:
                cfg["agent"] = self.narrowed(cfg.get("agent"), entry) if narrow else entry
            _write_private(self.config_path, json.dumps(cfg, indent=1, ensure_ascii=False).encode())

    @staticmethod
    def narrowed(cur, entry: dict) -> dict:
        """0372: `entry` never wider than the stored `cur` (read under config_lock) — isolation stays on and docker stays
        off unless they are off / on there already. A harness switch, its rollback and `--undo` write through this."""
        cur, entry = cur if isinstance(cur, dict) else {}, dict(entry)
        if cur.get("fence") is not False:
            entry["fence"] = True
        if cur.get("docker") is not True:
            entry.pop("docker", None)
        return entry

    def paired_ever(self) -> bool:
        """0372: pairing history, read from the files themselves (devices() is {} whenever the revocation journal is
        unreadable). devices.json missing or `{}`, no removal ledger → False; anything unreadable or unexpected → True."""
        try:
            seen = json.loads(self.devices_path.read_text())
        except FileNotFoundError:
            seen = {}
        except (OSError, ValueError):
            return True
        try:
            return seen != {} or bool(self.removed_ledger()) or _present(self.removed_path)
        except OSError:
            return True

    def set_agent_region(self, region: str | None) -> None:
        """P305: `agentj agent kimi --region mainland-cn|global` (Kimi's two sites; a kimi.com key works on both endpoints)."""
        with self.config_lock():
            cfg = self.config()
            if isinstance(cfg.get("agent"), dict):
                if region in ("mainland-cn", "global"):
                    cfg["agent"]["region"] = region
                else:
                    cfg["agent"].pop("region", None)
                _write_private(self.config_path, json.dumps(cfg, indent=1, ensure_ascii=False).encode())

    def set_agent_model(self, model: str | None, *, expected: dict | None = None, locked: bool = False) -> bool:
        """Only the selected model changes; locked callers already hold config_lock."""
        with contextlib.nullcontext() if locked else self.config_lock():
            cfg = self.config()
            a = cfg.get("agent")
            if expected is not None and (not isinstance(a, dict) or
                    any(a.get(k) != expected.get(k) for k in ("kind", "model"))):
                return False
            if isinstance(a, dict):
                a["model"] = model or None
                _write_private(self.config_path, json.dumps(cfg, indent=1, ensure_ascii=False).encode())
                return True
            return False

    def set_agent_effort(self, effort: str | None, *, expected: dict | None = None) -> bool:
        """The phone's effort pill (PROMPT-33 §10.11): stored like the model; None = the harness's own default."""
        with self.config_lock():
            cfg = self.config()
            if expected is not None and (not isinstance(cfg.get("agent"), dict) or
                    any(cfg["agent"].get(k) != expected.get(k) for k in ("kind", "model"))):
                return False
            if isinstance(cfg.get("agent"), dict):
                if effort:
                    cfg["agent"]["effort"] = effort
                else:
                    cfg["agent"].pop("effort", None)
                _write_private(self.config_path, json.dumps(cfg, indent=1, ensure_ascii=False).encode())
                return True
            return False

    # vr-cloud-session-save-1225: the harness names its session on serve's loop, so agent.json is a diskq job: what the disk does
    # not have yet is in `_Sessions`, every reader of this process sees it there, and a job writes the newest of it whole.
    @property
    def _sessions(self) -> _Sessions:
        return _SESSIONS.setdefault(str(self.agent_path), _Sessions())

    def _stored_sessions(self) -> dict | None:
        try:
            d = json.loads(self.agent_path.read_text())
        except (FileNotFoundError, ValueError, UnicodeDecodeError):
            return None
        return d if isinstance(d, dict) else None

    def agent_session(self, kind: str) -> str | None:
        mem = self._sessions
        with mem.lk:
            v = mem.changes.get(kind, _GONE)
        if v is _GONE:
            v = (self._stored_sessions() or {}).get(kind)
        return v if isinstance(v, str) and 0 < len(v) <= 128 and all(c.isalnum() or c in "-_" for c in v) else None

    def set_agent_session(self, kind: str, sid: str | None) -> None:
        """On the loop a failed write is logged and stays in memory: the next call, or serve's stop, tries it again. Off the
        loop the caller waits for the disk and gets the OSError, as from a direct write."""
        with self._together() as mem:
            mem.changes[kind] = sid or None

    @contextlib.contextmanager
    def _together(self):
        mem = self._sessions
        with mem.lk:
            mem.depth += 1
            try:
                yield mem
            finally:
                mem.depth -= 1
        if not mem.depth:
            self.save_agent_sessions()

    def save_agent_sessions(self, *, wait: bool = True):
        """Hand what the disk does not have yet to the disk thread. → its future, None when the disk has everything."""
        mem = self._sessions
        if not mem.changes:
            return None
        try:
            return diskq.later("file:" + str(self.agent_path), lambda: self._land_sessions(mem), wait=wait)
        except OSError:
            if not diskq.on_loop():
                raise

    def _land_sessions(self, mem: _Sessions) -> None:
        with mem.lk:                                     # waits for the end of a `together`: never half of it
            now = dict(mem.changes)
        if not now:
            return                                       # a job before this one wrote it
        try:
            with self.file_lock("agent"):                # the terminal (`agentj agent reset`) changes the same file
                d = self._stored_sessions()
                new = {k: v for k, v in (d or {}).items() if k not in now} | {k: v for k, v in now.items() if v}
                if new != d:                             # every turn names its session again; mostly it is the same one
                    _write_private(self.agent_path, json.dumps(new).encode())
        except OSError as e:
            mem.failed += 1
            with contextlib.suppress(OSError):
                self.log("agent_session_save", result="failed", errno=e.errno, count=mem.failed)
            raise
        with mem.lk:
            for k, v in now.items():
                if mem.changes.get(k, _GONE) == v:
                    del mem.changes[k]
        if mem.failed:                                   # a full disk may have refused the line above, too
            n, mem.failed = mem.failed, 0
            with contextlib.suppress(OSError):
                self.log("agent_session_save", result="ok", retried=n)

    def append_private(self, path: pathlib.Path, line: str) -> None:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            data = (line + "\n").encode()
            while data:                              # a nearly full disk may take only the first part
                data = data[os.write(fd, data):]
        finally:
            os.close(fd)

    UNBIND_KEEP_S = 7 * 86400   # request ids are remembered a week (the Dashboard expires them after 24 h)
    UNBIND_KEEP_IDS = 512

    def unbind_ledger(self) -> dict:
        """{executed: [unix s], decided: [unix s], throttled: [unix s], seen: {request id: [result, unix s]}} — survives
        restarts, so the hourly caps and "each request once" hold across `serve` restarts (review A31-02)."""
        try:
            d = json.loads(self.unbind_path.read_text())
        except (FileNotFoundError, ValueError, UnicodeDecodeError):
            d = {}
        now = time.time()
        num = lambda xs: [float(t) for t in xs if isinstance(t, (int, float)) and not isinstance(t, bool) and now - t < 3600]  # noqa: E731
        seen = d.get("seen") if isinstance(d.get("seen"), dict) else {}
        seen = {k: v for k, v in seen.items() if isinstance(k, str) and len(k) <= 64 and isinstance(v, list) and len(v) == 2
                and isinstance(v[0], str) and isinstance(v[1], int) and now - v[1] < self.UNBIND_KEEP_S}
        return {"executed": num(d.get("executed") or []), "decided": num(d.get("decided") or []),
                "throttled": num(d.get("throttled") or []), "seen": seen}

    def save_unbind_ledger(self, d: dict) -> None:
        seen = sorted(d["seen"].items(), key=lambda kv: kv[1][1])[-self.UNBIND_KEEP_IDS:]   # evict the oldest, never all
        rec = {"executed": d["executed"], "decided": d["decided"], "throttled": d["throttled"], "seen": dict(seen)}
        _write_private(self.unbind_path, json.dumps(rec).encode())

    def write_private(self, path: pathlib.Path, data: bytes) -> None:
        _write_private(path, data)

    # ------------------------------------------------------------ metadata log (never message text)
    # report_* events (PROTOCOL §7) carry only seq / status class / trigger — never labels, codes or URLs
    LOG_FIELDS = {"serve", "held", "why", "exception_type", "http_status", "engine", "fallback", "elapsed_ms", "remote_failure",
                  "retry_failure", "retried", "channel", "cid", "device", "name", "reason", "kind", "bytes", "code_ok", "seq", "status", "trigger",
                  "tenant", "request", "result", "ms", "id", "tool", "agent", "decision", "locked", "fence", "change", "action",
                  "session_mode", "isolation_requested", "isolation_effective", "phase", "version", "language", "core_sha256", "prompt_sha256", "mechanism", "working_root_sha256", "identity_session",
                  "generation", "model", "effort", "layers", "identity", "hop", "allow", "deny",
                  "ms", "code", "count",
                  "cmd", "keys", "events", "event",
                  "where", "task", "pstate", "majflt",
                  "handoff", "sha", "full", "by",
                  "to", "files", "skipped", "refused", "domains", "msgid", "smtp",
                  # domains (never a whole address), our Message-ID and the SMTP server's queue id from its 250 after DATA
                  "via", "plugin",
                  "tier", "ret", "age_h",
                  "mode", "types", "server", "bound",   # #420: a refused Codex elicitation's mode / field types / MCP server name / bound (no values)
                  "harness", "op", "name_hash",   # #427: account add / use / rename / remove (name as sha256 8 hex, never a token)
                  "into", "uncertain", "outcome", "day",
                  "source_type", "trust", "card", "signed_revision",
                  "epoch",
                  "registry", "waiting_for", "menu",
                  "detail", "backup",   # learn: the backup folder's own name
                  "upgrade_stage", "errno", "program",   # vr-update-air-fnf-1209: update_launch_failed / update_check_failed step word, errno, fixed program name; their `detail` is the exception's own text, redacted twice, ≤ 300 chars — host-local only, never forwarded off the machine
                  "stage", "behind", "turn_age_s", "idle_s", "asking", "children", "steer", "waited_s",
                  "wait_ms", "phone_sent_ms", "phone_recv_ms", "phone_res_ms", "recorded_ms", "answered_ms", "queued_ms", "handed_ms",   # say_path: steps of one message, ms from its arrival
                  "busy_key", "busy_refusal",   # st_oxUoy: fixed codes / ints / ids
                  "rule",   # 0.31.19 shadow mode: fixed PreToolUse rule id for would_block
                  "entry_clause", "send_device", "send_device_online", "online_approvers", "checked", "online", "mail",
                  "isolation"}
    REFUSALS = {"ask_done": ("decision", ("deny",)),
                "mail_card_done": ("result", ("deny", "unverified")), "mail_password": ("result", ("refused",))}

    def log(self, ev: str, **kw) -> None:
        from .diagnostic_log import record
        if type(kw.get("epoch")) is not int:
            kw.pop("epoch", None)
        rule = self.REFUSALS.get(ev)
        if rule and kw.get(rule[0]) in rule[1]:
            from .isolation import word
            kw["isolation"] = word(self)
        rec = {"ts": int(time.time()), **record(ev, kw, self.LOG_FIELDS)}
        line = (json.dumps(rec, ensure_ascii=False) + "\n").encode()
        if ev == "approval_trace":
            diskq.append(self.log_path, line, wait=False)  # Never delay a decision at its deadline.
        else:
            diskq.append(self.log_path, line)
