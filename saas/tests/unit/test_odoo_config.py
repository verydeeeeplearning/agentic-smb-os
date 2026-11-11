"""The module path of a cell is the addons_path of its Odoo configuration file."""

import tempfile
import unittest
from pathlib import Path

from saas.domain.errors import InvalidCellError
from saas.infrastructure.odoo_config import addons_path_of


class AddonsPathTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def config(self, text):
        path = self.folder / 'odoo.conf'
        path.write_text(text, encoding='utf-8')
        return path

    def test_the_folders_are_read_in_the_order_the_file_names_them(self):
        first, second, third = (self.folder / 'srv' / name for name in ('odoo_addons', 'addons', 'custom_addons'))
        path = self.config('\n'.join(['[options]', f'addons_path = {first},{second} , {third}', 'http_port = 8069', '']))
        self.assertEqual(addons_path_of(path, self.folder / 'elsewhere'), (first, second, third))

    def test_a_relative_folder_is_taken_from_the_root_of_the_deployment(self):
        path = self.config('\n'.join(['[options]', 'addons_path = odoo/addons,cells/cafe1/addons', '']))
        self.assertEqual(addons_path_of(path, self.folder), (self.folder / 'odoo/addons', self.folder / 'cells/cafe1/addons'))

    def test_empty_items_and_percent_signs_do_not_break_the_reading(self):
        first, second = self.folder / 'a', self.folder / '50%off'
        path = self.config('\n'.join(['[options]', f'addons_path = {first},,{second},', '']))
        self.assertEqual(addons_path_of(path, self.folder), (first, second))

    def test_a_missing_file_a_missing_section_or_a_missing_path_is_refused(self):
        for text in (None, 'no section at all', '[options]\nhttp_port = 8069\n', '[options]\naddons_path = ,\n'):
            with self.subTest(text=text), self.assertRaises(InvalidCellError):
                addons_path_of(self.folder / 'missing.conf' if text is None else self.config(text), self.folder)


if __name__ == '__main__':
    unittest.main()
