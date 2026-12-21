"""Native questions in owner turns: who counts as the owner, safe display and the fallback notice. Permission prompts are answered by the tunnel (0.33.0), never relayed as a card."""
from __future__ import annotations

import json
import re

from . import approval_offlist, privacy


def owner(agent):
    host = getattr(agent, 'host', None)
    return (host is not None and getattr(host, 'agent', None) is agent and not getattr(agent, 'research', False)
            and not getattr(agent, 'cfg', {}).get('_workflow_ceo') and approval_offlist.source(host)['trust'] == 'owner')


def display(value):
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, separators=(',', ':'))


# Protect short JSON credentials and query arguments that owner-mode link
# rendering intentionally preserves in ordinary chat. Never echo their values.
_PRIVATE = re.compile(
    r"""(?ix)(?:^|[?&;\s,{\[\x22'])(?:[a-z0-9_-]*[_-])?"""
    r"""(?:token|secret|password|passwd|api[_-]?key|access[_-]?token|authorization|cookie|signature|sig)"""
    r"""[\x22']?\s*[:=]\s*[^\s,}\]]+"""
)


def safe_text(text):
    if _PRIVATE.search(text.replace(chr(92), '')) or privacy.secret_at(text, {'agentj_access_code'}):
        return '[redacted]'
    masked, hits = privacy.redact_with_report(text, owner=True)
    return masked if set(hits) - {'home_path'} else text


def safe_card(card):
    text = display(card)
    return not privacy.credentials(text) and safe_text(text) == text


def fallback(agent, text):
    """No key binding when the signed card cannot represent a native prompt."""
    agent.local_only(safe_text(text))


