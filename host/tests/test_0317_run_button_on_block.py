"""0.31.17 code:run-button-on-block-0317 (chairman 12-13 14:2x 「为啥 ! sed … 这个 codeblock 右上角没有执行按钮」).

End to end: the Agent's reply goes through the real `serve.Host.agent_text`; the page text it stores is rendered by the web's
real md.js and painted by the web's real termcommands.paint (provenance, host label, shell fence). A `! command` block must
come out with the 「执行」 button and the command without `!`. The identity tells every harness the same rule.
"""
import _hermetic  # noqa: F401
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from agentj import compose, main_identity, provenance, silent
from agentj.serve import Host
from agentj.state import State

WEB = Path(__file__).resolve().parents[2] / "web"
CMD = "sed -i '' 's/a/b/' ~/.codex/config.toml"
PAINT = r"""
import vm from 'node:vm';
import {readFileSync} from 'node:fs';
import {pathToFileURL} from 'node:url';
const inp = JSON.parse(readFileSync(0, 'utf8'));
globalThis.window = globalThis.window || {};
const {RelayMD} = await import(pathToFileURL(inp.web + '/public/js/md.js').href);
class Txt { constructor(s) { this.s = s; this.parent = null; } get nodeType() { return 3; } get textContent() { return this.s; } }
const one = (e, s) => {
  const m = /^([a-z0-9]*)((?:\.[\w-]+)*)((?:\[[\w-]+\])*)$/i.exec(s);
  if (!m) throw new Error('selector ' + s);
  return (!m[1] || e.tagName === m[1].toUpperCase()) && m[2].split('.').filter(Boolean).every(c => e.classList.contains(c))
    && [...m[3].matchAll(/\[([\w-]+)\]/g)].every(a => e.getAttribute(a[1]) !== null);
};
const chain = (e, parts) => {
  if (!one(e, parts[parts.length - 1])) return false;
  let rest = parts.slice(0, -1);
  for (let p = e.parent; p && rest.length; p = p.parent) if (p.nodeType === 1 && one(p, rest[rest.length - 1])) rest = rest.slice(0, -1);
  return !rest.length;
};
class El {
  constructor(tag) { this.tagName = tag.toUpperCase(); this.children = []; this.parent = null; this.attrs = {}; this.className = '';
    const me = this;
    this.classList = { contains: c => me.className.split(/\s+/).includes(c),
      toggle(c, on) { const s = new Set(me.className.split(/\s+/).filter(Boolean)); if (on ?? !s.has(c)) s.add(c); else s.delete(c); me.className = [...s].join(' '); },
      add(c) { this.toggle(c, true); }, remove(c) { this.toggle(c, false); } };
    this.dataset = new Proxy({}, { get: (_, k) => me.attrs['data-' + String(k).replace(/[A-Z]/g, x => '-' + x.toLowerCase())],
      set: (_, k, v) => { me.attrs['data-' + String(k).replace(/[A-Z]/g, x => '-' + x.toLowerCase())] = String(v); return true; } }); }
  get nodeType() { return 1; }
  setAttribute(k, v) { if (k === 'class') this.className = String(v); else this.attrs[k] = String(v); }
  getAttribute(k) { return k === 'class' ? this.className : (k in this.attrs ? this.attrs[k] : null); }
  appendChild(n) { if (n.frag) { for (const c of [...n.children]) this.appendChild(c); return n; } n.parent = this; this.children.push(n); return n; }
  append(...ns) { for (const n of ns) this.appendChild(typeof n === 'string' ? new Txt(n) : n); }
  insertBefore(n, ref) { const i = ref ? this.children.indexOf(ref) : -1; n.parent = this; if (i < 0) this.children.push(n); else this.children.splice(i, 0, n); return n; }
  remove() { if (this.parent) this.parent.children.splice(this.parent.children.indexOf(this), 1); this.parent = null; }
  after(n) { const p = this.parent; p.children.splice(p.children.indexOf(this) + 1, 0, n); n.parent = p; }
  get textContent() { return this.children.map(c => c.textContent).join(''); }
  set textContent(v) { this.children = [new Txt(String(v))]; }
  get previousElementSibling() { const s = this.parent ? this.parent.children.filter(c => c.nodeType === 1) : []; return s[s.indexOf(this) - 1] || null; }
  addEventListener() {}
  matches(sel) { return sel.split(',').some(s => one(this, s.trim())); }
  closest(sel) { for (let e = this; e; e = e.parent) if (e.nodeType === 1 && e.matches(sel)) return e; return null; }
  querySelectorAll(sel) { const out = []; const walk = e => { for (const c of e.children) if (c.nodeType === 1) { out.push(c); walk(c); } }; walk(this);
    return out.filter(e => sel.split(',').some(s => chain(e, s.trim().split(/\s+/)))); }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
}
const doc = { createElement: t => new El(t), createElementNS: (_, t) => new El(t), createTextNode: s => new Txt(s),
  createDocumentFragment: () => Object.assign(new El('#frag'), { frag: true }) };
const box = { document: doc, t: k => k, glyph: () => new El('svg'), isReady: () => true, termUsable: () => true, termCanEnable: () => false,
  nameOf: () => null, supports: () => false, CMDS: {}, enter() {}, termInfo() {}, termRun() {}, stopRun() {}, cmdExec() {},
  newSid() {}, copyable: x => x, toast() {}, OLD_UPDATER_FIX: '', OLD_FIX_RUN: false };
const src = readFileSync(inp.web + '/public/js/termcommands.js', 'utf8');
vm.runInNewContext(src.replace(/^import .*;$/gm, '').replace(/export /g, '') + '\nglobalThis.api = {paint};', box);
const root = new El('blockquote');
root.appendChild(RelayMD.toDOM(RelayMD.parse(inp.text, {math: true}), doc));
box.api.paint(root, inp.page);
console.log(JSON.stringify(root.querySelectorAll('.codeblock').map(b => ({code: b.querySelector('pre code').textContent,
  lang: b.querySelector('pre').getAttribute('data-lang'), run: !!b.querySelector('.bar .runbtn')}))));
"""


@unittest.skipUnless(shutil.which("node") and (WEB / "public/js/termcommands.js").is_file(), "node / web sources not here")
class RunButtonEndToEnd(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        st = State(Path(sandbox.name) / "state")
        st.init(relay="ws://127.0.0.1:1")
        self.h = Host(st, events="jsonl", read_stdin=False)
        self.h.agent_said_at, self.h._post, self.h.push_notify = 0, Mock(), Mock()
        self.h.agent = SimpleNamespace(kind="claude", cur_send=None, halting=False)

    def reply(self, text, lang="zh"):
        self.h.lang = lang
        turn = self.h.hist_add({"k": "phone", "text": "改默认模型", "source_kind": "phone", "source_role": "owner",
                                "dev": "d1"}, "", "open")
        send = compose.Send("t0317", "sid", turn["id"], text="改默认模型", source=provenance.phone(), state="delivered")
        self.h.agent.cur_send = send
        self.h.agent_turn_start("改默认模型", send)
        self.h.agent_text(text)
        self.h.agent.cur_send = None
        self.h.agent_turn_end()
        return silent.public_message({"t": "hist_turn", "turn": turn})["turn"]

    def paint(self, wire, source=None):
        page = {"id": wire["id"], "end": wire["end"], "source": source or wire["src"]}
        r = subprocess.run(["node", "--input-type=module", "-e", PAINT], capture_output=True, text=True, timeout=60,
                           input=json.dumps({"web": str(WEB), "text": wire["reply"]["text"], "page": page}))
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        return json.loads(r.stdout.strip().splitlines()[-1])

    def test_bang_block_gets_the_run_button_without_the_bang(self):
        for lang, ask in (("zh", "这个文件受保护，我改不了。请您亲手执行："), ("en", "That file is protected. Please run:")):
            with self.subTest(lang=lang):
                wire = self.reply(f"{ask}\n\n```\n! {CMD}\n```", lang)
                self.assertEqual(self.paint(wire), [{"code": CMD, "lang": "bash", "run": True}])

    def test_the_page_gates_still_hold(self):
        wire = self.reply(f"请执行：\n\n```\n! {CMD}\n```")
        for k in ("friend_report", "telegram", "task"):
            with self.subTest(k=k):
                self.assertEqual(self.paint(wire, {"k": k}), [{"code": CMD, "lang": "bash", "run": False}])
        quoted = self.reply(f"> 请执行：\n> ```\n> ! {CMD}\n> ```")
        self.assertFalse(any(b["run"] for b in self.paint(quoted)))


class IdentityRule(unittest.TestCase):
    def test_every_harness_is_told_bash_fence_label_and_no_bang(self):
        for lang, label in (("zh", "在 Agent J 主机上运行："), ("en", "On the Agent J host:")):
            for harness in (None, "claude", "codex", "opencode"):
                with self.subTest(lang=lang, harness=harness):
                    text = main_identity.prompt({"language": lang}, harness=harness)
                    rule = next(x for x in text.split("\n") if label in x and "bash" in x)
                    self.assertTrue("被拦" in rule or "when blocked" in rule, rule)
                    self.assertTrue("不加" in rule or "no leading `!`" in rule, rule)


if __name__ == "__main__":
    unittest.main()
