"""Offline unit tests: no discovery of personal files, no SSH or network execution."""
import base64
from pathlib import Path
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agentj import owner_hosts as oh


def row():
    blob = b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20" + bytes(range(32))
    key = "ssh-ed25519 " + base64.b64encode(blob).decode()
    return {"alias": "devbox", "hostname": "192.0.2.9", "user": "developer", "port": 22,
            "public_key": key, "fingerprint": oh.fingerprint(key), "owner": "self", "peer": "",
            "expires": int(time.time()) + 3600}


class Discovery(unittest.TestCase):
    def test_supported_subset_pending_not_lan_trust(self):
        rows = oh.parse_config("Host devbox\n HostName 192.0.2.9\n User developer\n Port 2222\n")
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["status"], rows[0]["port"], rows[0]["hostname"]), ("pending", 2222, "192.0.2.9"))

    def test_include_proxy_and_expansion_never_executed(self):
        text = "Host box\n Include /never/read\n ProxyCommand $(touch /never/write)\n HostName $(hostname)\nHost * !prod\nHost safe\nHostName safe.local\n"
        rows = oh.parse_config(text)
        self.assertEqual([r["alias"] for r in rows], ["box", "safe"])
        self.assertTrue(rows[0]["unsupported"])
        self.assertTrue(all(r["status"] == "pending" for r in rows))

    def test_discovery_only_reads_supplied_fixture_and_no_symlinks(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "config"; path.write_text("Host fixture\n User coder\n")
            self.assertEqual(oh.discover_config(path)[0]["alias"], "fixture")
            link = Path(d) / "link"; link.symlink_to(path)
            self.assertEqual(oh.discover_config(link), [])

    def test_rows_require_matching_key_identity_expiry_schema(self):
        good = row(); self.assertTrue(oh.valid_row(good))
        for change in ({"fingerprint": "SHA256:wrong"}, {"owner": "same LAN"}, {"expires": 0},
                       {"expires": int(time.time()) + oh.MAX_LIFETIME + 10}, {"port": True},
                       {"alias": "$(hostname)"}, {"hostname": "x;echo bad"}, {"public_key": "PRIVATE KEY"}):
            with self.subTest(change=change): self.assertFalse(oh.valid_row({**good, **change}))
        self.assertFalse(oh.valid_row({**good, "internal": True}))


if __name__ == "__main__": unittest.main()
