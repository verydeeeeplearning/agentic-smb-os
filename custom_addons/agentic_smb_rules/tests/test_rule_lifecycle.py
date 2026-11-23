from odoo import Command
from odoo.addons.base.tests.common import BaseCommon
from odoo.exceptions import AccessError
from odoo.tests import new_test_user


class TestRuleLifecycle(BaseCommon):
    @classmethod
    def setup_independent_company(cls):
        return cls.env['res.company'].create({'name': '가상 규칙 시험 회사'})

    def test_alias_confirmation_source_priority_and_retirement(self):
        root = self.env(su=True)
        company = self.company
        customer = new_test_user(root, login='p3_rule_manager', groups='agentic_smb.group_smb_manager',
                                 company_id=company.id, company_ids=[Command.set(company.ids)])
        manager = root['smb.store'].with_user(customer).with_company(company).env
        store = manager['smb.store'].create({'name': '가상 규칙 사업장'})
        plain = root['product.product'].create({'name': '아메리카노', 'company_id': company.id})
        specific = root['product.product'].create({'name': '다른 공급자의 아메리카노', 'company_id': company.id})
        values = {'source_kind': 'import_value', 'match_kind': 'text', 'raw_term': '아이스  아메리카노', 'product_id': plain.id}
        aliases = manager['smb.rule.alias']
        service = manager['smb.rule.service']
        draft = aliases._propose(store, values, 'rule-a')
        self.assertEqual(aliases._propose(store, values, 'rule-a'), draft)
        self.assertIsNone(service.resolve(store, 'import_value', '아이스 아메리카노')['rule_ref'])
        draft._confirm()
        with self.assertRaises(AccessError):
            draft.write({'raw_term': '다른 말'})
        special = aliases._propose(store, {**values, 'source_ref': 'vendor-a', 'product_id': specific.id}, 'rule-b')
        special._confirm()
        self.assertEqual(service.resolve(store, 'import_value', '아이스 아메리카노', source_ref='vendor-a')['rule_ref'],
                         special.public_id)
        special._retire()
        self.assertEqual(service.resolve(store, 'import_value', '아이스 아메리카노', source_ref='vendor-a')['rule_ref'],
                         draft.public_id)
        self.assertEqual(service.resolve(store, 'import_value', '아이스 아메리카노', source_ref='vendor-a',
                                         as_of=special.effective_from)['rule_ref'], special.public_id)
        self.assertEqual(service.interpret(store, '25일경')['value'], {'kind': 'approximate_day', 'day': 25})
