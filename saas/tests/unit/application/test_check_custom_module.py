"""An operator checks the folder of a customer module against the rules before it is added to the package of that customer."""

import unittest
from pathlib import Path

from saas.application.check_custom_module import CheckCustomModule
from saas.application.dtos import CheckCustomModuleRequest
from saas.application.errors import CustomModuleUnreadableError
from saas.domain.custom_module import CustomModuleFacts, ProcessEffect
from saas.domain.errors import InvalidTenantIdError
from saas.tests.fakes import FakeManifests

NAME = 'customer_cafe1_loyalty'


class FakeReader:
    def __init__(self, facts=None, error=None):
        self.facts = facts if facts is not None else CustomModuleFacts(NAME, NAME, ('sale',), True, (), 2)
        self.error, self.read_folders = error, []

    def read(self, folder):
        self.read_folders.append(Path(folder))
        if self.error is not None:
            raise self.error
        return self.facts


def check(reader, **changes):
    values = dict(tenant_id='cafe1', path='custom_addons/' + NAME)
    values.update(changes)
    return CheckCustomModule(reader, FakeManifests()).execute(CheckCustomModuleRequest(**values))


class CheckCustomModuleTest(unittest.TestCase):
    def test_a_module_that_follows_the_rules_passes_and_the_report_says_which_folder_was_read(self):
        reader = FakeReader()
        report = check(reader)
        self.assertEqual((report.tenant_id, report.module, report.passed, report.violations), ('cafe1', NAME, True, ()))
        self.assertEqual(reader.read_folders, [Path('custom_addons') / NAME])

    def test_every_broken_rule_is_reported_with_its_detail(self):
        reader = FakeReader(CustomModuleFacts('x', 'loyalty', ('not_installed_anywhere',), True, ('a.py',), 0))
        report = check(reader)
        self.assertFalse(report.passed)
        self.assertEqual([(item.rule, item.detail) for item in report.violations][:3],
                         [('name', "'loyalty' is not named customer_cafe1_<name> in lower case"),
                          ('folder_name', "the folder 'x' does not have the name of the module 'loyalty'"),
                          ('depends_on_unknown_module', 'not_installed_anywhere')])
        self.assertEqual([item.rule for item in report.violations][3:], ['outside_folder', 'no_tests'])

    def test_the_modules_of_the_deployment_decide_what_a_dependency_may_be(self):
        report = check(FakeReader(CustomModuleFacts(NAME, NAME, ('sale', 'crm', 'mail'), True, (), 1)))
        self.assertTrue(report.passed)

    def test_a_folder_that_cannot_be_read_and_a_tenant_id_that_is_none_are_refused_before_anything_is_judged(self):
        with self.assertRaises(CustomModuleUnreadableError):
            check(FakeReader(error=CustomModuleUnreadableError('no manifest')))
        for tenant_id in ('Cafe1', 'x', '', 'cafe-1'):
            with self.subTest(tenant_id=tenant_id), self.assertRaises(InvalidTenantIdError):
                check(FakeReader(), tenant_id=tenant_id)


    def test_a_module_that_changes_the_process_passes_the_rules_but_is_not_ready_for_a_shared_cell(self):
        effect = ProcessEffect('patch_assign', 'models/patch.py:16 odoo.tools.float_round')
        report = check(FakeReader(CustomModuleFacts(NAME, NAME, ('sale',), True, (), 2, (effect,))))
        self.assertTrue(report.passed)
        self.assertEqual((report.shared_cell_ready, [(item.rule, item.detail) for item in report.shared_cell_findings]),
                         (False, [('patch_assign', 'models/patch.py:16 odoo.tools.float_round')]))

    def test_a_module_without_effects_is_ready_for_a_shared_cell_when_it_passes_the_rules(self):
        report = check(FakeReader())
        self.assertEqual((report.passed, report.shared_cell_ready, report.shared_cell_findings), (True, True, ()))
        broken = check(FakeReader(CustomModuleFacts(NAME, NAME, ('sale',), True, (), 0)))
        self.assertEqual((broken.passed, broken.shared_cell_ready), (False, False))  # a module that breaks a rule is ready for no cell


if __name__ == '__main__':
    unittest.main()
