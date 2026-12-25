"""Trusted package migrations; user config never supplies code or migration paths.
Each transformation must be idempotent, touch only necessary spans, and preserve
unknown old fields until its own transformation has converted them. Successful
markers follow validation and all writes. Run while serve is stopped.
"""
import json
import os
from . import isolation
from . import preferences as p
from .state import State, _write_private
from .state_present import _present

# Version 1 starts with sparse overrides. No older public JSON5 format existed.
def _sparse_v1(raw):
    p.parse(raw)
    return raw

def _tts_successor(raw):
    # Exact former factory value only. Snapshot/custom models and non-OpenAI choices survive.
    doc = p.parse(raw)
    if p.get(doc, 'voice.tts.provider', 'openai') == 'openai' and p.get(doc, 'voice.tts.model') == 'gpt-4o-mini-tts':
        return p.edit(raw, 'voice.tts.model', 'gpt-realtime-2.1-mini')
    return raw

def _keep_shared(raw, ctx=None):
    if not (ctx or {}).get('legacy_shared'):
        return raw
    if p.get(p.parse(raw), 'agent.session_mode') is not None:
        return raw
    return p.edit(raw, 'agent.session_mode', 'shared')
_keep_shared.wants_ctx = True

def _hot_action(raw):
    # The corner button's former factory value, also as 「恢复默认」 wrote it. Any other choice survives; choosing it again later stays.
    v = p.get(p.parse(raw), 'ui.card_hot_action')
    return p.edit(raw, 'ui.card_hot_action', 'pending') if v in ('web-page-report', '/web-page-report') else raw

MIGRATIONS = (("202610040001", _sparse_v1), ("202610050047", _tts_successor), ("202610120174", _keep_shared),
              ("202612241224", _hot_action), (isolation.MIGRATION, None))

def run(st=None, *, pending=False):
    st = st or State()
    directory = st.root / 'config-migrations'
    remaining = [(name, fn) for name, fn in MIGRATIONS if not _present(directory / (name+'.json'))]
    if pending:
        return {'ok': True, 'pending': [name for name, _ in remaining], 'version': 1}
    with p.write_lock(st, via_host=False):    # needs a stopped host, so nobody can write for a sandboxed caller
        # Another process may have completed the migration while we waited.
        remaining = [(name, fn) for name, fn in MIGRATIONS if not _present(directory / (name+'.json'))]
        if not remaining:
            return {'ok': True, 'pending': [], 'applied': [], 'version': 1}
        from .names import ctl_call, ServeBusy
        try:
            live = ctl_call(st, {'cmd':'config_revision'}, 5) if st.exists() else None
        except ServeBusy:
            raise p.ConfigError('/', 'stop serve before configuration migration; host did not acknowledge', code=3) from None
        if live is not None:
            raise p.ConfigError('/', 'stop serve before configuration migration, then restart and doctor', code=3)
        from . import session_choice
        ctx = {'legacy_shared': session_choice.legacy_shared(st)}  # before this run creates config-migrations/
        p.ensure()
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(directory,0o700)
        applied = []
        for name, transform in remaining:
            old = p.path().read_bytes()
            good = p.runtime(st)
            oldgood = good.read_bytes() if _present(good) else None
            choice_file = isolation.choice_path(st)
            old_choice = choice_file.read_bytes() if name == isolation.MIGRATION and _present(choice_file) else None
            marker = directory/(name+'.json')
            try:
                choice = None
                if name == isolation.MIGRATION:
                    doc = p.parse(old.decode())
                    choice = isolation.choice(st) or isolation.install_choice(st, doc)
                    new = old.decode() if choice["fresh"] else p.edit(old.decode(), isolation.KEY, choice["value"])
                else:
                    new = transform(old.decode(), ctx) if getattr(transform, 'wants_ctx', False) else transform(old.decode())
                candidate = p.validate(p.parse(new))
                if choice is not None:
                    p.put(candidate, isolation.KEY, choice["value"])
                if new.encode() != old or choice is not None:
                    # History and last-good are durable before the override changes.
                    # Runtime capabilities are checked by the next serve startup.
                    p.commit_files(st, new, candidate, isolation_record=choice)
                    if name == session_choice.LEGACY_MIGRATION:
                        session_choice.record(st, 'shared', 'migration')
                _write_private(marker, json.dumps({'id':name,'version':1}).encode())
            except Exception:
                # No live host exists, so restoring disk also restores effective state.
                _write_private(p.path(), old)
                if oldgood is None:
                    good.unlink(missing_ok=True)
                else:
                    _write_private(good, oldgood)
                if name == isolation.MIGRATION:
                    if old_choice is None:
                        choice_file.unlink(missing_ok=True)
                    else:
                        _write_private(choice_file, old_choice)
                marker.unlink(missing_ok=True)
                raise
            applied.append(name)
        return {'ok': True, 'pending': [], 'applied': applied, 'version': 1}
