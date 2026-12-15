"""A stdout member read has no extraction root. Redirections remain writes."""
import io
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest

from agentj import uv_list


class TarStdout(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.target = self.root / "member"
        self.target.write_bytes(b"original")
        self.archive = self.root / "sample.tar.gz"
        with tarfile.open(self.archive, "w:gz") as archive:
            item = tarfile.TarInfo("member")
            item.size = 4
            archive.addfile(item, io.BytesIO(b"data"))
        self.prefix = f"tar -C {self.root} -xzf {self.archive}"

    def targets(self, command):
        dirs = []
        paths = uv_list.write_targets("Bash", {"command": command}, cwd=str(self.root), dirs=dirs)
        return paths, [uv_list._resolved(p, d) for p, d in dirs]

    def test_stdout_member_preserves_original(self):
        cmd = self.prefix + " --to-stdout member"
        result = subprocess.run(cmd.split(), env={"PATH": os.defpath}, capture_output=True, check=True)
        self.assertEqual(result.stdout, b"data")
        self.assertEqual(self.target.read_bytes(), b"original")
        self.assertEqual(self.targets(cmd), ([], []))

    def test_extract_and_ambiguous_operands_stay_protected(self):
        for cmd in (self.prefix + " member", self.prefix + " -- --to-stdout",
                    f"tar -C {self.root} -xzf --to-stdout member",
                    self.prefix + " --to-stdout --to-command=cat",
                    self.prefix + " --to-stdout --checkpoint-action=echo"):
            with self.subTest(cmd=cmd):
                self.assertIn(str(self.root), self.targets(cmd)[1])

    def test_redirect_and_next_command_stay_protected(self):
        for tail in (" > ", " >> ", " | tee ", " && touch "):
            self.assertIn(str(self.target), self.targets(self.prefix + " --to-stdout member" + tail + str(self.target))[0])
