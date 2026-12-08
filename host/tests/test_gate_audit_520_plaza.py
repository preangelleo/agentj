"""#520 independent QA: signed Full access uses parent authority; a plaza secret scope keeps the plain signed card
(chairman 2026-12-07: no UV for plaza packages)."""
import _hermetic  # noqa: F401
import asyncio
from unittest import mock

from agentj import approval_level, approvals, market, plaza_host, plaza_perms, preferences, provenance
from agentj.compose import Send
from test_plaza_install_card import CardFixture


class PlazaFullAccess520(CardFixture):
    # The request reaches serve as the control socket loop runs it: inside the owner's live application-ingress frame
    # (0.30.0, 4676679f3a: a plaza allow counts only while application_ingress.allowed(host); see CardFixture.INGRESS).
    INGRESS = "owner"

    def test_full_install_has_no_card_and_no_new_signature_claim(self):
        # Contract changed on purpose, toward the card: 0.30.0 (4676679f3a) removed the #520 level_harness inherited
        # grant from plaza_perms._signed_card (ADR-0300: an ordinary receipt carries no delegation grant; package receipts
        # cannot invent permission grants), and 0.30.19 (4c4228a208) put `agentj plaza` on approval_offlist.CARD_LIST:
        # Full access asks the one signed card like every level (ARCHITECTURE: "full / harness levels ... cannot grant
        # new plaza permissions"). The signed Full-access switch exists but is not borrowed.
        self.harness()
        self.assertEqual(approval_level.level_grant(self.st), 'synthetic-switch')
        self.package()
        rc, text = self.install_flow()
        self.assertEqual(rc, 0, text)
        self.assertEqual(len(self.cards()), 1)
        self.assertEqual(self.cards()[-1]['tool'], 'agentj plaza')
        self.assertNotIn('inherited', self.replies[-1])
        self.assertNotIn('parent_grant', self.replies[-1])
        self.assertEqual(self.replies[-1]['device'], self.phone.did)
        self.assertNotIn('no new signature requested', text)
        self.assertIn('on the phone (signed)', text)
        saved = market.read_installed(self.st)[-1]['perm_grant']
        self.assertNotIn('inherited', saved)
        self.assertNotIn('parent_grant', saved)
        self.assertEqual(saved['device'], self.phone.did)
        self.assertEqual(approvals.read_log(self.st)[-1]['reason'], 'device')
        self.assertEqual(approvals.check_record(self.st, approvals.read_log(self.st)[-1]), 'ok')

    def test_standard_keeps_signed_card(self):
        self.host.preferences = preferences.validate({'approval': {'level': 'standard'}})
        self.package()
        rc, text = self.install_flow()
        self.assertEqual(rc, 0, text)
        self.assertEqual(len(self.cards()), 1)
        self.assertNotIn('inherited', self.replies[-1])

    def test_standard_wrong_signature_cannot_install(self):
        self.host.preferences = preferences.validate({'approval': {'level': 'standard'}})
        self.package()
        rc, text = self.install_flow('wrong_digest')
        self.assertEqual(rc, market.EXIT_PERMISSION, text)
        self.assertEqual(market.read_installed(self.st), [])
        self.assertEqual(len(self.cards()), 1)

    def test_new_secret_scope_gets_no_uv_under_full(self):
        # 董事长 2026-12-07 19:57 决定（经贾维斯）：广场包要密钥不弹 Face ID，安全放在广场审核 —
        # 「只要他都是正常的业务逻辑……就不要谈这个指纹了」.
        # A package granted a secret keeps the ordinary signed card (no passkey_required); the secret is listed on it and a
        # plain signed tap installs. Was `passkey_required` (pre-0.30.0 needs_uv); uv_list.required has no plaza clause.
        self.harness()
        self.package(requires={'harness': ['codex'], 'env': [
            {'name': 'OPTIONAL_TOKEN', 'required': False, 'secret': True,
             'description_zh': '可选', 'how_to_get': 'example.com'}]},
            permissions={'tools': ['WebFetch'], 'secrets': ['OPTIONAL_TOKEN']})
        rc, text = self.install_flow('allow')
        self.assertEqual(rc, 0, text)
        self.assertEqual(len(self.cards()), 1)
        self.assertNotIn('passkey_required', self.cards()[-1])
        self.assertIn({'kind': 'secret', 'name': 'OPTIONAL_TOKEN'}, self.requests[-1]['items'])
        self.assertEqual(market.read_installed(self.st)[-1]['permissions']['secrets'], ['OPTIONAL_TOKEN'])

    def test_inherited_result_does_not_survive_revoke(self):
        self.harness()
        async def stale_allow(*args, **kw):
            approval_level.drop_signer(self.st, approval_level.KEY)
            return {'behavior': 'allow', 'grant_info': {'rid': 'a'*32,
                'device': self.phone.did, 'inherited': True, 'parent_grant': 'synthetic-switch'}}
        with mock.patch.object(self.host, 'ask', new=stale_allow), \
                mock.patch.object(plaza_perms, 'install_request_live', return_value=True):   # 0313: the request counts
            result = asyncio.run(plaza_perms.signed_card(self.host, 'flow', {'items': [], 'summary': 'flow'}))
        self.assertFalse(result['ok'])
        self.assertEqual(result['why'], 'no_signature')

    def test_external_mail_cannot_install_under_full(self):
        self.harness()
        self.host.agent.cur_send = Send('outside','outside',1,source=provenance.email_guest('guest@example.com'))
        self.package()
        rc, text = self.install_flow()
        self.assertEqual(rc, market.EXIT_PERMISSION, text)
        self.assertEqual(self.cards(), [])
        self.assertEqual(market.read_installed(self.st), [])
        self.assertEqual(self.replies[-1]['why'], 'group_source')

    def test_group_secret_after_display_limit_gets_no_uv(self):
        # 董事长 2026-12-07 19:57 决定（经贾维斯）：广场包要密钥不弹 Face ID，安全放在广场审核 —
        # 「只要他都是正常的业务逻辑……就不要谈这个指纹了」.
        # The group card stays the ordinary signed card past the display limit: the signed input carries no UV marker.
        # (`require_passkey` on signed_card is only the 0304 owner-grant scope gate, unchanged from main.)
        from agentj import uv_list
        self.harness()
        infos = [dict(name='synthetic', version='1.0.0', sha256='a'*64, digest='b'*64,
                      target='/tmp/synthetic', certified=False, publisher={'fp':None},
                      extra=[{'kind':'tool', 'name':'WebFetch'}]*40 + [{'kind':'secret','name':'EXTRA_TOKEN'}])]
        asked = []

        async def ask(tool, inp, **kw):
            asked.append((tool, inp))
            return {'behavior': 'deny', 'reason': 'timeout'}
        with mock.patch.object(self.host, 'ask', new=ask), \
             mock.patch.object(plaza_perms,'group_card_text',return_value='synthetic group'):
            asyncio.run(self.framed(lambda host, _r: plaza_host._card(host,infos,True,[],{'gated':False},None,None,False), {}))
        (tool, inp), = asked
        self.assertEqual(len(inp['items']), 40)
        self.assertNotIn('secret_grant', inp)
        self.assertFalse(uv_list.required(tool, inp))
