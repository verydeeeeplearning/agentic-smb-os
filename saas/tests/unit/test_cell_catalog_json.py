"""The cells of a deployment, as an operator writes them in a file."""

import json
import tempfile
import unittest
from pathlib import Path

from saas.domain.errors import InvalidCellError
from saas.infrastructure.cell_catalog_json import JsonCellCatalogReader

SHARED = {'name': 'shared', 'title': '공유 셀', 'odoo_config': '.local/smb-os/odoo.conf', 'odoo_url_template': 'http://{tenant_id}.localhost:8069',
          'code_version': 'main', 'custom_modules_allowed': False}
DEDICATED = {'name': 'cafe1cell', 'title': '카페 1 전용 셀', 'odoo_config': '.local/smb-os/cells/cafe1cell.conf',
             'odoo_url_template': 'http://{tenant_id}.localhost:8079', 'code_version': 'main+cafe1', 'custom_modules_allowed': True}


class JsonCellCatalogReaderTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'cells.json'

    def load(self, content):
        self.path.write_text(content if isinstance(content, str) else json.dumps(content, ensure_ascii=False), encoding='utf-8')
        return JsonCellCatalogReader(self.path).load()

    def test_the_cells_of_the_file_become_the_catalog(self):
        catalog = self.load({'cells': [SHARED, DEDICATED]})
        self.assertEqual(catalog.names(), ('shared', 'cafe1cell'))
        self.assertEqual((catalog.get('cafe1cell').custom_modules_allowed, catalog.get('cafe1cell').url_of('cafe1')),
                         (True, 'http://cafe1.localhost:8079'))

    def test_a_file_that_is_not_shaped_as_agreed_is_refused_and_a_misspelled_key_is_never_skipped(self):
        for content in ('not json', '[]', {}, {'cells': {}}, {'cells': [SHARED], 'extra': 1}, {'cells': [dict(SHARED, custom_module_allowed=True)]},
                        {'cells': [{k: v for k, v in SHARED.items() if k != 'title'}]}, {'cells': [DEDICATED]}, {'cells': [SHARED, SHARED]},
                        {'cells': [SHARED, 5]}, {'cells': [dict(SHARED, name='Shared')]}):
            with self.subTest(content=str(content)[:60]), self.assertRaises(InvalidCellError):
                self.load(content)

    def test_a_file_that_is_missing_is_refused_with_its_name(self):
        with self.assertRaises(InvalidCellError) as caught:
            JsonCellCatalogReader(self.path.with_name('nothing.json')).load()
        self.assertIn('nothing.json', str(caught.exception))

    def test_the_catalog_that_ships_with_the_control_plane_has_the_shared_cell(self):
        shipped = Path(__file__).resolve().parents[2] / 'config' / 'cells.json'
        catalog = JsonCellCatalogReader(shipped).load()
        self.assertIn('shared', catalog.names())
        self.assertFalse(catalog.get('shared').custom_modules_allowed)


if __name__ == '__main__':
    unittest.main()
