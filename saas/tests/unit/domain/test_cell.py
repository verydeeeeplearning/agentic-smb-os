"""A cell is the group of customers that share one Odoo configuration: the same modules, the same code version, the same address.

A customer belongs to one cell for as long as it exists. A customer with modules of its own may only be in a cell that was
set up to carry them."""

import unittest

from saas.domain.cell import DEFAULT_CELL, Cell, CellCatalog, check_cell_name, check_placement
from saas.domain.errors import (CellMismatchError, CellRefusesCustomModulesError, InvalidCellError, UnknownCellError)

SHARED = Cell('shared', '공유 셀', '.local/smb-os/odoo.conf', 'http://{tenant_id}.localhost:8069', 'main', custom_modules_allowed=False)
DEDICATED = Cell('cafe001cell', '카페 001 전용 셀', '.local/smb-os/cells/cafe001cell.conf', 'http://{tenant_id}.localhost:8079', 'main+cafe001',
                 custom_modules_allowed=True)


class CellNameTest(unittest.TestCase):
    def test_a_cell_is_named_like_a_tenant_in_lower_case_and_digits(self):
        for name in ('shared', 'cafe001cell', 'abc', 'a' + 'b' * 23):
            with self.subTest(name=name):
                self.assertEqual(check_cell_name(name), name)

    def test_any_other_name_is_refused(self):
        for name in ('', 'ab', 'Shared', 'dedicated_1', '1cell', 'a' * 25, 'cell-1', ' shared', None, 5):
            with self.subTest(name=name), self.assertRaises(InvalidCellError):
                check_cell_name(name)

    def test_the_cell_that_exists_from_the_start_is_called_shared(self):
        self.assertEqual(DEFAULT_CELL, 'shared')


class CellTest(unittest.TestCase):
    def test_a_cell_says_where_its_odoo_is_configured_which_code_it_runs_and_how_a_customer_is_reached(self):
        self.assertEqual((DEDICATED.name, DEDICATED.code_version, DEDICATED.custom_modules_allowed), ('cafe001cell', 'main+cafe001', True))
        self.assertEqual(DEDICATED.url_of('cafe001'), 'http://cafe001.localhost:8079')

    def test_a_cell_that_cannot_be_used_is_refused_when_it_is_made(self):
        good = dict(name='cell001', title='Cell', odoo_config='odoo.conf', odoo_url_template='http://{tenant_id}.localhost:8069',
                    code_version='main', custom_modules_allowed=False)
        for changes in (dict(name='Cell'), dict(title=''), dict(title=' '), dict(odoo_config=''), dict(odoo_url_template='http://localhost:8069'),
                        dict(odoo_url_template='http://{tenant}.localhost'), dict(odoo_url_template='http://{tenant_id}.{zone}.localhost'),
                        dict(odoo_url_template='http://{tenant_id}/{0}'), dict(odoo_url_template='http://{tenant_id'), dict(code_version=''), dict(code_version='x' * 65),
                        dict(custom_modules_allowed='yes'), dict(odoo_config=None)):
            with self.subTest(changes=changes), self.assertRaises(InvalidCellError):
                Cell(**{**good, **changes})

    GOOD = dict(name='cell001', title='Cell', odoo_config='odoo.conf', odoo_url_template='http://{tenant_id}.localhost:8069',
                code_version='main', custom_modules_allowed=False)

    def test_a_code_version_of_one_character_and_of_the_longest_allowed_size_are_accepted(self):
        for version in ('x', 'x' * 64):
            with self.subTest(length=len(version)):
                self.assertEqual(Cell(**{**self.GOOD, 'code_version': version}).code_version, version)

    def test_a_configuration_file_name_made_of_blanks_only_is_refused(self):
        for odoo_config in (' ', '\t', '  \n'):
            with self.subTest(odoo_config=repr(odoo_config)), self.assertRaises(InvalidCellError):
                Cell(**{**self.GOOD, 'odoo_config': odoo_config})

    def test_an_address_that_cannot_be_filled_in_from_the_customer_alone_is_an_invalid_cell_and_not_another_kind_of_error(self):
        for template in ('http://{tenant_id}.localhost/{', 'http://{tenant_id}/{unclosed', 'http://{tenant_id}/{tenant_id.name}',
                         'http://{tenant_id}/{0}', 'http://{tenant_id}/{other}'):
            with self.subTest(template=template), self.assertRaises(InvalidCellError):
                Cell(**{**self.GOOD, 'odoo_url_template': template})


class CellCatalogTest(unittest.TestCase):
    def test_a_cell_is_found_by_its_name(self):
        catalog = CellCatalog((SHARED, DEDICATED))
        self.assertEqual((catalog.get('shared'), catalog.get('cafe001cell')), (SHARED, DEDICATED))
        self.assertEqual(catalog.names(), ('shared', 'cafe001cell'))

    def test_an_unknown_cell_is_refused_by_name(self):
        with self.assertRaises(UnknownCellError) as caught:
            CellCatalog((SHARED,)).get('ghost')
        self.assertIn('ghost', str(caught.exception))

    def test_the_catalog_has_the_shared_cell_and_no_name_twice(self):
        with self.assertRaises(InvalidCellError):
            CellCatalog((DEDICATED,))
        with self.assertRaises(InvalidCellError):
            CellCatalog((SHARED, SHARED))
        with self.assertRaises(InvalidCellError):
            CellCatalog(())


class PlacementTest(unittest.TestCase):
    def test_a_customer_without_modules_of_its_own_fits_any_cell_and_a_package_may_leave_the_cell_open(self):
        check_placement(SHARED, None, ())
        check_placement(DEDICATED, None, ())
        check_placement(SHARED, 'shared', ())

    def test_a_package_that_names_another_cell_is_refused(self):
        with self.assertRaises(CellMismatchError) as caught:
            check_placement(SHARED, 'cafe001cell', ())
        self.assertIn('cafe001cell', str(caught.exception))

    def test_modules_made_for_the_customer_need_a_cell_that_carries_them(self):
        check_placement(DEDICATED, 'cafe001cell', ('customer_cafe001_loyalty',))
        check_placement(DEDICATED, None, ('customer_cafe001_loyalty',))
        with self.assertRaises(CellRefusesCustomModulesError):
            check_placement(SHARED, None, ('customer_cafe001_loyalty',))

    def test_a_package_that_names_the_cell_in_other_case_names_another_cell(self):
        with self.assertRaises(CellMismatchError):
            check_placement(SHARED, 'Shared', ())


if __name__ == '__main__':
    unittest.main()
