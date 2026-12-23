"""vr-cloud-small-pack2-1223 #3: the id of a finished Google action, read from what gog 0.43.0 really prints.

gog v0.43.0 (openclaw/gogcli, the pinned version): internal/cmd/drive_upload.go writes `{"file": {"id", "name", …}}`;
internal/cmd/gmail_compose.go `gmailMessageResultJSON` writes `{"messageId", "threadId", "from"}`. The stand-in in
test_p436_google_all prints an older flat `{"id": …}`: that shape stays readable (its own tests and `test_the_older_flat_shape`).
"""
import _hermetic  # noqa: F401
import unittest
from unittest import mock

import test_p436_google_all as p436

SENT = '{{"id": "m1", "threadId": "t1"}}'
UPLOADED = '{{"id": "f1", "name": "x"}}'
REAL_SENT = '{{"messageId": "m43", "threadId": "t43", "from": "o@example.org"}}'
REAL_UPLOADED = '{{"file": {{"id": "f43", "name": "notes.txt", "mimeType": "text/plain", "size": "12"}}}}'


class Ids(p436.Base):
    api_framed, framed_host = p436.GogUse.api_framed, p436.GogUse.framed_host

    def ids(self, sent, uploaded):
        self.assertTrue(SENT in p436.FAKE and UPLOADED in p436.FAKE)
        with mock.patch.object(p436, "FAKE", p436.FAKE.replace(SENT, sent).replace(UPLOADED, uploaded)):
            (self.fake / "gog").write_text(p436.FAKE.format(py=p436.sys.executable))
        self.sent = []
        self.full("gmail-send")
        self.full("drive-file")
        doc = self.work / "notes.txt"
        doc.write_text("plain notes\n")
        host = self.framed_host(p436.ALLOW)
        return (self.api_framed(host, op="gmail_send", to=["friend.p436@example.org"], subject="Hi", body="Hello"),
                self.api_framed(host, op="drive_upload", file=str(doc)))

    def test_gog_0_43_0(self):
        self.assertEqual(self.ids(REAL_SENT, REAL_UPLOADED),
                         ({"ok": True, "id": "m43"}, {"ok": True, "id": "f43", "name": "notes.txt"}))

    def test_the_older_flat_shape(self):
        self.assertEqual(self.ids(SENT, UPLOADED), ({"ok": True, "id": "m1"}, {"ok": True, "id": "f1", "name": "x"}))


if __name__ == "__main__":
    unittest.main()
