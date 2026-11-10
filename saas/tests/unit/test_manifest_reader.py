"""OdooManifestReader on small manifest files: what it fills in the way Odoo does."""

import tempfile
import unittest
from pathlib import Path

from saas.domain.plan import compute_install_closure
from saas.infrastructure.manifest_reader import OdooManifestReader


class ManifestReaderTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addons = Path(folder.name)

    def module(self, name, text):
        (self.addons / name).mkdir()
        (self.addons / name / '__manifest__.py').write_text(text, encoding='utf-8')

    def read(self):
        return OdooManifestReader([self.addons]).read_all()

    def test_a_module_that_names_no_dependency_depends_on_base_as_in_odoo(self):
        self.module('base', "{'name': 'Base'}")
        self.module('report_engine', "{'name': 'Engine', 'auto_install': True}")  # like base_report_wkhtmltox
        self.module('empty_list', "{'name': 'Empty', 'depends': []}")
        manifests = self.read()
        self.assertEqual((manifests['base'].depends, manifests['report_engine'].depends, manifests['empty_list'].depends),
                         ((), ('base',), ('base',)))
        self.assertEqual(manifests['report_engine'].auto_install_on, frozenset({'base'}))
        self.assertIsNone(manifests['empty_list'].auto_install_on)

    def test_such_a_module_is_installed_with_base_when_it_installs_itself(self):
        self.module('base', "{'name': 'Base'}")
        self.module('report_engine', "{'name': 'Engine', 'auto_install': True}")
        self.module('shop', "{'name': 'Shop', 'depends': ['base']}")
        self.assertEqual(compute_install_closure(['shop'], self.read()), frozenset({'base', 'report_engine', 'shop'}))

    def test_named_dependencies_and_triggers_are_kept_as_written(self):
        self.module('base', "{'name': 'Base'}")
        self.module('link', "{'name': 'Link', 'depends': ['sale', 'stock'], 'auto_install': ['sale'], 'countries': ['kr']}")
        link = self.read()['link']
        self.assertEqual((link.depends, link.auto_install_on, link.countries), (('sale', 'stock'), frozenset({'sale'}), frozenset({'kr'})))

    def test_the_first_folder_wins_when_a_module_is_in_two(self):
        other = tempfile.TemporaryDirectory()
        self.addCleanup(other.cleanup)
        self.module('shop', "{'name': 'Shop', 'depends': ['base']}")
        (Path(other.name) / 'shop').mkdir()
        (Path(other.name) / 'shop' / '__manifest__.py').write_text("{'name': 'Other shop', 'depends': ['mail']}", encoding='utf-8')
        self.assertEqual(OdooManifestReader([self.addons, Path(other.name)]).read_all()['shop'].depends, ('base',))

    def test_a_manifest_that_is_not_a_literal_is_reported_with_its_path(self):
        self.module('broken', "{'name': open('x')}")
        with self.assertRaisesRegex(ValueError, 'broken'):
            self.read()


if __name__ == '__main__':
    unittest.main()
