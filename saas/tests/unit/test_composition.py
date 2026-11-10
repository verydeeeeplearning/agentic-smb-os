"""The composition root builds every use case without touching a database, and the gateway only with a readable key."""

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from saas.application.errors import MissingSecretError
from saas.infrastructure.composition import ControlPlane, ControlPlaneSettings


class CompositionTest(unittest.TestCase):
    def test_every_use_case_can_be_built_without_connecting_to_anything(self):
        plane = ControlPlane(ControlPlaneSettings(pg_port=1))  # nothing listens there: building must not connect
        for name in ('provision_tenant', 'change_plan', 'suspend_tenant', 'resume_tenant', 'rotate_service_keys', 'backup_tenant',
                     'delete_tenant', 'acquire_lease', 'renew_lease', 'release_lease', 'assign_worker', 'change_model_budget',
                     'report_model_usage', 'show_plan_tool_packs', 'backup_dump', 'restore_backup', 'scheduled_backups', 'prune_backups',
                     'upgrade_cell', 'cell_health', 'export_usage', 'change_package', 'compute_package_closure',
                     'build_plan_template'):
            with self.subTest(use_case=name):
                self.assertTrue(hasattr(getattr(plane, name), 'execute'))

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
        self.assertEqual(settings.upgrade_modules, ('agentic_smb', 'agentic_smb_replenishment'))

    def test_the_default_budget_is_the_documented_development_value(self):
        self.assertEqual(ControlPlaneSettings().model_budget_micro_usd, 2_000_000)


if __name__ == '__main__':
    unittest.main()
