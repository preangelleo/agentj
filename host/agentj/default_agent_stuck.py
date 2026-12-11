"""R-0109 R15: Default Agent stuck verdict from host facts + one report card; see ARCHITECTURE R-0109 R14/R15."""
import asyncio
import time

FAILS, IDLE = 3, 1800
STEP = {'zh': {'install': '安装', 'login': '登录', 'switch': '切换主力', 'doctor': '自检', 'manual': '接入', 'later': '先用免费模型'},
        'en': {'install': 'install', 'login': 'sign-in', 'switch': 'switch main AI', 'doctor': 'self-check',
               'manual': 'connect', 'later': 'free model'}}
TEXT = {'zh': ('默认助手卡住了：{s}{why}。试过：', '现在：{sig} · 预计恢复：{eta}', '未知，等你选下一步',
               '以下是将发给 Agent J 客服的反馈草稿（你点「发给客服」才发出）：',
               (('再试一次', '从这一步重新来'), ('先这样', '主力先用 OpenCode 免费模型，默认助手退回待命'),
                ('发给客服', '把上面的草稿发给 Agent J 客服'), ('不用了', '不发送，关掉这张卡')),
               {'repeated': '（同一步失败 3 次）', 'idle': '（30 分钟没有进展）'}),
        'en': ('The Default Agent is stuck: {s}{why}. Tried:', 'Now: {sig} · expected recovery: {eta}',
               'unknown, waiting for your choice', 'Feedback draft for Agent J support (sent only when you tap Send):',
               (('Try again', 'Redo this step'), ('Leave it', 'Main AI uses the OpenCode free model; the Default Agent '
                'stands by'), ('Send', 'Send the draft above to Agent J support'), ('No thanks', 'Not sent; close')),
               {'repeated': ' (same step failed 3 times)', 'idle': ' (no progress for 30 min)'})}
ACTS = (None, 'retry', 'later', 'send', 'close')


class Tracker:
    """feed(step, ok, code): ok=True only when a host fact changed (installed, signed in, switched, doctor done);
    False = host error code or no change. wait() = waiting on the owner (not idle)."""
    def __init__(self, clock=time.time):
        self.clock, self.tried = clock, []
        self.reset()

    def reset(self):
        self.step, self.fails, self.why, self.last, self.reported = None, 0, None, self.clock(), False

    def wait(self):
        self.last = self.clock()

    def feed(self, step, ok, code=''):
        from .privacy import owner_text
        from .text import clean_line
        self.tried = (self.tried + [('✓ ' if ok else '✗ ') + clean_line(owner_text(step + (': ' + code if code else '')), 90)])[-5:]
        if ok:
            self.step, self.fails, self.last = step, 0, self.clock()
        else:
            self.fails = self.fails + 1 if step == self.step else 1
            self.step = step

    def stuck(self):
        if self.reported:
            return None
        return 'repeated' if self.fails >= FAILS else 'idle' if self.clock() - self.last >= IDLE else None


def _lang(host):
    return 'en' if str(getattr(host, 'lang', 'zh')).startswith('en') else 'zh'


def draft(tr, why, sig=None):
    return '\n'.join(['Agent J Default Agent install session stuck (%s) at step %s, signal %s' % (
        why, tr.step, (sig or {}).get('signal') or '?'), *tr.tried])


def card(tr, why, body_text, lang='zh', sig=None):
    head, now, unknown, fb, opts, whys = TEXT[lang]
    at = (sig or {}).get('retry_at')
    eta = time.strftime('%m-%d %H:%M', time.localtime(at)) if at else unknown
    s = sig or {}
    body = [head.format(s=STEP[lang].get(tr.step, tr.step or '?'), why=whys[why]), *tr.tried,
            now.format(sig=' '.join(x for x in (s.get('signal'), s.get('reason')) if x) or '?', eta=eta)]
    return [{'q': body[0], 'h': '\n'.join(body[1:]) + '\n\n' + fb + '\n' + body_text, 'm': False,
             'o': [{'l': l, 'd': d} for l, d in opts]}]


def _send(host, text):
    import io
    from . import support
    return support.run_send('report', text, wait=0, st=host.st, out=io.StringIO())


async def report(host, tr, sig=None, *, send=None):
    """At most one card per stuck episode. → 'retry' | 'later' | 'send' | 'close' | None. Feedback leaves only on 'send'."""
    why = tr.stuck()
    if not why:
        return None
    tr.reported = True
    body = draft(tr, why, sig)             # one string: what the owner saw is what is sent
    qs = card(tr, why, body, _lang(host), sig)
    decision, picks = await host.question(qs, None, task='default-agent', keep=True)
    pick = picks[0] if decision == 'answer' and picks else None
    act = ACTS[pick[0]] if isinstance(pick, list) and len(pick) == 1 and pick[0] in (1, 2, 3, 4) else None
    host.st.log('default_agent_stuck', reason=why, result=act or decision)
    if act == 'send':
        from .support import SupportError
        try:
            await asyncio.to_thread(send or _send, host, body)
        except SupportError:
            host.agent_notice('反馈未送达，可稍后再试。' if _lang(host) == 'zh' else 'Feedback not delivered; try again later.')
    elif act == 'retry':
        tr.reset()
    return act
