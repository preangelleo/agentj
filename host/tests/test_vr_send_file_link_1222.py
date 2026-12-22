"""vr-0332-integ2-1222 b: a workspace link to a file outside is still refused, and says why and what to do."""
import _hermetic  # noqa: F401
from pathlib import Path
import unittest
from unittest.mock import patch

import test_owner_channel as base


class LinkWords(base.TransferHosts):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.activate()
        self.outside = Path(self.tmp.name, 'elsewhere')
        self.outside.mkdir()
        self.real = self.outside / 'video.mp4'
        self.real.write_bytes(b'content')

    async def refused(self, path):
        result = await self.transmit(self.A, path=str(path))
        self.assertFalse(result['ok'], result)
        self.assertFalse(self.A.svc.net.of('own_begin'), 'nothing left this host')
        self.assertFalse(self.relay.seen)
        return result

    def link(self, name, target):
        path = self.A.work / name
        path.symlink_to(target)
        return path

    async def test_link_to_a_file_outside_says_why(self):
        for path in (self.link('video.mp4', self.real), self.link('clips', self.outside) / 'video.mp4'):
            with self.subTest(path=path.name):
                result = await self.refused(path)
                self.assertEqual(result['why'], 'link_outside_workspace', result)
                chinese, english = result['message'].split(' / ')
                for word in ('软链接', '不在', '工作目录', '复制'):
                    self.assertIn(word, chinese)
                for word in ('symbolic link', 'outside', 'workspace', 'Copy'):
                    self.assertIn(word, english)
                self.assertNotIn(str(self.outside), result['message'])

    async def test_protected_targets_get_no_advice_to_copy(self):
        dot = self.outside / '.ssh'
        dot.mkdir()
        (dot / 'notes.txt').write_bytes(b'content')
        key = self.outside / 'id_ed25519'
        key.write_bytes(b'content')
        state = Path(self.A.h.st.root, 'devices.txt')
        state.write_bytes(b'content')
        for i, target in enumerate((dot / 'notes.txt', key, state)):
            with self.subTest(target=target.name):
                result = await self.refused(self.link(f'plain{i}.txt', target))
                self.assertEqual(result, dict(ok=False, why='transfer_refused'))

    async def test_other_links_stay_refused_without_a_wrong_reason(self):
        inside = self.A.work / 'real.mp4'
        inside.write_bytes(b'content')
        for i, target in enumerate((inside, self.outside / 'absent.mp4', self.outside)):
            with self.subTest(target=target.name):
                self.assertEqual((await self.refused(self.link(f'other{i}.mp4', target)))['why'], 'transfer_refused')

    async def test_control_the_copied_file_is_sent(self):
        copy = self.A.work / 'video.mp4'
        copy.write_bytes(self.real.read_bytes())
        with patch('agentj.uv_list.credential_paths', return_value=[]):
            self.assertTrue((await self.transmit(self.A, path=str(copy)))['ok'])


if __name__ == '__main__':
    unittest.main()
