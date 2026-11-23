"""Manual fields, records and views through the real Odoo and PostgreSQL lifecycle."""

import os
import shutil
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock
from uuid import uuid4

from saas.domain.fingerprint import loss_differences, restore_differences
from saas.infrastructure.odoo_runner import SubprocessOdooRunner
from saas.infrastructure.odoo_shell_admin import SCRIPTS, OdooShellTenantAdmin
from saas.infrastructure.pg_dump_backup import PgDumpBackup
from saas.infrastructure.postgres_tenant_database import PostgresTenantDatabase
from saas.tests.integration.test_backup_adapters import find_tool
from saas.tests.integration.test_odoo_shell_admin import FILESTORE, ROOT, TEMPLATE

GROWTH = 'smb_os_tpl_growth'


@unittest.skipUnless(os.environ.get('SAAS_RUN_ODOO') == '1', 'set SAAS_RUN_ODOO=1 to run the Odoo integration test')
class CustomFieldsSurviveTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.databases = PostgresTenantDatabase(filestore_root=FILESTORE)
        before = {name: cls.databases.fingerprint(name) for name in (TEMPLATE, GROWTH)}

        def verify_templates():
            for name, expected in before.items():
                if differences := restore_differences(expected, cls.databases.fingerprint(name)):
                    raise AssertionError(f'{name} changed during the probe: {differences}')

        cls.addClassCleanup(verify_templates)

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='smb-custom-fields-')
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.scripts = self.directory / 'scripts'
        shutil.copytree(Path(__file__).with_name('odoo_scripts'), self.scripts)
        shutil.copy2(SCRIPTS / '_prelude.py', self.scripts / '_prelude.py')
        settings = dict(root=ROOT, python=ROOT / '.venv-smb' / 'Scripts' / 'python.exe',
                        config=ROOT / '.local' / 'smb-os' / 'odoo.conf', log_dir=ROOT / '.local' / 'smb-os' / 'tenants-test')
        self.admin = OdooShellTenantAdmin(**settings)
        self.runner = SubprocessOdooRunner(**settings)

    def _target(self):
        database = 'smb_os_t_ut' + uuid4().hex[:8]
        self.addCleanup(self._drop, database)
        return database

    def _drop(self, database):
        try:
            self.databases.drop(database)
        except Exception as error:
            error.add_note(f'Test database requiring cleanup: {database}')
            raise
        self.assertFalse(self.databases.exists(database))
        self.assertFalse((FILESTORE / database).exists())

    def _clone(self, source):
        database = self._target()
        self.databases.clone(source, database)
        return database

    def _shell(self, database, script, data):
        with mock.patch('saas.infrastructure.odoo_shell_admin.SCRIPTS', self.scripts):
            return self.admin._run(database, script, data)

    def _create_probe(self, template=TEMPLATE):
        database = self._clone(template)
        ids = self._shell(database, 'custom_fields_create', {})
        expected = self._shell(database, 'custom_fields_read', ids)
        self.assertTrue(expected['form_field'] and expected['list_field'])
        self.assertEqual(expected['xmlid_count'], 0)
        self.assertEqual({name: len(rows) for name, rows in expected['records'].items()},
                         {'ir.model': 1, 'ir.model.fields': 6, 'ir.model.fields.selection': 2, 'ir.access': 1,
                          'ir.ui.view': 2, 'res.partner': 1, 'sale.order': 1, 'x_smb_probe': 3})
        records = expected['records']
        self.assertTrue(all(row['state'] == 'manual' for row in records['ir.model'] + records['ir.model.fields']))
        self.assertEqual([row['value'] for row in records['ir.model.fields.selection']], ['retail', 'wholesale'])
        self.assertTrue(all(row['active'] for row in records['ir.ui.view']))
        self.assertEqual(records['res.partner'][0]['x_smb_probe_note'], 'Test note')
        self.assertEqual(records['res.partner'][0]['x_smb_probe_kind'], 'retail')
        self.assertTrue(records['sale.order'][0]['x_smb_probe_flag'])
        return database, ids, expected

    def _check_upgrade(self, template, module):
        database, ids, expected = self._create_probe(template)
        self.runner.upgrade_modules(database, [module])
        if module == 'base':
            # Loading sale during a base upgrade gives the manual flag a module XML ID (P4 §4.2).
            flag = next(field for field in expected['records']['ir.model.fields'] if field['name'] == 'x_smb_probe_flag')
            expected['xmlids'] = [{'module': 'sale', 'name': 'field_sale_order__x_smb_probe_flag',
                                   'model': 'ir.model.fields', 'res_id': flag['id'], 'noupdate': False}]
            expected['xmlid_count'] = 1
        self.assertEqual(self._shell(database, 'custom_fields_read', ids), expected)

    def test_agentic_smb_upgrade_keeps_manual_fields(self):
        self._check_upgrade(TEMPLATE, 'agentic_smb')

    def test_dump_and_restore_keep_manual_fields(self):
        pg_dump, pg_restore = find_tool('pg_dump'), find_tool('pg_restore')
        self.assertTrue(pg_dump and pg_restore, 'PostgreSQL backup tools must be available for this test')
        source, ids, expected = self._create_probe()
        backup = PgDumpBackup(self.databases, root=self.directory / 'backups', pg_dump=pg_dump, pg_restore=pg_restore,
                              host='127.0.0.1', port=54329, user='smb_os')
        record = backup.create('custom-fields-probe', source, datetime.now(timezone.utc))
        target = self._target()
        backup.restore(record, target)
        self.assertEqual(restore_differences(backup.expected_fingerprint(record), self.databases.fingerprint(target)), ())
        self.assertEqual(self._shell(target, 'custom_fields_read', ids), expected)

    def test_clone_preserves_manual_records_and_later_loss_is_detected(self):
        source, ids, expected = self._create_probe()
        target = self._clone(source)
        before = self.databases.fingerprint(target)
        self.assertEqual(restore_differences(self.databases.fingerprint(source), before), ())
        self.assertEqual(self._shell(target, 'custom_fields_read', ids), expected)
        self._shell(target, 'custom_fields_remove', ids)
        after = self.databases.fingerprint(target)
        self.assertEqual((before.table_counts['x_smb_probe'], after.table_counts['x_smb_probe']), (3, 2))
        differences = loss_differences(before, after)
        self.assertIn('table x_smb_probe lost rows: 3 before, 2 after', differences)
        self.assertTrue(any('custom fields' in message for message in differences), differences)

    def test_growth_base_upgrade_keeps_manual_fields_with_website_installed(self):
        self.assertIn('website', self.databases.installed_modules(GROWTH))
        self._check_upgrade(GROWTH, 'base')
