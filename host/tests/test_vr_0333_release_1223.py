"""0.33.3: a Google upload has no card any more, so what the card used to show is asked of what Google really receives."""
import _hermetic  # noqa: F401
import os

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


if __name__ == '__main__':
    import unittest
    unittest.main()
