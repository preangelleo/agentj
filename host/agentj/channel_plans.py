"""Host-only plan inventory; public rows contain identifiers, never credentials.

Saved provider profiles are selected without changing the main native config.
"""
from __future__ import annotations
from . import provider_profiles as profiles
from .channel_avatar import KINDS as EXECUTORS


def profile_available(row):
    try:
        raw = profiles.secure_read(profiles.profile(row['id']) / 'key', 16384)
        return bool(raw.strip()) and not any(chr(c).isspace() for c in raw.strip())
    except (OSError, ValueError, KeyError):
        return False


def discover(detected, saved):
    installed = {r['name'] for r in detected['harnesses'] if r.get('installed') and r.get('supported')}
    out = [{'id':r['name'], 'kind':r['name'], 'config':{'kind':r['name']}}
           for r in detected['harnesses'] if r['name'] in installed and r['name'] in EXECUTORS and r.get('logged_in') is True]
    for name, label in (('kimi','Kimi Code'), ('qwen','Qwen Code'), ('dsh','DeepSeek Harness')):
        if name in installed:
            out.append({'id':name, 'kind':name, 'selectable':False, 'why':'harness_unavailable',
                        'label':{'zh':label + '：暂不支持，请使用已有服务商套餐',
                                 'en':label + ': not supported yet; use a saved provider profile'}})
    for row in saved:
        if row.get('harness') in EXECUTORS and row.get('harness') in installed and profile_available(row):
            kind = row['harness']
            model = row['id'] + '/' + row['model'] if kind == 'opencode' else row['model']
            out.append({'id':'profile:' + row['id'], 'kind':kind,
                        'config':{'kind':kind, 'model':model, 'channel_profile':row['id']}})
    return out


def inventory():
    from . import harness
    try:
        saved = profiles.listing()
    except (OSError, ValueError):
        saved = []
    detected = harness.detect()
    rows = discover(detected, saved)
    if any(r['name'] == 'opencode' and r.get('installed') and r.get('supported') for r in detected['harnesses']):
        from .binaries import resolve
        from .channel_free import option
        rows.append(option(resolve('opencode')['path']))
    return rows
