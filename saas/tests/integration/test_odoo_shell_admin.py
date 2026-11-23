"""OdooShellTenantAdmin against a real clone of the Starter template. Slow (several minutes: every call starts Odoo).

Runs only when SAAS_RUN_ODOO=1, because it needs the local PostgreSQL, the Starter template database and about
a minute per Odoo start. Command (repo root):
    SAAS_RUN_ODOO=1 .venv-smb-agent/Scripts/python.exe -m unittest saas.tests.integration.test_odoo_shell_admin -v

The test creates one database named smb_os_t_ut<hex> and removes it (and its file store) at the end."""

import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock
from uuid import uuid4

import psycopg

from saas.application.errors import OdooCommandError
from saas.domain.secret import Secret
from saas.infrastructure.addon_bundle_declarations import AddonBundleDeclarationReader
from saas.infrastructure.odoo_shell_admin import SCRIPTS, OdooShellTenantAdmin
from saas.infrastructure.postgres_tenant_database import PostgresTenantDatabase
from saas.infrastructure.service_roles_json import load_service_roles
from saas.infrastructure.tool_pack_catalog_json import JsonToolPackCatalogReader

ROOT = Path(__file__).resolve().parents[3]
TEMPLATE = 'smb_os_tpl_starter'
FILESTORE = ROOT / '.local' / 'smb-os' / 'odoo-data' / 'filestore'
PASSWORD = Secret('Integration-Admin-Password-1')


def identity(database):
    with psycopg.connect(dbname=database, host='127.0.0.1', port=54329, user='smb_os', autocommit=True) as connection:
        return {key: value for key, value in connection.execute(
            "SELECT key, value FROM ir_config_parameter WHERE key IN ('database.secret', 'database.uuid')")}


def count(database, table):
    with psycopg.connect(dbname=database, host='127.0.0.1', port=54329, user='smb_os', autocommit=True) as connection:
        return connection.execute(f'SELECT count(*) FROM {table}').fetchone()[0]


@unittest.skipUnless(os.environ.get('SAAS_RUN_ODOO') == '1', 'set SAAS_RUN_ODOO=1 to run the slow Odoo integration test')
class OdooShellTenantAdminTest(unittest.TestCase):
    def test_access_lifecycle_on_a_real_clone(self):
        databases = PostgresTenantDatabase(filestore_root=FILESTORE)
        if not databases.exists(TEMPLATE):
            self.skipTest(f'{TEMPLATE} does not exist')
        database = 'smb_os_t_ut' + uuid4().hex[:8]
        self.addCleanup(databases.drop, database)
        admin = OdooShellTenantAdmin(root=ROOT, python=ROOT / '.venv-smb' / 'Scripts' / 'python.exe',
                                     config=ROOT / '.local' / 'smb-os' / 'odoo.conf',
                                     log_dir=ROOT / '.local' / 'smb-os' / 'tenants-test')
        replenishment = AddonBundleDeclarationReader((ROOT / 'custom_addons',)).load()['inventory.replenishment']
        configured_roles = load_service_roles(ROOT / 'saas' / 'config' / 'service_roles.json', replenishment.service_roles)
        roles = tuple(role for role in configured_roles
                      if role.name in ('control_worker', 'replenishment_worker'))
        expires = datetime.now(timezone.utc) + timedelta(days=90)
        template_identity = identity(TEMPLATE)

        databases.clone(TEMPLATE, database)
        modules_before = databases.installed_modules(database)
        keys = admin.initialize(database, PASSWORD, roles, expires)

        with self.subTest('one key per role, never printed'):
            self.assertEqual(set(keys), {'control_worker', 'replenishment_worker'})
            self.assertNotIn(next(iter(keys.values())).reveal(), repr(keys))

        report = admin.inspect(database, roles, keys, PASSWORD)
        with self.subTest('the keys authenticate as their own service accounts'):
            self.assertEqual(report['keys'], {'control_worker': 'svc_control_worker', 'replenishment_worker': 'svc_replenishment_worker'})
        with self.subTest('the administrator password was set'):
            self.assertTrue(report['admin_password_accepted'])
        with self.subTest('service accounts hold their role group and no administrator rights'):
            worker = report['accounts']['svc_control_worker']
            self.assertTrue(worker['active'])
            self.assertFalse(worker['has_password'])
            self.assertIn('agentic_smb.group_smb_worker', worker['groups'])
            self.assertIn('base.group_user', worker['groups'])
            for forbidden in ('base.group_system', 'base.group_erp_manager', 'agentic_smb.group_smb_manager', 'agentic_smb.group_smb_executor'):
                self.assertNotIn(forbidden, worker['groups'])
            self.assertIn('agentic_smb_replenishment.group_replenishment_worker', report['accounts']['svc_replenishment_worker']['groups'])
            with psycopg.connect(dbname=database, host='127.0.0.1', port=54329, user='smb_os') as connection:
                names = dict(connection.execute('SELECT u.login, p.name FROM res_users u JOIN res_partner p ON p.id=u.partner_id '
                    'WHERE u.login IN (%s, %s)', ['svc_control_worker', 'svc_replenishment_worker']).fetchall())
            self.assertEqual(names, {'svc_control_worker': '자동 실행 계정: 실행 제어', 'svc_replenishment_worker': '자동 실행 계정: 재고 보충'})
        with self.subTest('the clone has its own database.secret and database.uuid, the template is unchanged'):
            own = identity(database)
            self.assertEqual(own, report['identity'])
            for key in ('database.secret', 'database.uuid'):
                self.assertNotEqual(own[key], template_identity[key])
            self.assertEqual(identity(TEMPLATE), template_identity)
        with self.subTest('provisioning installs and removes nothing'):
            self.assertEqual(databases.installed_modules(database), modules_before)

        with self.subTest('a wrong administrator password is rejected'):
            self.assertFalse(admin.inspect(database, admin_password=Secret('not-the-password'))['admin_password_accepted'])

        with self.subTest('suspending disables the keys and resuming enables them again'):
            admin.set_service_accounts_active(database, roles, False)
            suspended = admin.inspect(database, roles, keys)
            self.assertEqual(suspended['keys'], {'control_worker': None, 'replenishment_worker': None})
            self.assertFalse(suspended['accounts']['svc_control_worker']['active'])
            admin.set_service_accounts_active(database, roles, True)
            self.assertEqual(admin.inspect(database, roles, keys)['keys'], report['keys'])

        with self.subTest('rotating replaces the key'):
            fresh = admin.issue_service_keys(database, roles, expires)
            after = admin.inspect(database, roles, {**{f'{n}': k for n, k in fresh.items()}})
            self.assertEqual(after['keys'], report['keys'])
            self.assertNotEqual(fresh['control_worker'].reveal(), keys['control_worker'].reveal())
            self.assertEqual(admin.inspect(database, roles, keys)['keys'], {'control_worker': None, 'replenishment_worker': None})

        with self.subTest('locking a module hides its menus and keeps modules and data'):
            partners, modules = count(database, 'res_partner'), databases.installed_modules(database)
            admin.set_modules_locked(database, ['sale'], True)
            locked = admin.inspect(database)
            hidden = locked['locked_menus']['sale']
            self.assertGreater(len(hidden), 0)
            self.assertTrue(set(hidden) <= set(locked['inactive_menu_ids']))
            self.assertEqual((count(database, 'res_partner'), databases.installed_modules(database)), (partners, modules))
            admin.set_modules_locked(database, ['sale'], False)
            unlocked = admin.inspect(database)
            self.assertEqual(unlocked['locked_menus'], {})
            self.assertFalse(set(hidden) & set(unlocked['inactive_menu_ids']))
            self.assertEqual((count(database, 'res_partner'), databases.installed_modules(database)), (partners, modules))

        with self.subTest('the tool pack list is written, replaced and cleared, and the clone starts without one'):
            self.assertEqual(admin.inspect(database)['tool_packs'], '')  # no list yet: the unrestricted local mode
            admin.set_tool_packs(database, ['sales.settlement', 'inventory.replenishment'])
            self.assertEqual(json.loads(admin.inspect(database)['tool_packs']), ['inventory.replenishment', 'sales.settlement'])
            admin.set_tool_packs(database, ['sales.settlement'])
            self.assertEqual(json.loads(admin.inspect(database)['tool_packs']), ['sales.settlement'])
            admin.set_tool_packs(database, [])
            self.assertEqual(admin.inspect(database)['tool_packs'], '[]')  # empty text would mean "no limit"; "[]" means only the always-on packs
            self.assertEqual(identity(TEMPLATE), template_identity)

def company_facts(database):
    """(currency, number of warehouses or None when stock is not installed) of every company."""
    with psycopg.connect(dbname=database, host='127.0.0.1', port=54329, user='smb_os', autocommit=True) as connection:
        has_stock = connection.execute("SELECT to_regclass('public.stock_warehouse')").fetchone()[0] is not None
        count = '(SELECT count(*) FROM stock_warehouse w WHERE w.company_id = co.id)' if has_stock else 'NULL'
        return connection.execute(f'SELECT cur.name, {count} FROM res_company co JOIN res_currency cur ON cur.id = co.currency_id '
                                  'ORDER BY co.id').fetchall()


def execute(database, statement):
    with psycopg.connect(dbname=database, host='127.0.0.1', port=54329, user='smb_os', autocommit=True) as connection:
        connection.execute(statement)


@unittest.skipUnless(os.environ.get('SAAS_RUN_ODOO') == '1', 'set SAAS_RUN_ODOO=1 to run the slow Odoo integration test')
class RunSetupTest(unittest.TestCase):
    """The setup steps of a package on real clones. Needs smb_os_tpl_core (no stock) and the Starter template (stock, KRW)."""

    def setUp(self):
        self.databases = PostgresTenantDatabase(filestore_root=FILESTORE)
        self.admin = OdooShellTenantAdmin(root=ROOT, python=ROOT / '.venv-smb' / 'Scripts' / 'python.exe',
                                          config=ROOT / '.local' / 'smb-os' / 'odoo.conf', log_dir=ROOT / '.local' / 'smb-os' / 'tenants-test')

    def clone(self, template):
        if not self.databases.exists(template):
            self.skipTest(f'{template} does not exist')
        database = 'smb_os_t_ut' + uuid4().hex[:8]
        self.addCleanup(self.databases.drop, database)
        self.databases.clone(template, database)
        return database

    def test_the_currency_step_moves_a_company_without_entries_to_krw_and_can_run_again(self):
        database = self.clone('smb_os_tpl_core')
        execute(database, "UPDATE res_company SET currency_id = (SELECT id FROM res_currency WHERE name = 'USD')")
        self.assertEqual(company_facts(database), [('USD', None)])
        self.admin.run_setup(database, ('company_currency_krw',))
        self.assertEqual(company_facts(database), [('KRW', None)])
        self.admin.run_setup(database, ('company_currency_krw',))
        self.assertEqual(company_facts(database), [('KRW', None)])
        with self.subTest('the warehouse step is an error where stock is not installed, and it changes nothing'):
            with self.assertRaises(OdooCommandError):
                self.admin.run_setup(database, ('company_currency_krw', 'warehouse'))
            self.assertEqual(company_facts(database), [('KRW', None)])

    def test_the_warehouse_step_leaves_a_warehouse_alone_and_creates_a_missing_one(self):
        database = self.clone(TEMPLATE)
        self.assertEqual(company_facts(database), [('KRW', 1)])
        self.admin.run_setup(database, ('company_currency_krw', 'warehouse'))
        self.assertEqual(company_facts(database), [('KRW', 1)])
        self.add_company(database)  # outside its own tests Odoo gives a new company no warehouse
        self.assertEqual(company_facts(database), [('KRW', 1), ('KRW', 0)])
        self.admin.run_setup(database, ('warehouse',))
        self.assertEqual(company_facts(database), [('KRW', 1), ('KRW', 1)])
        self.admin.run_setup(database, ('warehouse',))
        self.assertEqual(company_facts(database), [('KRW', 1), ('KRW', 1)])

    def test_korean_setup_activates_the_language_localizes_people_and_can_run_again(self):
        database = self.clone('smb_os_tpl_core')
        steps = ('korean_language',)
        execute(database, "UPDATE res_lang SET active = false WHERE code = 'ko_KR'")
        self.assertEqual(self.admin.read_acceptance_facts(database, steps, ()).setup, {'korean_language': False})
        self.assertEqual(self.admin._run(database, 'run_setup', {'steps': steps})['steps'], {'korean_language': 'changed'})
        self.assertEqual(self.admin.read_acceptance_facts(database, steps, ()).setup, {'korean_language': True})
        with psycopg.connect(dbname=database, host='127.0.0.1', port=54329, user='smb_os') as connection:
            self.assertEqual(connection.execute("SELECT active FROM res_lang WHERE code = 'ko_KR'").fetchone(), (True,))
            self.assertEqual(connection.execute("SELECT p.lang, p.tz FROM res_users u JOIN res_partner p ON p.id=u.partner_id "
                                                "WHERE u.login='admin'").fetchone(), ('ko_KR', 'Asia/Seoul'))
            self.assertEqual(connection.execute('SELECT p.lang FROM res_company c JOIN res_partner p ON p.id=c.partner_id').fetchall(),
                             [('ko_KR',)])
            defaults = connection.execute("""
                SELECT f.name, d.json_value FROM ir_default d JOIN ir_model_fields f ON f.id=d.field_id
                 WHERE f.model='res.partner' AND f.name IN ('lang', 'tz') AND d.user_id IS NULL AND d.company_id IS NULL
            """).fetchall()
            self.assertEqual({name: json.loads(value) for name, value in defaults}, {'lang': 'ko_KR', 'tz': 'Asia/Seoul'})
        self.assertEqual(self.admin._run(database, 'run_setup', {'steps': steps})['steps'], {'korean_language': 'unchanged'})

    def test_korean_setup_adds_sale_menu_translation_to_a_starter_clone(self):
        database = self.clone(TEMPLATE)
        execute(database, "UPDATE res_lang SET active = false WHERE code = 'ko_KR'")
        self.admin.run_setup(database, ('korean_language',))
        with psycopg.connect(dbname=database, host='127.0.0.1', port=54329, user='smb_os') as connection:
            translated, = connection.execute("""
                SELECT menu.name ->> 'ko_KR' FROM ir_ui_menu menu JOIN ir_model_data data ON data.res_id=menu.id
                 WHERE data.model='ir.ui.menu' AND data.module='sale' AND data.name='sale_menu_root'
            """).fetchone()
        self.assertTrue(translated)

    def test_missing_korean_language_stops_setup_and_rolls_back_other_steps(self):
        database = self.clone('smb_os_tpl_core')
        execute(database, "DELETE FROM res_lang WHERE code = 'ko_KR'")
        execute(database, "UPDATE res_company SET currency_id = (SELECT id FROM res_currency WHERE name = 'USD')")
        before = self.databases.fingerprint(database)
        with self.assertRaises(OdooCommandError):
            self.admin.run_setup(database, ('company_currency_krw', 'korean_language'))
        self.assertEqual(before, self.databases.fingerprint(database))

    def add_company(self, database):
        """Create a second company through Odoo, with a script of this test run the way the adapter runs its own."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        scripts = Path(folder.name)
        (scripts / '_prelude.py').write_text((SCRIPTS / '_prelude.py').read_text(encoding='utf-8'), encoding='utf-8')
        (scripts / 'add_company.py').write_text(
            "company = env['res.company'].create({'name': DATA['name'], 'currency_id': env.ref('base.KRW').id, "
            "'country_id': env.ref('base.kr').id})\nenv.cr.commit()\nemit({'company': company.id})\n", encoding='utf-8')
        with mock.patch('saas.infrastructure.odoo_shell_admin.SCRIPTS', scripts):
            self.admin._run(database, 'add_company', {'name': 'Second shop'})


@unittest.skipUnless(os.environ.get('SAAS_RUN_ODOO') == '1', 'set SAAS_RUN_ODOO=1 to run the slow Odoo integration test')
class AcceptanceFactsTest(unittest.TestCase):
    """Reading the acceptance facts of a real clone of the smallest template: what comes back, and that nothing was written."""

    def test_reading_the_facts_of_a_database_without_a_store_changes_nothing(self):
        databases = PostgresTenantDatabase(filestore_root=FILESTORE)
        if not databases.exists('smb_os_tpl_core'):
            self.skipTest('smb_os_tpl_core does not exist')
        database = 'smb_os_t_ut' + uuid4().hex[:8]
        self.addCleanup(databases.drop, database)
        databases.clone('smb_os_tpl_core', database)
        admin = OdooShellTenantAdmin(root=ROOT, python=ROOT / '.venv-smb' / 'Scripts' / 'python.exe',
                                     config=ROOT / '.local' / 'smb-os' / 'odoo.conf', log_dir=ROOT / '.local' / 'smb-os' / 'tenants-test')
        before = databases.fingerprint(database)
        facts = admin.read_acceptance_facts(database, ('company_currency_krw', 'warehouse'), ('pos.daily_close',))
        after = databases.fingerprint(database)
        with self.subTest('nothing was written: every table has the same rows and the checked tables the same content'):
            self.assertEqual(after.to_dict(), before.to_dict())
        with self.subTest('the packs that are on were read'):
            catalog = JsonToolPackCatalogReader(ROOT / 'saas' / 'config' / 'tool_packs.json').load()
            always_on = catalog.always_on(frozenset(databases.installed_modules(database)))
            self.assertIn('partners.read', always_on)
            self.assertLessEqual(set(always_on), set(facts.tool_packs))
        with self.subTest('a database nobody opened yet has no store'):
            self.assertEqual(facts.stores, ())
        with self.subTest('the currency step was read, and the warehouse step was not because the stock module is absent'):
            self.assertIn(facts.setup.get('company_currency_krw'), (True, False))
            self.assertNotIn('warehouse', facts.setup)
        with self.subTest('the installed modules are not the business of this reader'):
            self.assertIsNone(facts.installed_modules)

    def test_a_write_slipped_into_the_fact_script_is_refused_by_the_database(self):
        """The script is copied with one extra line that writes a setting and commits. Without the read-only statement at
        its top that line would succeed and the setting would stay."""
        databases = PostgresTenantDatabase(filestore_root=FILESTORE)
        if not databases.exists('smb_os_tpl_core'):
            self.skipTest('smb_os_tpl_core does not exist')
        database = 'smb_os_t_ut' + uuid4().hex[:8]
        self.addCleanup(databases.drop, database)
        databases.clone('smb_os_tpl_core', database)
        admin = OdooShellTenantAdmin(root=ROOT, python=ROOT / '.venv-smb' / 'Scripts' / 'python.exe',
                                     config=ROOT / '.local' / 'smb-os' / 'odoo.conf', log_dir=ROOT / '.local' / 'smb-os' / 'tenants-test')
        lines = (SCRIPTS / 'acceptance_facts.py').read_text(encoding='utf-8').splitlines()
        self.assertIn('READ ONLY', lines[0])
        write = "env['ir.config_parameter'].sudo().set_str('acceptance.write_probe', '1'); env.cr.commit()"
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / '_prelude.py').write_text((SCRIPTS / '_prelude.py').read_text(encoding='utf-8'), encoding='utf-8')
            (Path(folder) / 'acceptance_facts.py').write_text('\n'.join([lines[0], write, *lines[1:]]) + '\n', encoding='utf-8')
            with mock.patch('saas.infrastructure.odoo_shell_admin.SCRIPTS', Path(folder)):
                with self.assertRaises(OdooCommandError):
                    admin.read_acceptance_facts(database, (), ())
            with self.subTest('the same copy without the read-only statement does write, so the refusal came from that statement'):
                (Path(folder) / 'acceptance_facts.py').write_text('\n'.join([write, *lines[1:]]) + '\n', encoding='utf-8')
                with mock.patch('saas.infrastructure.odoo_shell_admin.SCRIPTS', Path(folder)):
                    admin.read_acceptance_facts(database, (), ())
                self.assertEqual(count(database, "ir_config_parameter WHERE key = 'acceptance.write_probe'"), 1)


if __name__ == '__main__':
    unittest.main()
