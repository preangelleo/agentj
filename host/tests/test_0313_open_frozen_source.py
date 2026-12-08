"""0313-open ruling 9 (g10): a system / same-host native order must keep recognising its own frozen origin.

The order's origin is written by order_host from the host-held source (`provenance.system()` / `SameHost`) into the
host-private `orders/<id>/events.jsonl`, and read back by the native order facade as a plain dict. Since c2da9e292b
`provenance.normalize` refuses plain system / same-host dicts as authority (correct), which made `frozen_source`
false for every system / same-host order: `live()` never held, every tool request of such an order was denied.
The fix compares the record with the parent class frozen beside it and grants nothing: a recorded system source is
still never the owner, a mismatching or reshaped record is still not frozen.
Synthetic only: fake HOME / TMPDIR, no harness, no network."""
import _hermetic  # noqa: F401
import os
from pathlib import Path
import tempfile
import unittest

from agentj import provenance
from agentj.core import native_order, orders

BRIEF = {'goal': 'offline', 'scope': {'write': ['result.txt']}, 'verify': ['offline'], 'timebox': 1, 'report': 'head'}


class FrozenRecordedOrigin(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ['TMPDIR'])
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.project = self.root / 'project'
        self.project.mkdir()

    def order(self, source_class, source, origin='task', kind='task'):
        parent = {'kind': kind, 'session': 'synthetic-session', 'harness': 'core'}
        if kind == 'task':
            parent['source_class'] = source_class
        o = orders.create(project=str(self.project), prompt_text='synthetic', brief=BRIEF, title='', parent=parent,
                          origin=origin, st_root=self.root / 'state', allowed_roots=[str(self.project)])
        o.event('origin', parent=parent, source=source, available_root=str(self.project), owner_dispatch=False)
        o = orders.get(o.id, self.root / 'state')            # read back from disk, as NativeOrder Host does
        recorded = next(e['source'] for e in o.events() if e['ev'] == 'origin')
        self.assertIs(type(recorded), dict)                     # the record is plain JSON, not a host-held token
        return o, recorded

    def test_system_order_record_is_frozen(self):
        o, recorded = self.order('system', provenance.system())
        self.assertEqual(recorded, {'kind': 'system', 'role': 'owner'})
        self.assertIs(native_order.frozen_source(o, recorded), True)
        # the record grants nothing: a plain system dict is neither the owner nor a normalised system source
        self.assertIs(provenance.is_owner(recorded), False)
        self.assertEqual(provenance.normalize(recorded), {'kind': 'unknown', 'role': 'group'})

    def test_system_resume_record_is_frozen(self):
        o, _ = self.order('system', provenance.system())
        o.event('resume_source', source=provenance.system())
        o = orders.get(o.id, self.root / 'state')
        last = next(e['source'] for e in reversed(o.events()) if e['ev'] in ('origin', 'resume_source'))
        self.assertIs(native_order.frozen_source(o, last), True)

    def test_same_host_order_record_is_frozen(self):
        o, recorded = self.order('same_host', provenance.SameHost(kind='same_host', role='peer', unit='agentj-unit'))
        self.assertIs(native_order.frozen_source(o, recorded), True)

    def test_mismatch_or_reshaped_record_is_not_frozen(self):
        o, _ = self.order('system', provenance.system())
        for bad in ({'kind': 'same_host', 'role': 'peer', 'unit': 'x'}, {'kind': 'system', 'role': 'group'},
                    {'kind': 'system', 'role': 'owner', 'extra': 1}, {'kind': 'system'}, {'kind': 'unknown', 'role': 'group'},
                    {'kind': 'scheduled_task', 'role': 'task'}, None, 'system'):
            self.assertIs(native_order.frozen_source(o, bad), False, bad)
        h, _ = self.order('same_host', provenance.SameHost(kind='same_host', role='peer', unit='u'))
        for bad in ({'kind': 'system', 'role': 'owner'}, {'kind': 'same_host', 'role': 'owner', 'unit': 'u'},
                    {'kind': 'same_host', 'role': 'peer', 'unit': 'u', 'otg_resume': 'x'}):
            self.assertIs(native_order.frozen_source(h, bad), False, bad)

    def test_owner_turn_order_needs_owner_record(self):
        o, recorded = self.order(None, provenance.phone(), origin='owner_turn', kind='owner_turn')
        self.assertIs(native_order.frozen_source(o, recorded), True)
        self.assertIs(native_order.frozen_source(o, {'kind': 'system', 'role': 'owner'}), False)


if __name__ == '__main__':
    unittest.main()
