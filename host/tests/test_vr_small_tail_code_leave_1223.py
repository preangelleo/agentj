"""vr-cloud-small-tail-1223, item 5: `agentj unlink` of a host added with the 8-character code also tells the account page —
offline it waits on disk, it is delivered after a reconnect or a restart, and never twice. Real CLI and real serve against
the fake control plane, whose `/v1/host/seat-leave` here knows `code_host` like dashboard/src/code_leave.ts."""
import _hermetic  # noqa: F401,I001
import asyncio
import json
import os
import pathlib
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from http.server import ThreadingHTTPServer
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]
import fakecp  # noqa: E402
from agentj import cloud  # noqa: E402
from agentj.state import State  # noqa: E402
from test_seat import OwnerUV, new_code  # noqa: E402

OLD, NEW = "A" * 22, "B" * 22


class Cloud(fakecp.FakeCP):
    """A control plane that can go away and come back on the same port. `hosts`: code-bound host id → bound?"""

    def __init__(self):
        super().__init__()
        self.hosts, self.notices, self.script = {OLD: True}, [], []
        self.knows = True                    # False = a server older than this change: 400 for the unknown key
        self.port = self.httpd.server_address[1]
        self.serving = False

    def up(self):
        if self.thread.ident is not None or self.httpd is None:
            self.httpd = ThreadingHTTPServer(("127.0.0.1", self.port), self.handler)
            self.httpd.daemon_threads = True
            self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.handler = self.httpd.RequestHandlerClass
        self.thread.start()
        self.serving = True

    def down(self):
        self.handler = self.httpd.RequestHandlerClass
        if self.serving:
            self.httpd.shutdown()
        self.httpd.server_close()
        if not self.serving:
            self.httpd = None
        self.serving = False

    def __enter__(self):
        self.up()
        return self

    def __exit__(self, *a):
        if self.serving:
            self.down()

    def verify(self, ctx, raw, ctype):
        known = {**fakecp.OPTIONAL, **({"seat_leave": {"code_host"}} if self.knows else {})}
        with mock.patch.object(fakecp, "OPTIONAL", known):
            return super().verify(ctx, raw, ctype)

    def handle(self, path, inner):
        if path != "/v1/host/seat-leave" or "code_host" not in inner:
            return super().handle(path, inner)
        with self.lock:
            self.notices.append(inner)
            step = self.script.pop(0) if self.script else None
            if step == "lost":                                       # done, but the answer never arrives as one
                self.hosts[inner["code_host"]] = False
                return 502, {}
            if isinstance(step, tuple):
                return step
            if inner["code_host"] not in self.hosts:
                return 404, {"error": "not_found"}
            self.hosts[inner["code_host"]] = False
            return 200, {"status": "left"}


class CodeLeave(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="aj-cl-", dir="/tmp")
        self.env = {**os.environ, "AGENTJ_STATE_DIR": self.dir, "PYTHONPATH": str(HERE.parent)}
        self.env.pop("AGENTJ_API_URL", None)
        self.st = State(pathlib.Path(self.dir))
        self.st.init(relay="ws://127.0.0.1:1")
        self.procs = []

    def tearDown(self):
        for p in self.procs:
            self.stop(p)
        shutil.rmtree(self.dir, ignore_errors=True)

    def agentj(self, *args):
        return subprocess.run([sys.executable, "-m", "agentj.cli", *args], cwd=HERE.parent, env=self.env,
                              capture_output=True, text=True, timeout=90, input="")

    def link(self, cp, host_id=OLD, via="code"):
        cloud.write_cloud(self.st, {"api": cp.url, "host_id": host_id, "tenant": {"slug": "acme-co", "name": "Acme"},
                                    "linked_at": 1, "last_seq": 0, "via": via})

    def unlink(self):
        with OwnerUV(self.st):
            r = self.agentj("unlink")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(self.st.cloud_path.exists(), "the owner's unlink always happens")
        return r.stdout

    def waiting(self):
        p = self.st.root / "code_leave_pending.json"
        return [r["host_id"] for r in json.loads(p.read_text())] if p.exists() else []

    def serve(self):
        p = subprocess.Popen([sys.executable, "-m", "agentj.cli", "serve", "--events", "jsonl", "--no-stdin"], cwd=HERE.parent,
                             env=self.env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.procs.append(p)
        return p

    def stop(self, p):
        if p.poll() is None:
            p.send_signal(signal.SIGTERM)
            try:
                p.wait(20)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()

    def until(self, what, secs=40):
        end = time.monotonic() + secs
        while time.monotonic() < end:
            if what():
                return True
            time.sleep(.05)
        return False

    def test_online_unlink_tells_the_account_page_once(self):
        with Cloud() as cp:
            self.link(cp)
            out = self.unlink()
            self.assertEqual(cp.hosts, {OLD: False})
            self.assertEqual([set(n) for n in cp.notices], [{"v", "t", "channel", "ts", "code_host"}])
            self.assertIn("已经把这台Agent J 主机移出账号 acme-co", out)
            self.assertNotIn("还要在账号后台里", out)
            self.assertEqual(self.waiting(), [])
            # again: no link, nothing to tell
            self.unlink()
            self.assertEqual(self.agentj("login", "--api", cp.url, "--seat", new_code(), "--name", "X").returncode != 0, True)
            self.assertEqual(len(cp.notices), 1)

    def test_offline_unlink_waits_on_disk_and_a_restarted_serve_delivers_it_once(self):
        cp = Cloud()
        cp.down()
        self.link(cp)
        out = self.unlink()
        self.assertIn("会自动补发", out)
        self.assertEqual(self.waiting(), [OLD])
        self.assertEqual(os.stat(self.st.root / "code_leave_pending.json").st_mode & 0o777, 0o600)
        with cp:
            p = self.serve()
            self.assertTrue(self.until(lambda: not self.waiting()), "serve delivers it after a restart")
            self.assertEqual((cp.hosts, len(cp.notices)), ({OLD: False}, 1))
            self.stop(p)
            self.stop(self.serve_until_up())
            self.assertEqual(len(cp.notices), 1, "another restart sends nothing")

    def serve_until_up(self):
        p = self.serve()
        self.assertTrue(self.until(lambda: self.st.sock_path.exists()))
        time.sleep(2)
        return p

    def test_a_running_serve_delivers_it_when_the_network_is_back(self):
        from agentj import code_leave
        cp = Cloud()
        cp.down()
        self.link(cp)

        async def run():
            host = types.SimpleNamespace(st=self.st, stopping=asyncio.Event())
            with mock.patch.multiple(code_leave, EVERY=.05, CAP=.2):
                task = asyncio.create_task(code_leave.loop(host))
                await asyncio.sleep(.2)                              # still linked: nothing to say
                self.assertEqual(await asyncio.to_thread(code_leave.unlink, self.st, cloud.read_cloud(self.st)), "queued")
                await asyncio.sleep(.6)
                self.assertEqual(self.waiting(), [OLD])
                cp.up()
                self.assertTrue(await asyncio.to_thread(self.until, lambda: not self.waiting(), 10))
                await asyncio.sleep(.5)
                host.stopping.set()
                await task
        try:
            asyncio.run(run())
        finally:
            cp.__exit__()
        self.assertEqual((cp.hosts, len(cp.notices)), ({OLD: False}, 1))

    def test_every_other_answer_keeps_it_and_a_lost_one_is_asked_again(self):
        from agentj import code_leave
        with Cloud() as cp:
            self.link(cp)
            cp.script = [(500, {"error": "internal"})]
            self.assertIn("会自动补发", self.unlink())
            for step in ((429, {"error": "rate_limited"}), (503, {}), (404, {}), (200, {}), (401, {"error": "stale"}), "lost"):
                cp.script = [step]
                self.assertNotIn(code_leave.flush(self.st)[OLD], code_leave.DONE, step)
                self.assertEqual(self.waiting(), [OLD], step)
            cp.knows = False                                         # deployed host first, account page later
            self.assertEqual(code_leave.flush(self.st), {OLD: "http_4xx"})
            self.assertEqual(self.waiting(), [OLD])
            cp.knows = True
            self.assertEqual(code_leave.flush(self.st), {OLD: "left"})
            self.assertEqual((self.waiting(), code_leave.flush(self.st)), ([], {}))
            # the account page has no such binding: nothing to wait for either
            self.link(cp, NEW)
            out = self.unlink()
            self.assertIn("没有找到这台主机的绑定", out)
            self.assertIn("请主人打开账号页核对", out)
            self.assertNotIn("已经把这台Agent J 主机移出账号", out)
            self.assertNotIn("Removed this Agent J host", out)
            self.assertEqual(self.waiting(), [])

    def test_repeated_and_simultaneous_triggers_send_one_notice_and_never_the_current_binding(self):
        from agentj import code_leave
        with Cloud() as cp:
            cp.script = [(500, {})]
            self.link(cp)
            self.unlink()
            self.link(cp)                                            # the same binding again (killed between the two steps)
            self.assertEqual((code_leave.flush(self.st), code_leave.waiting(self.st)), ({}, False))
            cp.script = [(500, {})]
            self.unlink()
            self.assertEqual(self.waiting(), [OLD], "one row for one binding")
            before = len(cp.notices)
            many = [subprocess.Popen([sys.executable, "-c", "from agentj import code_leave; from agentj.state import State; code_leave.flush(State())"],
                                     cwd=HERE.parent, env=self.env) for _ in range(4)]
            many += [threading.Thread(target=code_leave.flush, args=(self.st,)) for _ in range(4)]
            for m in many[4:]:
                m.start()
            for m in many[4:]:
                m.join(30)
            self.assertEqual([m.wait(30) for m in many[:4]], [0] * 4)
            self.assertEqual(len(cp.notices) - before, 1)
            self.assertEqual(self.waiting(), [])

    def test_login_sends_what_is_waiting_first_and_a_newer_binding_is_left_alone(self):
        with Cloud() as cp:
            code = new_code()
            cp.seat_tokens.add(code)
            cp.script = [(500, {})]
            self.link(cp)
            self.unlink()
            r = self.agentj("login", "--api", cp.url, "--seat", code, "--name", "Next")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual([n["code_host"] for n in cp.notices], [OLD, OLD])
            self.assertEqual((cp.hosts, self.waiting()), ({OLD: False}, []))
            self.assertEqual(cloud.read_cloud(self.st)["host_id"], "h_seat")

    def test_without_the_owners_verification_nothing_is_said_and_a_full_disk_still_unlinks(self):
        with Cloud() as cp:
            self.link(cp)
            with OwnerUV(self.st, ok=False):
                self.assertEqual(self.agentj("unlink").returncode, 1)
            self.assertEqual((cp.notices, self.waiting(), self.st.cloud_path.exists()), ([], [], True))
            from agentj import code_leave
            link = cloud.read_cloud(self.st)
            with mock.patch.object(State, "write_private", side_effect=OSError(28, "full")):
                self.assertEqual(code_leave.unlink(self.st, link), "left")
            self.assertEqual((cp.hosts, self.st.cloud_path.exists()), ({OLD: False}, False))


if __name__ == "__main__":
    unittest.main()
