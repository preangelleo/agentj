"""Full access preserves launch provenance and audit source on its ordinary no-card branch."""
import _hermetic  # noqa: F401
import json
from agentj import provenance
from agentj.compose import Send
from test_p551_confirm_levels import Base

class Metadata(Base):
    def done(self):
        return [json.loads(s) for s in (self.st.root/'host.log').read_text().splitlines() if json.loads(s).get('ev')=='ask_done'][-1]

    def assert_read_only_audit(self, source):
        done = self.done()
        self.assertEqual((done['source_type'], done['trust']), (source, 'host_read'))
        self.assertEqual((done['decision'], done['reason'], done['card']),
                         ('allow', 'off_list_read', False))
        audit = self.last()
        self.assertEqual((audit['id'], audit['source'], audit['decision'], audit['reason']),
                         (done['id'], source, 'allow', 'off_list_read'))
        self.assertFalse(self.cards())

    def test_avatar_ordinary_auto_keeps_avatar_audit_source(self):
        self.harness()
        res=self.ask('pwd', avatar='email')
        self.assertEqual(res['behavior'],'allow')
        self.assert_read_only_audit('avatar')

    def test_system_ordinary_auto_keeps_system_audit_source(self):
        self.harness()
        self.host.agent.cur_send=Send('system','system',1,source=provenance.system())
        res=self.ask('pwd')
        self.assertEqual(res['behavior'],'allow')
        self.assert_read_only_audit('host_system')
