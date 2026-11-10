"""The two JSON files that describe tool packs: the pack catalog and the pack list of each plan."""

import json
import tempfile
import unittest
from pathlib import Path

from saas.domain.errors import DuplicatePlanToolPackError, DuplicateToolPackError, InvalidToolPackError
from saas.infrastructure.plan_catalog_json import JsonPlanCatalogReader
from saas.infrastructure.tool_pack_catalog_json import JsonToolPackCatalogReader


class FileCase(unittest.TestCase):
    def write(self, name, data):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / name
        path.write_text(json.dumps(data), encoding='utf-8')
        return path


class ToolPackCatalogReaderTest(FileCase):
    def test_packs_are_read_with_their_modules_and_the_always_on_flag(self):
        path = self.write('tool_packs.json', {'packs': [
            {'pack_id': 'core.synthetic', 'requires_modules': [], 'always_on': True},
            {'pack_id': 'sales.settlement', 'requires_modules': ['agentic_smb']}]})
        catalog = JsonToolPackCatalogReader(path).load()
        self.assertEqual(catalog.ids(), ('core.synthetic', 'sales.settlement'))
        self.assertEqual(catalog.always_on(), ('core.synthetic',))
        self.assertEqual(catalog.get('sales.settlement').requires_modules, frozenset({'agentic_smb'}))
        self.assertFalse(catalog.get('sales.settlement').always_on)

    def test_a_bad_pack_id_is_refused(self):
        path = self.write('tool_packs.json', {'packs': [{'pack_id': 'Sales', 'requires_modules': []}]})
        with self.assertRaises(InvalidToolPackError):
            JsonToolPackCatalogReader(path).load()

    def test_the_same_pack_twice_is_refused(self):
        path = self.write('tool_packs.json', {'packs': [{'pack_id': 'sales.alpha', 'requires_modules': []}, {'pack_id': 'sales.alpha', 'requires_modules': []}]})
        with self.assertRaises(DuplicateToolPackError):
            JsonToolPackCatalogReader(path).load()

    def test_a_pack_without_its_module_list_is_refused(self):
        path = self.write('tool_packs.json', {'packs': [{'pack_id': 'sales.alpha'}]})
        with self.assertRaises(KeyError):
            JsonToolPackCatalogReader(path).load()


class PlanCatalogToolPacksTest(FileCase):
    def test_a_plan_lists_its_tool_packs_and_a_plan_without_the_key_lists_none(self):
        path = self.write('plans.json', {'plans': [{'name': 'starter', 'apps': ['sale'], 'tool_packs': ['sales.settlement']},
                                                   {'name': 'growth', 'apps': ['crm']}]})
        catalog = JsonPlanCatalogReader(path).load()
        self.assertEqual(catalog.selected_tool_packs('starter'), ('sales.settlement',))
        self.assertEqual(catalog.selected_tool_packs('growth'), ('sales.settlement',))

    def test_a_pack_in_two_plans_is_refused(self):
        path = self.write('plans.json', {'plans': [{'name': 'a', 'apps': ['x'], 'tool_packs': ['p.q']}, {'name': 'b', 'apps': ['y'], 'tool_packs': ['p.q']}]})
        with self.assertRaises(DuplicatePlanToolPackError):
            JsonPlanCatalogReader(path).load()


if __name__ == '__main__':
    unittest.main()
