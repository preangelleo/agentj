"""0.33.3: a Google upload has no card any more, so what the card used to show is asked of what Google really receives."""
import _hermetic  # noqa: F401
import os
from unittest import mock

from test_p436_google_all import Adapter


class WhatGoogleReceives(Adapter):
    def setUp(self):
        super().setUp()
        self.assertEqual(self.full('youtube-publish')[1]['step'], 'ready')
        self.clip = self.work / 'clip.mp4'
        self.payload = b'\x00\x00\x00\x18ftypmp42' + b'frames' * 20
        self.clip.write_bytes(self.payload)

    def upload(self, between=lambda: None, **req):
        from agentj.google_api import open_file, run
        f, why = open_file(self.st, str(self.work), str(self.clip), video=True)
        self.assertIsNone(why)
        try:
            between()
            return run(self.st, {'op': 'youtube_upload', 'title': 'P0333 title', **req}, f)
        finally:
            os.close(f[0])

    def test_the_title_and_description_are_the_ones_asked_for(self):
        self.assertTrue(self.upload(description='P0333 about')['ok'])
        self.assertEqual(self.srv.uploads['meta'], {'snippet': {'title': 'P0333 title', 'description': 'P0333 about'},
                                                   'status': {'privacyStatus': 'private'}})

    def test_a_file_swapped_after_the_check_is_never_uploaded(self):
        def swap():
            other = self.work / 'other.mp4'
            other.write_bytes(self.payload[:12] + b'another' * 40)
            os.replace(other, self.clip)
        self.assertTrue(self.upload(swap)['ok'])
        self.assertEqual(self.srv.uploads['bytes'], self.payload, 'the checked file, not the one now at its path')

    def test_a_file_written_to_after_the_check_makes_no_video(self):
        """0.33.4: the same file, still being written (or replaced in place), before or in the middle of the upload."""
        import agentj.google_api as g
        more = lambda: self.clip.write_bytes(self.payload[:12] + b'another' * 40)
        grown = lambda: self.clip.open('ab').write(b'tail')
        real = g._Reader.read
        for name, between, during in (('rewritten', more, None), ('grown', grown, None), ('in the middle', lambda: None, more)):
            with self.subTest(name):
                self.clip.write_bytes(self.payload)
                self.srv.uploads.pop('bytes', None)
                left = [during] if during else []

                def read(r, k=-1):
                    b = real(r, 20)                      # small pieces: a big film takes many
                    if left and r.left < len(self.payload) - 40:
                        left.pop()()
                    return b
                with mock.patch.object(g._Reader, 'read', read):
                    result = self.upload(between)
                self.assertEqual((result['ok'], result['why'], left), (False, 'file_changed', []), result)
                self.assertNotIn('id', result)
                self.assertLess(len(self.srv.uploads.get('bytes', b'')), len(self.payload))


if __name__ == '__main__':
    import unittest
    unittest.main()
