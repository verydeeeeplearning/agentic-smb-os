import tempfile
import unittest
from pathlib import Path

from docker_modules import select_modules, source_suffixes


class DockerModulesTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.addons = Path(temporary.name)
        for module in ('agentic_smb', 'agentic_smb_replenishment', 'agentic_smb_pos_sales', 'base', 'sale'):
            folder = self.addons / module
            folder.mkdir()
            (folder / '__manifest__.py').write_text('{}', encoding='utf-8')
        (self.addons / 'agentic_smb_not_an_addon').mkdir()

    def test_existing_and_new_product_combinations_keep_the_requested_order(self):
        for value in ('agentic_smb', 'agentic_smb,agentic_smb_replenishment',
                      'agentic_smb,agentic_smb_replenishment,agentic_smb_pos_sales', 'agentic_smb,agentic_smb_pos_sales',
                      'agentic_smb_pos_sales,agentic_smb'):
            with self.subTest(value=value):
                self.assertEqual(select_modules(value, self.addons), value.split(','))

    def test_empty_repeated_missing_core_and_non_product_names_are_refused(self):
        for value in ('', 'agentic_smb,', 'agentic_smb,agentic_smb', 'agentic_smb_pos_sales',
                      'agentic_smb,base', 'agentic_smb,sale', 'agentic_smb,agentic_smb_missing',
                      'agentic_smb,agentic_smb_not_an_addon', 'agentic_smb,../odoo', 'agentic_smb,agentic_smb/../x'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                select_modules(value, self.addons)

    def test_the_fingerprint_extension_sets_match_the_previous_runner(self):
        self.assertEqual(source_suffixes(['agentic_smb']), ('.py', '.xml', '.csv'))
        self.assertEqual(source_suffixes(['agentic_smb', 'agentic_smb_pos_sales']), ('.py', '.xml', '.csv', '.js', '.scss'))
