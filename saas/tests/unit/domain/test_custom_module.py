"""The rules a module made for one customer must meet before it is installed in that customer's database.

The customer is the only one who may use it, so it has the name of the customer, depends on nothing of another customer, stays
inside its own folder and brings its own tests. The rules look at what the folder says of itself; reading the folder is
somebody else's work."""

import unittest
from dataclasses import replace

from saas.domain.custom_module import (PROCESS_RULES, CustomModuleFacts, ProcessEffect, Violation, check_custom_module,
                                       shared_cell_findings)

KNOWN = frozenset({'base', 'mail', 'sale', 'agentic_smb', 'customer_cafe001_base', 'customer_other01_loyalty'})


def facts(**changes):
    values = dict(folder='customer_cafe001_loyalty', name='customer_cafe001_loyalty', depends=('sale', 'agentic_smb'), installable=True,
                  escaping_paths=(), test_cases=3)
    values.update(changes)
    return CustomModuleFacts(**values)


def rules(found):
    return [violation.rule for violation in found]


class CustomModuleTest(unittest.TestCase):
    def test_a_module_that_meets_every_rule_has_no_violation(self):
        self.assertEqual(check_custom_module('cafe001', facts(), KNOWN), ())
        self.assertEqual(check_custom_module('cafe001', facts(depends=('customer_cafe001_base', 'mail')), KNOWN), ())

    def test_the_name_is_the_name_of_this_customer_followed_by_a_name(self):
        for name in ('loyalty', 'customer_cafe002_loyalty', 'customer_cafe001', 'customer_cafe001_', 'customer_cafe001_Loyalty',
                     'customer_cafe001_loyalty-2', 'customer_cafe0011_loyalty', 'sale_stock_extra'):
            with self.subTest(name=name):
                self.assertEqual(rules(check_custom_module('cafe001', facts(folder=name, name=name), KNOWN)), ['name'])

    def test_the_folder_has_the_name_of_the_module(self):
        self.assertEqual(rules(check_custom_module('cafe001', facts(folder='loyalty'), KNOWN)), ['folder_name'])

    def test_it_depends_on_common_modules_and_on_modules_of_the_same_customer_only(self):
        self.assertEqual(rules(check_custom_module('cafe001', facts(depends=('sale', 'customer_other01_loyalty')), KNOWN)), ['depends_on_other_customer'])
        self.assertEqual(rules(check_custom_module('cafe001', facts(depends=('customer_cafe0011_loyalty',)), KNOWN)), ['depends_on_other_customer'])
        found = check_custom_module('cafe001', facts(depends=('sale', 'not_installed_anywhere')), KNOWN)
        self.assertEqual(rules(found), ['depends_on_unknown_module'])
        self.assertIn('not_installed_anywhere', found[0].detail)

    def test_a_module_of_the_same_customer_that_does_not_exist_is_unknown_and_not_another_customers(self):
        self.assertEqual(rules(check_custom_module('cafe001', facts(depends=('customer_cafe001_missing',)), KNOWN)), ['depends_on_unknown_module'])

    def test_a_module_cannot_depend_on_itself(self):
        self.assertEqual(rules(check_custom_module('cafe001', facts(depends=('customer_cafe001_loyalty',)), KNOWN | {'customer_cafe001_loyalty'})),
                         ['depends_on_itself'])

    def test_a_file_that_leads_out_of_the_folder_is_a_violation_for_each_path(self):
        found = check_custom_module('cafe001', facts(escaping_paths=('static/link_to_sale', 'data/../../sale/views.xml')), KNOWN)
        self.assertEqual(rules(found), ['outside_folder', 'outside_folder'])
        self.assertEqual([violation.detail for violation in found], ['static/link_to_sale', 'data/../../sale/views.xml'])

    def test_a_module_without_a_test_of_its_own_is_refused(self):
        self.assertEqual(rules(check_custom_module('cafe001', facts(test_cases=0), KNOWN)), ['no_tests'])

    def test_a_module_that_cannot_be_installed_is_refused(self):
        self.assertEqual(rules(check_custom_module('cafe001', facts(installable=False), KNOWN)), ['not_installable'])

    def test_every_violation_is_reported_in_one_pass_in_a_fixed_order(self):
        broken = facts(folder='x', name='loyalty', depends=('customer_other01_loyalty', 'nowhere'), installable=False, escaping_paths=('a',),
                       test_cases=0)
        self.assertEqual(rules(check_custom_module('cafe001', broken, KNOWN)),
                         ['name', 'folder_name', 'depends_on_other_customer', 'depends_on_unknown_module', 'outside_folder', 'no_tests',
                          'not_installable'])

    def test_the_facts_and_the_violations_are_plain_values(self):
        self.assertEqual(replace(facts(), test_cases=1).test_cases, 1)
        self.assertEqual(Violation('no_tests', 'x'), Violation('no_tests', 'x'))



class SharedCellTest(unittest.TestCase):
    """The rules above keep a module inside its customer. A shared cell needs more: the module must not change the process
    it runs in, because every customer of the cell runs in that process."""

    def test_a_module_without_effects_on_the_process_has_no_finding(self):
        self.assertEqual(facts().process_effects, ())
        self.assertEqual(shared_cell_findings(facts()), ())

    def test_every_effect_is_a_finding_with_the_place_where_it_was_seen_in_the_order_it_was_read(self):
        effects = (ProcessEffect('patch_assign', 'models/patch.py:16 odoo.tools.float_round'), ProcessEffect('process_hook', '__manifest__.py post_load: patch'),
                   ProcessEffect('dynamic_code', 'models/x.py:3 exec(code)'))
        self.assertEqual(shared_cell_findings(facts(process_effects=effects)),
                         tuple(Violation(effect.rule, effect.where) for effect in effects))

    def test_the_rule_of_an_effect_is_one_the_check_knows(self):
        self.assertEqual(set(PROCESS_RULES), {'patch_assign', 'patch_call', 'patch_assign_late', 'patch_call_late', 'process_hook', 'dynamic_code',
                                              'unreadable_code'})
        with self.assertRaises(ValueError):
            ProcessEffect('made_up', 'somewhere')

    def test_the_rules_for_one_customer_do_not_look_at_the_effects(self):
        effects = (ProcessEffect('patch_assign', 'models/patch.py:16 odoo.tools.float_round'),)
        self.assertEqual(check_custom_module('cafe001', facts(process_effects=effects), KNOWN), ())


if __name__ == '__main__':
    unittest.main()
