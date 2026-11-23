"""The composition root builds every use case without touching a database, and the gateway only with a readable key."""

import contextlib
import json
import os
import shutil
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock
from xml.etree import ElementTree

from saas.application.dtos import RenderServicesRequest
from saas.application.errors import MissingSecretError, SecretStoreError
from saas.domain.errors import InvalidCellError, UnknownCellError
from saas.domain.secret import Secret
from saas.infrastructure.cell_registry import CellRegistry
from saas.infrastructure.composition import KEY_FILE_VARIABLE, ControlPlane, ControlPlaneSettings
from saas.infrastructure.encrypted_secret_store import EncryptedFileSecretStore
from saas.infrastructure.file_secret_store import FileSecretStore


class CompositionTest(unittest.TestCase):
    def test_every_use_case_can_be_built_without_connecting_to_anything(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        plane = ControlPlane(ControlPlaneSettings(pg_port=1, secrets_dir=Path(folder.name)))  # no database or deployment secrets
        for name in ('provision_tenant', 'change_plan', 'suspend_tenant', 'resume_tenant', 'rotate_service_keys', 'backup_tenant',
                     'delete_tenant', 'acquire_lease', 'renew_lease', 'release_lease', 'assign_worker', 'change_model_budget',
                     'report_model_usage', 'show_plan_tool_packs', 'backup_dump', 'restore_backup', 'scheduled_backups', 'prune_backups',
                     'upgrade_cell', 'cell_health', 'export_usage', 'change_package', 'compute_package_closure',
                     'build_plan_template', 'run_acceptance', 'draft_package', 'list_bundles', 'register_connector', 'list_connectors',
                     'list_cells', 'request_trial_run', 'check_custom_module', 'register_replenishment', 'render_services',
                     'upgrade_planner'):
            with self.subTest(use_case=name):
                self.assertTrue(hasattr(getattr(plane, name), 'execute'))

    def test_service_files_are_local_and_existing_definitions_are_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            render = ControlPlane(ControlPlaneSettings(pg_port=1)).render_services.execute
            linux = RenderServicesRequest('shared', 'systemd', folder / 'linux', '/srv/Store OS', '/usr/bin/python3',
                                          'store-os', 'control', 'runtime', 54330)
            windows = replace(linux, target='windows', out=folder / 'windows', root=r'C:\Store OS',
                              python=r'C:\Store OS\python.exe', run_as=r'STOREOS\store-os')
            self.assertEqual((len(render(linux)), len(render(windows))), (10, 7))
            backup = (linux.out / 'smb-shared-backups.service').read_text(encoding='utf-8')
            self.assertIn('WorkingDirectory=/srv/Store OS', backup)
            self.assertIn('"scheduled-backups" "--interval-hours" "24" "--verify"', backup)
            health = ElementTree.parse(windows.out / 'smb-shared-health.xml')
            self.assertEqual(health.findtext('.//{*}Repetition/{*}Interval'), 'PT5M')
            with self.assertRaisesRegex(ValueError, 'already exists'):
                render(linux)
            self.assertEqual((linux.out / 'smb-shared-backups.service').read_text(encoding='utf-8'), backup)

    def test_the_replenishment_registration_knows_the_service_account_that_runs_the_monitor(self):
        plane = ControlPlane(ControlPlaneSettings(pg_port=1))
        self.assertEqual({role.name: role.login for role in plane.register_replenishment._roles}['replenishment_worker'], 'svc_replenishment_worker')

    def test_the_gateway_is_built_from_a_key_file_and_listens_where_it_is_told(self):
        with tempfile.TemporaryDirectory() as directory:
            key_file = Path(directory) / 'model.env'
            key_file.write_text('OPENAI_API_KEY=sk-test-only\n', encoding='utf-8')
            settings = replace(ControlPlaneSettings(), model_key_file=key_file, model_provider_url='http://127.0.0.1:9/v1')
            server = ControlPlane(settings).model_gateway_server('127.0.0.1', 0)
            try:
                self.assertEqual(server.address[0], '127.0.0.1')
                self.assertGreater(server.address[1], 0)
            finally:
                server.close()

    def test_a_gateway_without_a_key_does_not_start(self):
        with tempfile.TemporaryDirectory() as directory:
            settings = replace(ControlPlaneSettings(), model_key_file=Path(directory) / 'missing.env')
            with self.assertRaises(MissingSecretError):
                ControlPlane(settings).model_gateway_server('127.0.0.1', 0)

    def test_the_backup_tools_are_taken_from_the_tool_folder_when_it_has_them_and_from_the_path_otherwise(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            for name in ('pg_dump', 'pg_restore'):
                (folder / f'{name}.exe').write_bytes(b'')
                (folder / name).write_bytes(b'')
            plane = ControlPlane(replace(ControlPlaneSettings(), pg_bin_dir=folder))
            self.assertIn(str(folder), plane.pg_tool('pg_dump'))
            self.assertIn('pg_restore', plane.pg_tool('pg_restore'))
        plane = ControlPlane(replace(ControlPlaneSettings(), pg_bin_dir=None))
        self.assertTrue(plane.pg_tool('pg_dump_does_not_exist_xyz').endswith('pg_dump_does_not_exist_xyz'))

    def test_the_provisional_operations_defaults_are_the_documented_ones(self):
        settings = ControlPlaneSettings()
        self.assertEqual((settings.retention.keep_last, settings.retention.keep_days, settings.retention.deleted_tenant_days), (7, 14, 30))
        self.assertEqual((settings.thresholds.provisioning_minutes, settings.thresholds.lease_grace_seconds, settings.thresholds.budget_warn_ratio,
                          settings.thresholds.backup_max_age_hours, settings.thresholds.restore_check_max_age_days), (30, 60, 0.8, 36, 7))
        plane = ControlPlane(settings)
        self.assertTrue({'agentic_smb', 'agentic_smb_workspace', 'agentic_smb_rules', 'agentic_smb_pos_sales',
                         'agentic_smb_replenishment', 'agentic_smb_accountant', 'hr_attendance'}
                        <= set(plane.upgrade_cell._catalog_modules))
        self.assertIn('smb_os_tpl_base', plane._package_templates)

    def test_the_default_budget_is_the_documented_development_value(self):
        self.assertEqual(ControlPlaneSettings().model_budget_micro_usd, 2_000_000)


class CellWiringTest(unittest.TestCase):
    """Which cell a process works in decides its customers, its module folders, its Odoo configuration and its address."""

    CELLS = {'cells': [
        {'name': 'shared', 'title': 'Shared', 'odoo_config': 'shared.conf', 'odoo_url_template': 'http://{tenant_id}.localhost:8069',
         'code_version': 'main', 'custom_modules_allowed': False},
        {'name': 'cafe1cell', 'title': 'Cafe 1', 'odoo_config': 'cells/cafe1cell.conf',
         'odoo_url_template': 'http://{tenant_id}.localhost:8079', 'code_version': 'main+cafe1', 'custom_modules_allowed': True}]}

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        shutil.copytree(ControlPlaneSettings().root / 'saas' / 'config', self.root / 'saas' / 'config')  # the other catalogs, as they are
        (self.root / 'saas' / 'config' / 'cells.json').write_text(json.dumps(self.CELLS), encoding='utf-8')

    def module(self, folder, name):
        (self.root / folder / name).mkdir(parents=True)
        (self.root / folder / name / '__manifest__.py').write_text("{'name': 'x', 'depends': ['base']}", encoding='utf-8')

    def plane(self, **changes):
        return ControlPlane(ControlPlaneSettings(root=self.root, pg_port=1, secrets_dir=self.root / 'secrets', **changes))

    def test_the_default_is_the_shared_cell_and_its_registry_is_scoped_to_it(self):
        plane = ControlPlane(ControlPlaneSettings(pg_port=1))
        self.assertEqual((plane.cell.name, plane.cell.custom_modules_allowed), ('shared', False))
        self.assertIsInstance(plane.registry, CellRegistry)
        self.assertIsNot(plane.registry, plane.all_tenants)                       # the whole deployment is a different object

    def test_a_cells_file_named_in_the_settings_replaces_the_one_of_the_deployment(self):
        other = self.root / 'other-cells.json'
        other.write_text(json.dumps({'cells': [self.CELLS['cells'][0], dict(self.CELLS['cells'][1], name='extra1')]}), encoding='utf-8')
        self.assertEqual(self.plane(cells_file=other).cells.names(), ('shared', 'extra1'))

    def test_a_cell_that_is_not_in_the_catalog_is_refused_when_it_is_needed(self):
        with self.assertRaises(UnknownCellError):
            _ = self.plane(cell='nocell').cell

    def test_a_dedicated_cell_has_its_own_configuration_and_address(self):
        plane = self.plane(cell='cafe1cell')
        self.assertEqual((plane.cell.name, plane._odoo_config, plane._odoo_url_template),
                         ('cafe1cell', self.root / 'cells/cafe1cell.conf', 'http://{tenant_id}.localhost:8079'))

    def test_what_the_settings_choose_is_stronger_than_what_the_cell_says(self):
        plane = self.plane(cell='cafe1cell', odoo_config=self.root / 'other.conf', odoo_url_template='http://{tenant_id}.test:1')
        self.assertEqual((plane._odoo_config, plane._odoo_url_template), (self.root / 'other.conf', 'http://{tenant_id}.test:1'))

    def test_the_modules_of_a_cell_are_the_folders_of_its_addons_path(self):
        self.module('cells/addons', 'customer_cafe1_loyalty')
        self.module('elsewhere', 'not_in_the_cell')
        (self.root / 'cells' / 'cafe1cell.conf').write_text('\n'.join(['[options]', f'addons_path = {self.root / "cells" / "addons"}', '']),
                                                            encoding='utf-8')
        self.assertEqual(sorted(self.plane(cell='cafe1cell')._manifests.read_all()), ['customer_cafe1_loyalty'])

    def test_a_dedicated_cell_without_its_configuration_does_not_fall_back_to_the_folders_of_the_repository(self):
        with self.assertRaises(InvalidCellError):
            self.plane(cell='cafe1cell')._manifests

    def test_the_shared_cell_without_a_configuration_yet_reads_the_folders_of_the_repository(self):
        self.module('custom_addons', 'agentic_demo')
        self.assertEqual(sorted(self.plane()._manifests.read_all()), ['agentic_demo'])

    def test_the_use_cases_that_depend_on_the_cell_are_built(self):
        (self.root / 'cells').mkdir()
        (self.root / 'cells' / 'cafe1cell.conf').write_text('\n'.join(['[options]', 'addons_path = cells/addons', '']), encoding='utf-8')
        plane = self.plane(cell='cafe1cell')
        for name in ('provision_tenant', 'change_package', 'list_cells'):
            with self.subTest(use_case=name):
                self.assertTrue(hasattr(getattr(plane, name), 'execute'))


class SecretStoreChoiceTest(unittest.TestCase):
    """Which secret store a deployment uses is decided by one key file, named in the environment and nowhere else."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.secrets_dir, self.key_file = self.folder / 'secrets', self.folder / 'keys' / 'secret-store.key'

    def plane(self, key_file=None):
        return ControlPlane(replace(ControlPlaneSettings(), secrets_dir=self.secrets_dir, secret_key_file=key_file))

    def keyed_plane(self):
        ControlPlane.new_secret_key(self.key_file)
        return self.plane(self.key_file)

    def keyed_plane_again(self):
        return self.plane(self.key_file)

    def test_without_a_key_file_the_development_store_is_used_and_says_so(self):
        with mock.patch.dict(os.environ):
            os.environ.pop(KEY_FILE_VARIABLE, None)
            self.assertIsNone(ControlPlaneSettings().secret_key_file)
        plane = self.plane()
        self.assertIsInstance(plane.secrets, FileSecretStore)
        self.assertFalse(plane.secrets_encrypted)

    def test_the_key_file_named_in_the_environment_switches_to_the_encrypted_store(self):
        with mock.patch.dict(os.environ, {KEY_FILE_VARIABLE: str(self.key_file)}):
            self.assertEqual(ControlPlaneSettings().secret_key_file, self.key_file)
        plane = self.keyed_plane()
        self.assertIsInstance(plane.secrets, EncryptedFileSecretStore)
        self.assertTrue(plane.secrets_encrypted)
        plane.secrets.put('cafe1', 'admin_password', Secret('VALUE-ONE'))
        self.assertEqual(self.plane(self.key_file).secrets.get('cafe1', 'admin_password'), Secret('VALUE-ONE'))
        self.assertNotIn(b'VALUE-ONE', (self.secrets_dir / 'cafe1.secrets.json').read_bytes())

    def test_once_secrets_are_encrypted_a_command_without_the_key_is_refused_and_writes_no_plain_file(self):
        self.keyed_plane().secrets.put('cafe1', 'admin_password', Secret('VALUE-ONE'))
        with self.assertRaisesRegex(SecretStoreError, KEY_FILE_VARIABLE):
            self.plane().secrets
        self.assertFalse((self.secrets_dir / 'cafe1.json').exists())
        self.keyed_plane_again().secrets.delete_all('cafe1')            # the last encrypted tenant is gone: development again
        self.assertIsInstance(self.plane().secrets, FileSecretStore)

    def test_a_key_file_that_is_missing_or_kept_with_the_secrets_is_refused(self):
        with self.assertRaises(SecretStoreError):
            self.plane(self.key_file).secrets
        inside = self.secrets_dir / 'nested' / 'secret-store.key'
        ControlPlane.new_secret_key(inside)
        with self.assertRaisesRegex(SecretStoreError, 'outside'):
            self.plane(inside).secrets

    def test_a_new_key_never_replaces_a_key_file(self):
        ControlPlane.new_secret_key(self.key_file)
        content = self.key_file.read_bytes()
        with self.assertRaises(SecretStoreError):
            ControlPlane.new_secret_key(self.key_file)
        self.assertEqual(self.key_file.read_bytes(), content)

    def test_the_secrets_of_the_development_store_are_moved_into_the_encrypted_store(self):
        plain = FileSecretStore(self.secrets_dir)
        plain.put('cafe1', 'admin_password', Secret('ADMIN-VALUE'))
        plain.put('cafe1', 'service/control_worker', Secret('KEY-VALUE'))
        plain.put('cafe2', 'gateway_token', Secret('TOKEN-VALUE'))
        plane = self.keyed_plane()
        self.assertEqual(plane.encrypt_secrets(), {'cafe1': {'moved': 2, 'already_encrypted': 0}, 'cafe2': {'moved': 1, 'already_encrypted': 0}})
        self.assertEqual(sorted(path.name for path in self.secrets_dir.iterdir()), ['.lock', 'cafe1.secrets.json', 'cafe2.secrets.json'])
        self.assertEqual(plane.secrets.get('cafe1', 'service/control_worker'), Secret('KEY-VALUE'))
        self.assertEqual(plane.secrets.get('cafe2', 'gateway_token'), Secret('TOKEN-VALUE'))
        stored = b''.join(path.read_bytes() for path in self.secrets_dir.iterdir())
        for value in (b'ADMIN-VALUE', b'KEY-VALUE', b'TOKEN-VALUE'):
            self.assertNotIn(value, stored)
        self.assertEqual(plane.encrypt_secrets(), {})  # nothing is left to move

    def test_a_value_that_is_already_encrypted_is_never_replaced_by_the_older_plain_one(self):
        plane = self.keyed_plane()
        plane.secrets.put('cafe1', 'service/control_worker', Secret('NEW-KEY'))
        plain = FileSecretStore(self.secrets_dir)
        plain.put('cafe1', 'service/control_worker', Secret('OLD-KEY'))
        plain.put('cafe1', 'admin_password', Secret('ADMIN-VALUE'))
        self.assertEqual(plane.encrypt_secrets(), {'cafe1': {'moved': 1, 'already_encrypted': 1}})
        self.assertEqual(plane.secrets.get('cafe1', 'service/control_worker'), Secret('NEW-KEY'))
        self.assertEqual(plane.secrets.get('cafe1', 'admin_password'), Secret('ADMIN-VALUE'))
        self.assertFalse((self.secrets_dir / 'cafe1.json').exists())

    def new_key(self):
        path = self.folder / 'keys' / 'next.key'
        ControlPlane.new_secret_key(path)
        return path

    def test_the_key_of_the_encrypted_store_is_changed_to_the_key_in_the_new_file(self):
        plane = self.keyed_plane()
        plane.secrets.put('cafe1', 'admin_password', Secret('ADMIN-VALUE'))
        plane.secrets.put('cafe2', 'gateway_token', Secret('TOKEN-VALUE'))
        successor = self.new_key()
        report = plane.rekey_secrets(successor)
        self.assertEqual(report['tenants'], {'cafe1': {'rekeyed': 1, 'already_new': 0}, 'cafe2': {'rekeyed': 1, 'already_new': 0}})
        self.assertEqual(self.plane(successor).secrets.get('cafe1', 'admin_password'), Secret('ADMIN-VALUE'))
        self.assertEqual(self.plane(successor).secrets.get('cafe2', 'gateway_token'), Secret('TOKEN-VALUE'))
        with self.assertRaises(SecretStoreError):
            plane.secrets.get('cafe1', 'admin_password')        # the plane that still has the old key is told, not answered with nothing
        self.assertTrue(Path(report['backup']).is_dir())

    def test_a_check_of_the_key_change_changes_nothing(self):
        plane = self.keyed_plane()
        plane.secrets.put('cafe1', 'admin_password', Secret('ADMIN-VALUE'))
        before = (self.secrets_dir / 'cafe1.secrets.json').read_bytes()
        report = plane.rekey_secrets(self.new_key(), dry_run=True)
        self.assertTrue(report['dry_run'])
        self.assertEqual((self.secrets_dir / 'cafe1.secrets.json').read_bytes(), before)
        self.assertEqual(plane.secrets.get('cafe1', 'admin_password'), Secret('ADMIN-VALUE'))

    def test_the_key_cannot_be_changed_without_a_key(self):
        FileSecretStore(self.secrets_dir).put('cafe1', 'admin_password', Secret('ADMIN-VALUE'))
        with self.assertRaisesRegex(SecretStoreError, KEY_FILE_VARIABLE):
            self.plane().rekey_secrets(self.new_key())
        self.assertTrue((self.secrets_dir / 'cafe1.json').exists())

    def test_the_new_key_is_kept_outside_the_secrets_and_is_another_key(self):
        plane = self.keyed_plane()
        plane.secrets.put('cafe1', 'admin_password', Secret('ADMIN-VALUE'))
        inside = self.secrets_dir / 'nested' / 'next.key'
        ControlPlane.new_secret_key(inside)
        before = (self.secrets_dir / 'cafe1.secrets.json').read_bytes()
        with self.assertRaisesRegex(SecretStoreError, 'outside'):
            plane.rekey_secrets(inside)
        with self.assertRaisesRegex(SecretStoreError, 'differ'):
            plane.rekey_secrets(self.key_file)
        with self.assertRaises(SecretStoreError):
            plane.rekey_secrets(self.folder / 'keys' / 'missing.key')
        self.assertEqual((self.secrets_dir / 'cafe1.secrets.json').read_bytes(), before)

    def test_moving_needs_the_key(self):
        FileSecretStore(self.secrets_dir).put('cafe1', 'admin_password', Secret('ADMIN-VALUE'))
        with self.assertRaises(SecretStoreError):
            self.plane().encrypt_secrets()
        self.assertTrue((self.secrets_dir / 'cafe1.json').exists())

    def test_the_providers_come_from_the_product_addons_and_from_the_folders_that_are_added(self):
        self.assertEqual(sorted(self.plane().providers.load()), ['toss_place'])
        root = ControlPlaneSettings().root
        added = replace(ControlPlaneSettings(), provider_addon_dirs=(root / 'custom_addons', root / 'dev' / 'smb_os' / 'addons'))
        self.assertEqual(sorted(ControlPlane(added).providers.load()), ['sample_pos', 'toss_place'])

    def test_the_acceptance_checks_judge_a_connector_by_the_providers_the_control_plane_knows(self):
        plane = self.plane()
        self.assertIs(plane.run_acceptance._providers, plane.providers)


class RekeyKeyFilePathTest(unittest.TestCase):
    """The key file of the change has to be outside the secrets folder, whichever way the paths are written."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name).resolve()
        self.secrets_dir = self.folder / 'secrets'
        self.key_file = self.folder / 'keys' / 'secret-store.key'
        ControlPlane.new_secret_key(self.key_file)

    def plane(self, secrets_dir):
        return ControlPlane(replace(ControlPlaneSettings(), secrets_dir=secrets_dir, secret_key_file=self.key_file))

    def test_a_new_key_file_given_as_a_relative_path_into_the_secrets_folder_is_refused(self):
        plane = self.plane(self.secrets_dir)
        plane.secrets.put('cafe1', 'admin_password', Secret('ADMIN-VALUE'))
        ControlPlane.new_secret_key(self.secrets_dir / 'next.key')
        before = (self.secrets_dir / 'cafe1.secrets.json').read_bytes()
        with contextlib.chdir(self.folder), self.assertRaisesRegex(SecretStoreError, 'outside'):
            plane.rekey_secrets(Path('secrets') / 'next.key')
        self.assertEqual((self.secrets_dir / 'cafe1.secrets.json').read_bytes(), before)

    def test_a_secrets_folder_given_as_a_relative_path_still_refuses_a_key_file_inside_it(self):
        with contextlib.chdir(self.folder):
            plane = self.plane(Path('secrets'))
            plane.secrets.put('cafe1', 'admin_password', Secret('ADMIN-VALUE'))
            inside = self.secrets_dir / 'next.key'
            ControlPlane.new_secret_key(inside)
            with self.assertRaisesRegex(SecretStoreError, 'outside'):
                plane.rekey_secrets(inside)

    def test_a_key_file_beside_the_secrets_folder_is_not_taken_for_one_inside_it(self):
        plane = self.plane(self.secrets_dir)
        plane.secrets.put('cafe1', 'admin_password', Secret('ADMIN-VALUE'))
        neighbour = self.folder / 'secrets-keys' / 'next.key'       # starts with the name of the folder, but is not inside it
        ControlPlane.new_secret_key(neighbour)
        self.assertEqual(plane.rekey_secrets(neighbour, dry_run=True)['tenants'], {'cafe1': {'rekeyed': 1, 'already_new': 0}})


if __name__ == '__main__':
    unittest.main()
