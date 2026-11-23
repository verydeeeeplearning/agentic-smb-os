from uuid import uuid4

from odoo import Command
from odoo.addons.agentic_smb.models.decision_source import decision_source, get_decision_source
from odoo.addons.agentic_smb.tests.test_operations import toss_fixture

from .test_pack_effects import EffectFixture


class TestDecisionSource(EffectFixture):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.enterClassContext(toss_fixture(cls.env))

    def test_duplicate_registration_and_unknown_lookup_are_rejected(self):
        with self.assertRaises(ValueError):
            decision_source('core.pack_effect')(object)
        with self.assertRaises(KeyError):
            get_decision_source(self.env, 'unregistered')

    def test_core_cards_are_scoped_and_go_to_human_managers(self):
        effect = self.proposed()
        connection = self.env_for(self.manager)['smb.provider.connection']._new(
            self.store, '운영 연결', '420000000003', 'mock_contract', 'local:mock-contract', str(uuid4()))
        incident = connection._incident('data_stale', '수집이 늦어졌습니다.')
        self.executor.sudo().group_ids = [Command.link(self.env.ref('agentic_smb.group_smb_manager').id)]
        for kind, record, amount, expiry in (
            ('core.pack_effect', effect, effect.amount_minor, effect.expires_at),
            ('operations.incident', incident, None, None),
        ):
            with self.subTest(kind=kind):
                source = get_decision_source(self.env_for(self.manager), kind)
                card, = source._decision_cards([('id', '=', record.id)])
                self.assertEqual((card.kind, card.source_ref, card.store_id, card.amount_minor),
                                 (kind, record.public_id, self.store.id, amount))
                self.assertTrue(card.question and card.evidence)
                self.assertEqual(bool(card.expires_at), bool(expiry))
                self.assertEqual(set(source._decision_recipients(record)), {self.manager.id, self.grantor.id})
                for user in (self.outsider, self.other_manager):
                    scoped = get_decision_source(self.env_for(user), kind)
                    self.assertEqual(list(scoped._decision_cards([('id', '=', record.id)])), [])
