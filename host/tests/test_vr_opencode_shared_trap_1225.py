"""vr-opencode-shared-trap-1225: three students' phones got no answer while Agent J was attached to their own OpenCode v2.

- a restarted Agent J attaches again although the loaded plugin reports only once (the stand-in never reports here);
- a refused attach names its kind (port, password, session, folder, high-risk warnings) and gives one line back;
- /model and /new give the same line; doctor really asks the server and is red when it cannot attach;
- back in the independent session: our dead plugin in a parent folder goes, and Agent J has its own conversation."""
import _hermetic  # noqa: F401,I001
import asyncio
import os
import pathlib
import re
import socket
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from agentj import doctor, main_opencode_hook as hook, preferences, shared  # noqa: E402
from agentj.agent_opencode2 import OpenCodeV2Agent  # noqa: E402
import test_p63_opencode_shared as p63  # noqa: E402

LINE = "agentj config set agent.session_mode independent && agentj service restart"
MOVE = "mkdir -p ~/coding && agentj config set agent.working_root ~/coding && "


class Attach(p63.OwnerV2):
    test_owner_v2_server_attached_text_cards_desktop_mirror = None
    test_owner_v2_wrong_session_or_risk_layer_refused = None
    test_owner_server_with_a_password_agentj_lacks_says_how_to_hand_it_over = None

    def server(self, port, cwd=None, **env):
        p = subprocess.Popen([sys.executable, str(p63.HERE / "fakeopencode2.py"), "serve", "--port", str(port)], cwd=str(cwd or self.work),
                             env={**{k: v for k, v in os.environ.items() if not k.startswith("OPENCODE_SERVER_")}, **env},
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        p.stdout.readline()
        self.addCleanup(lambda: (p.kill(), p.wait(), p.stdout.close()))
        return p

    def stop_owner(self):
        self.owner.kill()
        self.owner.wait()

    def refused(self, why, before=None, first=True):
        async def script(c):
            if first:
                await c.say("one")
                await c.wait(lambda: "ECHO: one" in c.msgs())
                await c.idle()
            if before:
                before()
            await c.say("two")
            await c.wait(lambda: any(why in m for m in c.msgs()))
            note = next(m for m in c.msgs() if why in m)
            self.assertIn("手机消息没有交给它", note)
            self.assertEqual(note.count(LINE), 1)
            self.assertFalse([m for m in c.msgs() if "无法确认" in m or "ECHO: two" in m])
            self.assertEqual(c.host.agent.readiness()["ready"], False)
        self.run_chain(script)

    def test_attaches_without_hearing_the_plugin_again(self):
        async def script(c):
            await c.say("after agentj service restart")
            await c.wait(lambda: "ECHO: after agentj service restart" in c.msgs())
            await c.idle()
            for name in ("model", "new", "clear"):
                r = await c.host.agent.command(name, "")
                self.assertEqual(r.kind, "error")
                self.assertIn(LINE, r.text)
        self.run_chain(script)

    def test_port_that_no_longer_answers(self):
        self.refused(f"端口 {self.port} 连不上", self.stop_owner)

    def test_another_password(self):
        def swap():
            self.stop_owner()
            self.server(self.port, OPENCODE_SERVER_PASSWORD="made-up-lab-password")
        self.refused("密码不对", swap)

    def test_session_that_is_gone(self):
        def swap():
            self.stop_owner()
            self.server(self.port)
        self.refused("会话不在", swap)

    def test_session_never_named(self):
        self.extra["shared_session_id"] = ""
        self.refused("会话不在", first=False)
        self.assertFalse([r for r in self.requests() if r["m"] != "GET"], "nothing written to the owner's server")

    def test_session_of_another_folder(self):
        other = pathlib.Path(self.tmp.name) / "other"
        other.mkdir()
        self.port = self.extra["shared_opencode_port"] = p63._free_port()
        self.server(self.port, cwd=other)
        self.extra["shared_session_id"] = self.owner_call("POST", "/api/session", {"title": "t"})["data"]["id"]
        self.refused("文件夹不一致", first=False)

    def test_high_risk_warnings(self):
        self.extra["high_risk_warnings"] = True
        self.refused("高危操作提醒", first=False)

    # ---- doctor
    def row(self, **over):
        for k, v in {"session_mode": "shared", "shared_opencode_port": self.port, "shared_session_id": self.owner_sid,
                     "working_root": str(self.work), **over}.items():
            preferences.ensure()
            preferences.path().write_text(preferences.edit(preferences.path().read_text(), "agent." + k, v))
        return doctor.check_agent(self.st)

    def test_doctor_really_attaches(self):
        with mock.patch.object(doctor, "_serve_status", return_value=None):
            self.assertEqual(self.row()["status"], "ok")
            got = self.row(shared_session_id="ses_not_there")
            self.assertEqual((got["status"], got["hint"]), ("fail", LINE))
            self.assertIn("会话不在", got["summary"])
            self.assertEqual(self.row()["status"], "ok")
            self.stop_owner()
            got = self.row()
            self.assertEqual(got["status"], "fail")
            self.assertIn("连不上", got["summary"])

    def test_doctor_and_a_password_only_the_service_has(self):
        self.stop_owner()
        self.server(self.port, OPENCODE_SERVER_PASSWORD="made-up-lab-password")
        for live, want in (({"ready": True, "code": "adapter_ready"}, "ok"), ({"ready": False, "code": "owner_password"}, "fail")):
            with mock.patch.object(doctor, "_serve_status", return_value={"harness_readiness": live}):
                self.assertEqual(self.row()["status"], want)

    def test_doctor_with_a_password_only_this_terminal_has(self):
        self.stop_owner()
        self.server(self.port, OPENCODE_SERVER_PASSWORD="made-up-lab-password")
        with mock.patch.object(doctor, "_serve_status", return_value={"harness_readiness": {"ready": False, "code": "owner_password"}}), \
                mock.patch.dict(os.environ, OPENCODE_SERVER_PASSWORD="made-up-lab-password"):
            self.assertEqual(self.row()["status"], "fail")

    def test_doctor_after_the_server_came_back_without_a_password(self):
        """The service still remembers the refusal of the last message: the next one gets through."""
        with mock.patch.object(doctor, "_serve_status", return_value={"harness_readiness": {"ready": False, "code": "owner_password"}}):
            self.assertEqual(self.row()["status"], "ok")

    def test_the_port_means_nothing_in_the_independent_session(self):
        self.row(session_mode="independent")
        self.assertEqual(self.st.agent_config()["shared_opencode_port"], 0)
        self.row()
        self.assertEqual(self.st.agent_config()["shared_opencode_port"], self.port)


class BackLine(unittest.TestCase):
    def test_a_refused_work_folder_moves_first(self):
        for d, want in ((str(pathlib.Path.home()), MOVE + LINE), ("/", MOVE + LINE), ("/tmp", LINE)):
            self.assertEqual(shared.owner_back({"dir": d}), want)


class LeftPlugin(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(d.cleanup)
        self.home = pathlib.Path(d.name).resolve()
        self.work, self.perm = self.home / "coding", self.home / "perm"
        self.work.mkdir()
        self.perm.mkdir()
        self.new = self.perm / "control-1" / "shared-opencode.sock"

    def left(self, channel):
        hook.install(self.home, channel)
        return self.home / hook.PLUGIN

    def test_ours_with_a_closed_channel_goes(self):
        for name in ("shared-opencode.sock", "control-0/shared-opencode.sock"):
            old = self.left(self.perm / name)
            made = hook.install(self.work, self.new)
            self.assertFalse(old.exists(), name)
            self.assertTrue(made.exists())

    def test_a_live_one_another_instance_and_the_owners_own_stay(self):
        with socket.socket(socket.AF_UNIX) as s:
            s.bind(str(self.perm / "shared-opencode.sock"))
            s.listen()
            old = self.left(self.perm / "shared-opencode.sock")
            hook.install(self.work, self.new)
            self.assertTrue(old.exists(), "somebody listens")
        old = self.left(self.home / "other-seat" / "shared-opencode.sock")
        hook.install(self.work, self.new)
        self.assertTrue(old.exists(), "another instance's")
        text = old.read_text().replace(str(self.home / "other-seat"), str(self.perm))
        old.write_text(text.removeprefix(hook.HEADER))
        hook.install(self.work, self.new)
        self.assertTrue(old.exists(), "not written by Agent J")


class Wording(unittest.TestCase):
    """What the students' Agents read: nothing suggests the shared session, and 接管 / 接手 is not a request for it."""
    def test_install_page_and_skill(self):
        aj = pathlib.Path(__file__).resolve().parents[2]
        self.assertIn("接管 / 接手 Agent J", (aj / "host/agentj/skills/agentj-config/SKILL.md").read_text("utf-8"))
        page = aj / "site/public/install.md"
        if page.is_file():
            text = page.read_text("utf-8")
            self.assertIn("接管 / 接手 Agent J", text)
            for old in ("以后想让手机直接接入", "you mention it once at the handover", "The default `agent.session_mode=shared`",
                        "adds the shared default", "in the default settings (shared session)"):
                self.assertNotIn(old, text)

    # Sentences that send a reader to the shared session for something else, or call it the default. What it is, how the owner
    # chooses it and how to leave it may be written; the change logs of install.md are history.
    LEADS = (r"用共享会话(或|来|去|改|跑|运行)|(切到|切换到|改用|改成|换成)共享会话(模式)?(。|，再|再)", r"(from|in|use|via|through) the shared session( or |\)|;|,? (instead|to (change|run|edit)))",
             r"[Ss]witch to (the )?[Ss]hared session", r"`shared` is the default|session_mode ?= ?\"?shared\"?` is the default|the default session mode \(shared\)")

    def test_nothing_sends_a_reader_to_the_shared_session(self):
        aj = pathlib.Path(__file__).resolve().parents[2]
        files = [p for d in ("site/content/docs", "host/agentj/skills", "host/agentj/identity") for p in (aj / d).rglob("*.md")]
        files += [aj / "host/SHARED_SESSIONS.md", *(aj / "host/agentj").glob("*.py")]
        found = [f"{p.relative_to(aj)}: {m.group(0)}" for p in files if p.is_file()
                 for m in re.finditer("|".join(self.LEADS), p.read_text("utf-8"))]
        self.assertGreater(len(files), 50)
        self.assertEqual(found, [])
        for old in ("改设置时用共享会话或手机「设置」", "change settings from the shared session or the phone's Settings",
                    "(or run it from the shared session)", "`shared` is the default.", "请先在手机设置中切到共享会话模式。"):
            self.assertRegex(old, "|".join(self.LEADS))


class OwnConversation(unittest.TestCase):
    def attach(self, directory, pin=""):
        made = []

        async def request(method, path, body=None):
            if method == "POST":
                made.append(body)
                return 200, {"data": {"id": "ses_new"}}
            return 200, {"data": {"id": path.rsplit("/", 1)[1], "location": {"directory": directory}}}
        a = SimpleNamespace(persist=True, kind="opencode", rules=[], cfg={"dir": "/tmp", "model": None, "shared_pin_owner": pin},
                            client=SimpleNamespace(request=request), record_session=lambda sid: None, meter=lambda **k: None,
                            cur_model=lambda: None, model_name=lambda m: None,
                            host=SimpleNamespace(st=SimpleNamespace(agent_session=lambda k: "ses_old", set_agent_session=lambda k, v: None)))
        asyncio.run(OpenCodeV2Agent._attach(a))
        return a.sid

    def test_kept_only_when_it_is_its_own(self):
        self.assertEqual(self.attach("/tmp"), "ses_old")
        self.assertEqual(self.attach(str(pathlib.Path.home())), "ses_new", "a conversation of another folder")
        self.assertEqual(self.attach("/tmp", "ses_old"), "ses_new", "the terminal's conversation")


if __name__ == "__main__":
    unittest.main()
