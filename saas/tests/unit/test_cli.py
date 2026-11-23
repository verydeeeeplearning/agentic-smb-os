"""The command line: output shape, exit codes and the rule that only reveal-secret prints a secret."""

import contextlib
import io
import json
import shutil
import tempfile
import types
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

from saas.application.backup_tenant import BackupTenant
from saas.application.errors import DatabaseOperationError
from saas.application.change_plan import ChangePlan
from saas.application.check_custom_module import CheckCustomModule
from saas.application.compute_package_closure import ComputePackageClosure
from saas.application.draft_package import DraftPackage, ListBundles
from saas.application.validate_intake import ValidateIntake
from saas.application.list_cells import ListCells
from saas.application.monitor_assignments import ListMonitorAssignments
from saas.application.register_connector import ListConnectors, RegisterConnector
from saas.application.rotate_service_keys import RotateServiceKeys
from saas.application.schedule_assignments import ListScheduleAssignments
from saas.infrastructure.bundle_catalog_json import read_package_spec, write_package_spec
from saas.infrastructure.intake_json import JsonIntakeReader
from saas.infrastructure.custom_module_check import CustomModuleFolderReader
from saas.infrastructure.cli import main
from saas.infrastructure.composition import ControlPlane, ControlPlaneSettings
from saas.application.tenant_queries import ListAcceptanceRuns, ListBackups, ListTenants, ShowPackageRevisions, ShowTenant
from saas.domain.cell import CellCatalog
from saas.tests.fakes import DEDICATED_CELL, REPLENISHMENT_WORKER, ROLES, SHARED_CELL, World
from saas.application.dtos import AcquireLeaseRequest, BuildTemplateResult
from saas.application.plan_tool_packs import ShowPlanToolPacks
from saas.application.errors import BackupRestoreError, OdooCommandError, SecretStoreError
from saas.domain.acceptance import StoreFacts, WorkflowFacts
from saas.tests.wiring import (acquire_lease, backup_dump, cell_health, change_model_budget, change_package, delete_tenant, export_usage, provision_tenant,
                               prune_backups, register_replenishment, report_model_usage, request_trial_run, restore_backup, resume_tenant, run_acceptance, scheduled_backups,
                               suspend_tenant, upgrade_cell)

LIFETIME = timedelta(days=90)


class FakePlane:
    """Stands in for ControlPlane: the same attribute names, built from the in-memory fakes."""

    def __init__(self, settings):
        self.settings = settings
        w = self.world = World()
        self.registry, self.secrets = w.registry, w.secrets
        self.list_tenants = ListTenants(w.registry)
        self.show_tenant = ShowTenant(w.registry)
        self.show_package_revisions = ShowPackageRevisions(w.registry, w.registry, w.registry)
        self.list_acceptance_runs = ListAcceptanceRuns(w.registry, w.registry)
        self.list_backups = ListBackups(w.registry)
        self.provision_tenant = provision_tenant(w)
        self.change_plan = ChangePlan(w.registry, w.databases, w.runner, w.admin, w.manifests, w.catalog, w.tool_pack_catalog)
        self.suspend_tenant = suspend_tenant(w)
        self.resume_tenant = resume_tenant(w)
        self.rotate_service_keys = RotateServiceKeys(w.registry, w.admin, w.secrets, w.clock, ROLES, key_lifetime=LIFETIME)
        self.backup_tenant = BackupTenant(w.registry, w.backups, w.clock)
        self.backup_dump = backup_dump(w)
        self.restore_backup = restore_backup(w)
        self.scheduled_backups = scheduled_backups(w)
        self.upgrade_cell = upgrade_cell(w, catalog_modules=('agentic_smb', 'agentic_smb_workspace', 'agentic_smb_pos_sales'))
        self.export_usage = export_usage(w)
        self.delete_tenant = delete_tenant(w)
        self.show_plan_tool_packs = ShowPlanToolPacks(w.manifests, w.catalog, w.tool_pack_catalog)
        self.leases = w.leases
        self.change_model_budget = change_model_budget(w)
        self.change_package = change_package(w)
        self.schedule_assignments = ListScheduleAssignments(w.registry, w.registry)
        self.monitor_assignments = ListMonitorAssignments(w.registry, w.registry)
        self.run_acceptance = run_acceptance(w)
        self.request_trial_run = request_trial_run(w)
        self.register_replenishment = register_replenishment(w)
        self.check_custom_module = CheckCustomModule(CustomModuleFolderReader(), w.manifests)
        self.list_cells = ListCells(types.SimpleNamespace(load=lambda: CellCatalog((SHARED_CELL, DEDICATED_CELL))), w.registry)
        self.read_package = read_package_spec
        self.write_package = write_package_spec
        self.draft_package = DraftPackage(w.bundles)
        self.validate_intake = ValidateIntake(JsonIntakeReader())
        self.list_bundles = ListBundles(w.bundles)
        self.compute_package_closure = ComputePackageClosure(w.manifests, w.bundles)
        self.register_connector = RegisterConnector(w.registry, w.providers, w.secrets, w.admin)
        self.list_connectors = ListConnectors(w.registry, w.secrets)
        self.secrets_encrypted = True
        self.made_keys = []  # the key files the command line asked for
        self.new_secret_key = self.made_keys.append
        self.encrypt_secrets = lambda: {'cafe1': {'moved': 5, 'already_encrypted': 0}}
        self.rekeyed = []  # the key changes the command line asked for
        self.rekey_secrets = lambda new_key_file, dry_run=False: self.rekeyed.append((new_key_file, dry_run)) or {
            'dry_run': dry_run, 'old_key_id': 'aaaa', 'new_key_id': 'bbbb', 'backup': None if dry_run else 'secrets.before-rekey-x',
            'tenants': {'cafe1': {'rekeyed': 5, 'already_new': 0}}}
        self.built = []  # the template requests the command line made
        self.build_plan_template = types.SimpleNamespace(
            execute=lambda request: self.built.append(request) or BuildTemplateResult('built', request.database_name, 2, 0))
        self.report_model_usage = report_model_usage(w)
        self.prepared = []
        self.registry.ensure_schema = lambda: self.prepared.append('control database')
        self.runtime_store = types.SimpleNamespace(ensure_database=lambda: self.prepared.append('runtime database'))
        self.servers = []

    # Like the real ControlPlane, these two follow the settings of the command that is being run.
    @property
    def prune_backups(self):
        return prune_backups(self.world, self.settings.retention)

    @property
    def cell_health(self):
        return cell_health(self.world, self.settings.thresholds)

    def model_gateway_server(self, host, port):
        server = FakeGatewayServer(host, port)
        self.servers.append(server)
        return server


class FakeGatewayServer:
    def __init__(self, host, port):
        self.address, self.served, self.closed = (host, port), False, False

    def serve_forever(self):
        self.served = True

    def close(self):
        self.closed = True


class CliCase(unittest.TestCase):
    def setUp(self):
        self.plane = None

    def factory(self, settings):
        if self.plane is None:
            self.plane = FakePlane(settings)
        self.plane.settings = settings  # one world for the whole test, the settings of the command that runs now
        return self.plane

    def run_cli(self, *argv, stdin=''):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), mock.patch('sys.stdin', io.StringIO(stdin)):
            code = main(list(argv), plane_factory=self.factory)
        return code, out.getvalue(), err.getvalue()

    def provision(self, tenant='cafe1', key='k1'):
        return self.run_cli('provision', '--tenant', tenant, '--plan', 'starter', '--request-key', key)



class IntakeCliTest(CliCase):
    def test_shipped_intake_validates_and_drafts_without_a_database_write(self):
        config = Path(__file__).resolve().parents[2] / 'config'
        source = config / 'intake.example.json'
        code, out, err = self.run_cli('intake-validate', '--file', str(source))
        self.assertEqual((code, err, json.loads(out)), (0, '', {'valid': True, 'weekly_baseline_minutes': 160}))
        journal_size = len(self.plane.world.journal)
        self.plane.draft_package = DraftPackage(ControlPlane()._bundles)
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        draft_source = folder / 'intake.json'
        form = json.loads(source.read_text(encoding='utf-8'))
        form['tasks'] = [task for task in form['tasks'] if 'replenishment' not in task['covers']]
        draft_source.write_text(json.dumps(form, ensure_ascii=False), encoding='utf-8')
        code, out, err = self.run_cli('package-draft', '--tenant', 'cafe1', '--intake', str(draft_source), '--bundles', 'purchase.orders')
        self.assertEqual((code, err), (0, ''))
        result = json.loads(out)
        self.assertIn('pos.toss_sales', result['package']['bundles'])
        self.assertIn('sales.orders', result['package']['bundles'])
        self.assertIn('purchase.orders', result['package']['bundles'])
        self.assertNotIn('purchase.orders', result['intake']['suggested_bundles'])
        self.assertEqual(result['intake']['weekly_baseline_minutes'], 100)
        self.assertEqual(result['intake']['unmatched_tasks'], ['주간 진열 사진 정리'])
        self.assertEqual(len(self.plane.world.journal), journal_size)

    def test_invalid_intake_exits_two_and_creates_no_draft_file(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        source = folder / 'bad.json'
        destination = folder / 'package.json'
        source.write_text('{"business_type": "", "employee_count": -1, "tasks": []}', encoding='utf-8')
        for command in (('intake-validate', '--file', str(source)),
                        ('package-draft', '--tenant', 'cafe1', '--intake', str(source), '--out', str(destination))):
            with self.subTest(command=command[0]):
                code, out, err = self.run_cli(*command)
                self.assertEqual((code, out), (2, ''))
                errors = json.loads(err)['errors']
                self.assertEqual(len(errors), 2)
                self.assertFalse(destination.exists())


class CliTest(CliCase):
    def test_provision_prints_the_tenant_as_json_without_any_secret(self):
        code, out, err = self.provision()
        view = json.loads(out)
        self.assertEqual((code, err), (0, ''))
        self.assertEqual((view['tenant']['tenant_id'], view['tenant']['status'], view['created']), ('cafe1', 'active', True))
        for secret in self.plane.world.generator.issued + [self.plane.secrets.get('cafe1', 'service/control_worker').reveal()]:
            self.assertNotIn(secret, out)

    def test_repeating_provision_with_the_same_key_reports_created_false(self):
        self.provision()
        code, out, _ = self.provision()
        self.assertEqual((code, json.loads(out)['created']), (0, False))

    def test_reveal_secret_prints_only_the_requested_value(self):
        self.provision()
        code, out, _ = self.run_cli('reveal-secret', '--tenant', 'cafe1', '--name', 'admin_password')
        self.assertEqual((code, out.strip()), (0, self.plane.secrets.get('cafe1', 'admin_password').reveal()))

    def test_reveal_secret_for_a_missing_name_exits_3(self):
        self.provision()
        code, out, err = self.run_cli('reveal-secret', '--tenant', 'cafe1', '--name', 'nothing')
        self.assertEqual((code, out), (3, ''))
        self.assertIn('SecretNotFound', err)

    def test_the_whole_lifecycle_through_commands(self):
        self.provision()
        steps = [('change-plan', '--plan', 'growth'), ('suspend',), ('backup',), ('resume',), ('rotate-keys',), ('suspend',), ('backup',)]
        for step in steps:
            code, out, err = self.run_cli(step[0], '--tenant', 'cafe1', *step[1:])
            self.assertEqual(code, 0, (step, err))
        code, out, _ = self.run_cli('delete', '--tenant', 'cafe1', '--confirm', 'cafe1')
        self.assertEqual((code, json.loads(out)['status']), (0, 'deleted'))
        code, out, _ = self.run_cli('list')
        self.assertEqual([item['status'] for item in json.loads(out)], ['deleted'])

    def test_a_refused_deletion_exits_2_and_names_the_error_on_stderr(self):
        self.provision()
        code, out, err = self.run_cli('delete', '--tenant', 'cafe1', '--confirm', 'cafe1')
        self.assertEqual((code, out), (2, ''))
        self.assertEqual(json.loads(err)['error'], 'DeletionNotAllowedError')
        self.assertTrue(self.plane.world.databases.exists('smb_os_t_cafe1'))

    def test_a_failing_database_or_odoo_process_exits_1_without_a_traceback(self):
        self.provision()

        def broken(request):
            raise DatabaseOperationError('PostgresTenantDatabase.drop: ObjectInUse: database is being accessed')

        self.plane.suspend_tenant.execute = broken
        code, out, err = self.run_cli('suspend', '--tenant', 'cafe1')
        self.assertEqual((code, out, json.loads(err)['error']), (1, '', 'DatabaseOperationError'))

    def test_plan_tool_packs_prints_what_a_plan_switches_on_and_what_is_always_on(self):
        code, out, err = self.run_cli('plan-tool-packs', '--plan', 'growth', '--country', 'KR')
        self.assertEqual((code, err), (0, ''))
        self.assertEqual(json.loads(out), {'plan_name': 'growth', 'tool_packs': ['crm.followup', 'shop.stock'], 'always_on': ['core.base']})

    def test_plan_tool_packs_for_an_unknown_plan_exits_2(self):
        code, out, err = self.run_cli('plan-tool-packs', '--plan', 'enterprise')
        self.assertEqual((code, out, json.loads(err)['error']), (2, '', 'UnknownPlanError'))

    def test_show_reports_an_unknown_tenant_as_an_error(self):
        code, out, err = self.run_cli('show', '--tenant', 'nobody')
        self.assertEqual((code, out, json.loads(err)['error']), (2, '', 'TenantNotFoundError'))

    def test_show_prints_a_known_tenant(self):
        self.provision()
        code, out, _ = self.run_cli('show', '--tenant', 'cafe1')
        self.assertEqual((code, json.loads(out)['database_name']), (0, 'smb_os_t_cafe1'))


class CliPhase3Test(CliCase):
    """Commands added with the workers and the model gateway."""

    def test_init_control_prepares_the_control_and_the_runtime_database(self):
        code, out, _ = self.run_cli('init-control')
        self.assertEqual((code, json.loads(out)['ready'], self.plane.prepared), (0, True, ['control database', 'runtime database']))

    def test_leases_lists_every_lease_without_any_secret(self):
        self.provision()
        acquire_lease(self.plane.world).execute(AcquireLeaseRequest('cafe1', 'monitor:m1', 'worker-a', 60))
        code, out, _ = self.run_cli('leases')
        [lease] = json.loads(out)
        self.assertEqual((code, lease['tenant_id'], lease['workload'], lease['holder'], lease['epoch']), (0, 'cafe1', 'monitor:m1', 'worker-a', 1))

    def test_leases_is_an_empty_list_when_nobody_works(self):
        self.assertEqual(self.run_cli('leases')[:2], (0, '[]\n'))

    def test_model_usage_shows_the_limit_and_the_month_without_the_token(self):
        self.provision()
        code, out, _ = self.run_cli('model-usage', '--tenant', 'cafe1')
        view = json.loads(out)
        self.assertEqual((code, view['period'], view['used_micro_usd'], view['calls']), (0, '2026-11', 0, 0))
        self.assertNotIn(self.plane.secrets.get('cafe1', 'gateway_token').reveal(), out)

    def test_model_usage_for_another_month(self):
        self.provision()
        self.assertEqual(json.loads(self.run_cli('model-usage', '--tenant', 'cafe1', '--period', '2026-10')[1])['period'], '2026-10')

    def test_set_model_budget_changes_the_limit(self):
        self.provision()
        code, out, _ = self.run_cli('set-model-budget', '--tenant', 'cafe1', '--micro-usd', '5000')
        self.assertEqual((code, json.loads(out)['monthly_limit_micro_usd']), (0, 5000))
        self.assertEqual(json.loads(self.run_cli('model-usage', '--tenant', 'cafe1')[1])['monthly_limit_micro_usd'], 5000)

    def test_a_negative_budget_or_a_bad_period_exits_2(self):
        self.provision()
        for argv in (('set-model-budget', '--tenant', 'cafe1', '--micro-usd', '-5'), ('model-usage', '--tenant', 'cafe1', '--period', 'now'),
                     ('set-model-budget', '--tenant', 'ghost', '--micro-usd', '5')):
            with self.subTest(argv=argv):
                code, out, err = self.run_cli(*argv)
                self.assertEqual((code, out), (2, ''))
                self.assertIn('error', json.loads(err))

    def test_gateway_starts_the_server_on_the_given_address_prints_where_it_listens_and_closes_it(self):
        code, out, _ = self.run_cli('gateway', '--host', '127.0.0.1', '--port', '8191')
        [server] = self.plane.servers
        self.assertEqual((code, json.loads(out)['listening'], server.served, server.closed), (0, '127.0.0.1:8191', True, True))

    def test_the_gateway_takes_the_provider_address_and_key_file_and_the_runtime_database_from_the_command_line(self):
        self.run_cli('--runtime-database', 'smb_os_rt_x', 'gateway', '--provider-url', 'http://127.0.0.1:9/v1', '--key-file', 'keys.env')
        settings = self.plane.settings
        self.assertEqual((settings.runtime_database, settings.model_provider_url, str(settings.model_key_file)),
                         ('smb_os_rt_x', 'http://127.0.0.1:9/v1', 'keys.env'))

    def test_without_flags_the_gateway_uses_the_default_settings(self):
        self.run_cli('gateway')
        self.assertEqual(self.plane.settings.model_provider_url, 'https://api.openai.com/v1')

    def test_gateway_is_closed_even_when_it_stops_with_an_interrupt(self):
        original = FakeGatewayServer.serve_forever

        def interrupted(self):
            raise KeyboardInterrupt

        FakeGatewayServer.serve_forever = interrupted
        self.addCleanup(setattr, FakeGatewayServer, 'serve_forever', original)
        code, _, _ = self.run_cli('gateway')
        self.assertEqual((code, self.plane.servers[0].closed), (0, True))


class CliPhase6Test(CliCase):
    """Commands added with backups, upgrades, the monitor and the usage export."""

    def setUp(self):
        super().setUp()
        self.provision()
        self.world = self.plane.world

    def json_of(self, *argv, code=0):
        got, out, err = self.run_cli(*argv)
        self.assertEqual(got, code, err or out)
        return json.loads(out) if out.strip() else None

    def test_backup_takes_a_snapshot_by_default_and_a_dump_when_asked(self):
        code, out, err = self.run_cli('backup', '--tenant', 'cafe1')
        self.assertEqual((code, json.loads(err)['error']), (2, 'InvalidTenantStateError'))  # a snapshot needs a suspended tenant
        view = self.json_of('backup', '--tenant', 'cafe1', '--kind', 'dump')
        self.assertEqual(view['kind'], 'pg_dump')
        self.assertEqual(self.json_of('show', '--tenant', 'cafe1')['status'], 'active')
        self.run_cli('suspend', '--tenant', 'cafe1')
        self.assertEqual(self.json_of('backup', '--tenant', 'cafe1')['kind'], 'cluster_snapshot')

    def test_the_folder_of_the_dump_backups_can_be_chosen(self):
        self.run_cli('--backup-dir', 'D:/elsewhere/backups', 'backups', '--tenant', 'cafe1')
        self.assertEqual(self.plane.settings.backup_dir, Path('D:/elsewhere/backups'))
        self.run_cli('backups', '--tenant', 'cafe1')
        self.assertEqual(self.plane.settings.backup_dir, ControlPlaneSettings().backup_dir)

    def test_backups_lists_the_backups_of_a_tenant_oldest_first(self):
        self.run_cli('backup', '--tenant', 'cafe1', '--kind', 'dump')
        self.world.clock.advance(hours=1)
        self.run_cli('backup', '--tenant', 'cafe1', '--kind', 'dump')
        listed = self.json_of('backups', '--tenant', 'cafe1')
        self.assertEqual([item['kind'] for item in listed], ['pg_dump', 'pg_dump'])
        self.assertLess(listed[0]['taken_at'], listed[1]['taken_at'])
        self.assertEqual(self.json_of('backups', '--tenant', 'cafe1')[0].keys(), {'kind', 'location', 'taken_at', 'size_bytes'})

    def test_restore_keeps_the_new_database_unless_it_is_only_a_test(self):
        self.run_cli('backup', '--tenant', 'cafe1', '--kind', 'dump')
        report = self.json_of('restore', '--tenant', 'cafe1', '--as', 'smb_os_bk_copy1')
        self.assertEqual((report['database'], report['kept']), ('smb_os_bk_copy1', True))
        self.assertTrue(self.world.databases.exists('smb_os_bk_copy1'))
        report = self.json_of('restore', '--tenant', 'cafe1', '--as', 'smb_os_bk_copy2', '--test')
        self.assertEqual(report['kept'], False)
        self.assertFalse(self.world.databases.exists('smb_os_bk_copy2'))

    def test_a_restore_that_does_not_equal_the_backup_or_has_nothing_to_restore_exits_2(self):
        code, out, err = self.run_cli('restore', '--tenant', 'cafe1', '--as', 'smb_os_bk_copy1')
        self.assertEqual((code, out, json.loads(err)['error']), (2, '', 'BackupNotFoundError'))
        self.run_cli('backup', '--tenant', 'cafe1', '--kind', 'dump')
        self.world.dumps.damage_restore = lambda database: self.world.databases.rows[database].update(res_partner=1)
        code, out, err = self.run_cli('restore', '--tenant', 'cafe1', '--as', 'smb_os_bk_copy1')
        self.assertEqual((code, out, json.loads(err)['error']), (2, '', 'RestoreVerificationError'))

    def test_a_restore_that_could_not_run_exits_1(self):
        self.run_cli('backup', '--tenant', 'cafe1', '--kind', 'dump')
        self.world.dumps.fail_restore = BackupRestoreError('pg_restore exited with 1')
        code, out, err = self.run_cli('restore', '--tenant', 'cafe1', '--as', 'smb_os_bk_copy1')
        self.assertEqual((code, out, json.loads(err)['error']), (1, '', 'BackupRestoreError'))

    def test_scheduled_backups_print_one_item_per_tenant_and_exit_4_when_one_failed(self):
        items = self.json_of('scheduled-backups', '--interval-hours', '24')
        self.assertEqual([(item['tenant_id'], item['action']) for item in items], [('cafe1', 'backed_up')])
        self.assertEqual(self.json_of('scheduled-backups')[0]['action'], 'fresh')
        self.world.clock.advance(hours=30)
        self.world.dumps.fail_for['smb_os_t_cafe1'] = DatabaseOperationError('pg_dump exited with 1')
        items = self.json_of('scheduled-backups', code=4)
        self.assertEqual(items[0]['action'], 'failed')

    def test_scheduled_backups_can_verify_and_a_bad_interval_exits_2(self):
        item, = self.json_of('scheduled-backups', '--verify')
        self.assertEqual(item['verified'], True)
        code, out, err = self.run_cli('scheduled-backups', '--interval-hours', '0')
        self.assertEqual((code, out), (2, ''))
        self.assertIn('error', json.loads(err))

    def test_prune_backups_reports_what_it_would_remove_and_what_it_removed(self):
        for _ in range(4):
            self.run_cli('backup', '--tenant', 'cafe1', '--kind', 'dump')
            self.world.clock.advance(days=10)
        dry = self.json_of('prune-backups', '--dry-run', '--keep-last', '2', '--keep-days', '5')
        self.assertEqual((len(dry), any(item['removed'] for item in dry)), (2, False))
        done = self.json_of('prune-backups', '--keep-last', '2', '--keep-days', '5')
        self.assertEqual([item['removed'] for item in done], [True, True])
        self.assertEqual(len(self.json_of('backups', '--tenant', 'cafe1')), 2)

    def test_a_bad_retention_value_exits_2_before_anything_is_removed(self):
        code, out, err = self.run_cli('prune-backups', '--keep-last', '0')
        self.assertEqual((code, out, json.loads(err)['error']), (2, '', 'InvalidRetentionPolicyError'))

    def test_upgrade_cell_updates_the_default_modules_and_prints_the_report(self):
        self.world.databases.databases['smb_os_t_cafe1'].update({'agentic_smb', 'agentic_smb_pos_sales'})
        report = self.json_of('upgrade-cell')
        self.assertEqual([item['outcome'] for item in report['tenants']], ['upgraded'])
        self.assertEqual((report['rehearsal'], report['stopped']), (False, False))
        self.assertIn(('upgrade', 'smb_os_t_cafe1', ('agentic_smb', 'agentic_smb_pos_sales')), list(self.world.journal))

    def test_modules_tenants_and_the_rehearsal_flag_are_passed_on(self):
        self.provision('cafe2', 'k2')
        report = self.json_of('upgrade-cell', '--module', 'base', '--module', 'mail', '--tenants', 'cafe2', '--rehearse', '--no-templates')
        self.assertEqual([(item['tenant_id'], item['outcome']) for item in report['tenants']], [('cafe2', 'rehearsal_passed')])
        self.assertEqual(report['templates'], [])
        self.assertTrue(any(entry[0] == 'upgrade' and entry[2] == ('base', 'mail') for entry in self.world.journal))

    def test_an_upgrade_that_had_to_roll_a_tenant_back_prints_the_report_and_exits_4(self):
        self.world.databases.databases['smb_os_t_cafe1'].add('agentic_smb')
        self.world.runner.fail_upgrade['smb_os_t_cafe1'] = DatabaseOperationError('boom')
        report = self.json_of('upgrade-cell', code=4)
        self.assertEqual(report['tenants'][0]['outcome'], 'rolled_back')

    def test_an_unknown_tenant_or_a_zero_failure_limit_exits_2(self):
        for argv, error in ((('upgrade-cell', '--tenants', 'ghost'), 'TenantNotFoundError'), (('upgrade-cell', '--max-failures', '0'), 'ValueError')):
            with self.subTest(argv=argv):
                code, out, err = self.run_cli(*argv)
                self.assertEqual((code, out, json.loads(err)['error']), (2, '', error))

    def test_monitor_prints_the_report_and_exits_4_only_for_a_critical_alert(self):
        report = self.json_of('monitor')
        self.assertEqual(report['status_counts'], {'active': 1})
        self.assertEqual([alert['severity'] for alert in report['alerts']], ['info'])
        report = self.json_of('monitor', '--gateway-url', 'http://127.0.0.1:8090', code=4)
        self.assertEqual(report['alerts'][0]['code'], 'gateway_unreachable')
        self.world.probe.reachable.add('http://127.0.0.1:8090')
        self.json_of('monitor', '--gateway-url', 'http://127.0.0.1:8090')

    def test_monitor_can_print_prometheus_text(self):
        code, out, err = self.run_cli('monitor', '--format', 'prometheus')
        self.assertEqual((code, err), (0, ''))
        self.assertIn('smb_os_tenants{status="active"} 1', out.splitlines())
        self.assertIn('smb_os_alerts{severity="critical"} 0', out.splitlines())
        self.assertIn('smb_os_tenant_database_up{tenant="cafe1"} 1', out.splitlines())

    def test_the_thresholds_come_from_the_command_line_and_a_bad_one_exits_2(self):
        self.run_cli('backup', '--tenant', 'cafe1', '--kind', 'dump')
        self.world.clock.advance(hours=2)
        self.assertIn('backup_stale', [alert['code'] for alert in self.json_of('monitor', '--backup-max-age-hours', '1')['alerts']])
        self.assertNotIn('backup_stale', [alert['code'] for alert in self.json_of('monitor')['alerts']])
        code, out, err = self.run_cli('monitor', '--budget-warn-ratio', '0')
        self.assertEqual((code, out, json.loads(err)['error']), (2, '', 'InvalidMonitorThresholdError'))

    def test_export_usage_prints_json_or_csv(self):
        exported = self.json_of('export-usage', '--period', '2026-11')
        self.assertEqual((exported['period'], [row['tenant_id'] for row in exported['rows']], exported['totals']['calls']), ('2026-11', ['cafe1'], 0))
        code, out, _ = self.run_cli('export-usage', '--format', 'csv')
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines()[0].split(',')[:3], ['tenant_id', 'status', 'period'])
        self.assertEqual(out.splitlines()[1].split(',')[:2], ['cafe1', 'active'])

    def test_export_usage_with_a_bad_period_exits_2(self):
        code, out, err = self.run_cli('export-usage', '--period', 'last-month')
        self.assertEqual((code, out, json.loads(err)['error']), (2, '', 'InvalidUsagePeriodError'))


CORE, SALES, CRM = 'platform.core', 'shop.sales', 'crm.pipeline'


class CliPackageTest(CliCase):
    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def spec_file(self, revision, *bundles, **extra):
        path = self.folder / f'cafe1-r{revision}-{len(bundles)}.json'
        path.write_text(json.dumps({'tenant_id': 'cafe1', 'revision': revision, 'bundles': list(bundles), **extra}), encoding='utf-8')
        return str(path)

    def provision_package(self, *bundles):
        return self.run_cli('provision', '--package', self.spec_file(1, *(bundles or (CORE, SALES))), '--request-key', 'k1')

    def test_package_validate_prints_what_a_package_installs_and_changes_nothing(self):
        code, out, err = self.run_cli('package-validate', '--file', self.spec_file(1, CORE, SALES))
        report = json.loads(out)
        self.assertEqual((code, err), (0, ''))
        self.assertEqual((report['modules'], report['tool_packs'], report['setup'], report['revision']),
                         (['base', 'kr_sale', 'mail', 'sale'], ['shop.stock'], ['warehouse'], 1))
        self.assertEqual((self.plane.world.registry.list_all(), list(self.plane.world.journal)), ((), []))

    def test_a_refused_package_or_a_file_that_is_not_a_package_exits_2(self):
        not_json = self.folder / 'broken.json'
        not_json.write_text('{not json', encoding='utf-8')
        for path in (self.spec_file(1, SALES), self.spec_file(1, CORE, 'shop.unknown'), str(not_json), str(self.folder / 'missing.json')):
            for command in (('package-validate', '--file', path), ('provision', '--package', path, '--request-key', 'k1'),
                            ('package-apply', '--file', path)):
                with self.subTest(command=command[0], file=Path(path).name):
                    code, out, err = self.run_cli(*command)
                    self.assertEqual((code, out), (2, ''))
                    self.assertIn('"error"', err)
        self.assertEqual(self.plane.world.registry.list_all(), ())

    def test_provision_from_a_package_file_creates_the_tenant_the_file_names(self):
        code, out, err = self.provision_package()
        view = json.loads(out)['tenant']
        self.assertEqual((code, err), (0, ''))
        self.assertEqual((view['tenant_id'], view['plan_name'], view['package_revision'], view['status']), ('cafe1', 'package', 1, 'active'))
        for secret in self.plane.world.generator.issued:
            self.assertNotIn(secret, out)

    def test_provision_takes_a_plan_or_a_package_and_the_tenant_must_be_the_one_of_the_package(self):
        file = self.spec_file(1, CORE, SALES)
        for argv in (('--request-key', 'k1'), ('--plan', 'starter', '--request-key', 'k1'),
                     ('--tenant', 'cafe1', '--plan', 'starter', '--package', file, '--request-key', 'k1'),
                     ('--tenant', 'cafe2', '--package', file, '--request-key', 'k1')):
            with self.subTest(argv=argv):
                code, out, err = self.run_cli('provision', *argv)
                self.assertEqual((code, out), (2, ''))
        self.assertEqual(self.plane.world.registry.list_all(), ())
        code, out, _ = self.run_cli('provision', '--tenant', 'cafe1', '--package', file, '--request-key', 'k1')
        self.assertEqual((code, json.loads(out)['created']), (0, True))

    def test_package_apply_changes_the_package_and_package_show_lists_every_revision(self):
        self.provision_package()
        code, out, err = self.run_cli('package-apply', '--file', self.spec_file(2, CORE, SALES, CRM))
        result = json.loads(out)
        self.assertEqual((code, err), (0, ''))
        self.assertEqual((result['tenant']['package_revision'], result['installed'], result['tool_packs']),
                         (2, ['crm'], ['crm.followup', 'shop.stock']))
        code, out, _ = self.run_cli('package-show', '--tenant', 'cafe1')
        shown = json.loads(out)
        self.assertEqual((code, shown['applied_revision'], [item['revision'] for item in shown['revisions']]), (0, 2, [1, 2]))
        self.assertEqual(shown['revisions'][1]['package']['bundles'], [CORE, SALES, CRM])
        self.assertEqual(len(shown['revisions'][1]['digest']), 64)

    def test_package_show_for_a_tenant_on_a_plan_has_no_revision_and_an_unknown_tenant_exits_2(self):
        self.provision()
        code, out, _ = self.run_cli('package-show', '--tenant', 'cafe1')
        self.assertEqual((code, json.loads(out)), (0, {'tenant_id': 'cafe1', 'applied_revision': None, 'revisions': []}))
        code, out, err = self.run_cli('package-show', '--tenant', 'ghost')
        self.assertEqual((code, out), (2, ''))
        self.assertIn('TenantNotFoundError', err)

    def test_schedule_assignments_lists_the_tenants_whose_package_delivers_a_workflow(self):
        self.assertEqual(self.run_cli('schedule-assignments'), (0, '[]\n', ''))
        self.provision_package()
        code, out, _ = self.run_cli('package-apply', '--file', self.spec_file(2, CORE, SALES, workflows=['shop.daily_close']))
        self.assertEqual(code, 0, out)
        code, out, err = self.run_cli('schedule-assignments')
        self.assertEqual((code, err), (0, ''))
        self.assertEqual(json.loads(out), [{'tenant_id': 'cafe1', 'workload': 'pack-schedules', 'roles': ['control_worker'],
                                            'workflows': ['shop.daily_close']}])

    def test_monitor_assignments_lists_the_tenants_whose_package_carries_the_replenishment_bundle(self):
        self.assertEqual(self.run_cli('monitor-assignments'), (0, '[]\n', ''))
        self.plane.provision_tenant = provision_tenant(self.plane.world, roles=(*ROLES, REPLENISHMENT_WORKER))
        code, out, _ = self.provision_package(CORE, 'inventory.replenishment')
        self.assertEqual(code, 0, out)
        code, out, err = self.run_cli('monitor-assignments')
        self.assertEqual((code, err), (0, ''))
        self.assertEqual(json.loads(out), [{'tenant_id': 'cafe1', 'workload': 'monitors', 'roles': ['replenishment_worker']}])

    def test_a_package_change_that_was_rolled_back_exits_1(self):
        self.provision_package()
        self.plane.world.journal.fail_at['install'] = DatabaseOperationError('the install failed')
        code, out, err = self.run_cli('package-apply', '--file', self.spec_file(2, CORE, SALES, CRM))
        self.assertEqual((code, out), (1, ''))
        self.assertIn('PackageChangeFailedError', err)

    def test_package_draft_writes_a_file_that_validates_and_says_which_bundles_it_added(self):
        out_file = self.folder / 'cafe1.json'
        code, out, err = self.run_cli('package-draft', '--tenant', 'cafe1', '--bundles', CRM, '--out', str(out_file))
        printed = json.loads(out)
        self.assertEqual((code, err), (0, ''))
        self.assertEqual((printed['file'], printed['added_bundles'], printed['package']['bundles'], printed['package']['revision']),
                         (str(out_file), [CORE, SALES], [CORE, SALES, CRM], 1))
        self.assertEqual(json.loads(out_file.read_text(encoding='utf-8')), printed['package'])
        code, out, _ = self.run_cli('package-validate', '--file', str(out_file))
        self.assertEqual((code, json.loads(out)['tool_packs']), (0, ['crm.followup', 'shop.stock']))
        self.assertEqual((self.plane.world.registry.list_all(), list(self.plane.world.journal)), ((), []))  # a draft changes nothing

    def test_package_draft_never_replaces_a_file_and_without_a_file_it_only_prints(self):
        agreed = self.folder / 'cafe1.json'
        agreed.write_text('the agreed package', encoding='utf-8')
        code, out, err = self.run_cli('package-draft', '--tenant', 'cafe1', '--bundles', SALES, '--out', str(agreed))
        self.assertEqual((code, out), (2, ''))
        self.assertIn('cafe1.json', err)
        self.assertEqual(agreed.read_text(encoding='utf-8'), 'the agreed package')
        code, out, err = self.run_cli('package-draft', '--tenant', 'cafe1', '--bundles', SALES, '--revision', '3', '--model-budget-micro-usd', '500000')
        printed = json.loads(out)
        self.assertEqual((code, err, printed['file']), (0, '', None))
        self.assertEqual((printed['package']['revision'], printed['package']['limits'], printed['package']['workflows']),
                         (3, {'model_budget_micro_usd': 500000}, ['shop.daily_close']))
        self.assertEqual(sorted(path.name for path in self.folder.iterdir()), ['cafe1.json'])

    def test_package_draft_refuses_a_bundle_that_is_not_sold_and_a_bad_customer_id(self):
        for argv in (('--tenant', 'cafe1', '--bundles', 'shop.unknown'), ('--tenant', 'Cafe 1', '--bundles', SALES),
                     ('--tenant', 'cafe1', '--bundles', SALES, '--revision', '0')):
            with self.subTest(argv=argv):
                code, out, err = self.run_cli('package-draft', *argv)
                self.assertEqual((code, out), (2, ''))
                self.assertIn('"error"', err)

    def test_bundles_lists_what_can_be_sold_with_the_checks_each_bundle_asks_for(self):
        code, out, err = self.run_cli('bundles')
        listed = json.loads(out)
        self.assertEqual((code, err), (0, ''))
        self.assertEqual([item['bundle_id'] for item in listed], [CORE, SALES, CRM, 'inventory.replenishment'])
        self.assertEqual((listed[0]['required'], listed[0]['checks'], listed[2]['requires']), (True, ['store_ready', 'run_account_joined'], [SALES]))

    def ready_store(self):
        delivered = WorkflowFacts(installed=True, published=True, evidence_verified=True, enabled_schedules=1)
        self.plane.world.admin.stores['smb_os_t_cafe1'] = (StoreFacts(
            store_ref='store-1', name='성수 1호점', managers=1, members=frozenset({'owner', 'svc_control_worker'}),
            workflows={'shop.daily_close': delivered}, counts={'connections': 1}),)

    def test_acceptance_prints_every_check_and_exits_4_until_the_environment_is_accepted(self):
        self.provision_package()
        code, out, err = self.run_cli('acceptance', '--tenant', 'cafe1')
        report = json.loads(out)
        self.assertEqual((code, err), (4, ''))
        self.assertEqual((report['outcome'], report['revision'], report['passed'], report['failed'], report['unknown']), ('rejected', 1, 4, 3, 0))
        self.assertEqual([(item['owner'], item['check'], item['verdict']) for item in report['items']][:3],
                         [('platform.core', 'modules_installed', 'passed'), ('platform.core', 'store_ready', 'failed'),
                          ('platform.core', 'run_account_joined', 'failed')])
        self.ready_store()
        code, out, err = self.run_cli('acceptance', '--tenant', 'cafe1')
        self.assertEqual((code, err, json.loads(out)['outcome'], json.loads(out)['failed']), (0, '', 'accepted', 0))
        for secret in self.plane.world.generator.issued:
            self.assertNotIn(secret, out)

    def test_acceptances_lists_every_run_of_a_tenant_oldest_first(self):
        self.provision_package()
        self.assertEqual(self.run_cli('acceptances', '--tenant', 'cafe1'), (0, '[]\n', ''))
        self.run_cli('acceptance', '--tenant', 'cafe1')
        self.plane.world.clock.advance(minutes=10)
        self.ready_store()
        self.run_cli('acceptance', '--tenant', 'cafe1')
        code, out, err = self.run_cli('acceptances', '--tenant', 'cafe1')
        history = json.loads(out)
        self.assertEqual((code, err), (0, ''))  # a list is only read: an old rejection is no alarm
        self.assertEqual([(item['outcome'], item['passed'], item['failed']) for item in history], [('rejected', 4, 3), ('accepted', 7, 0)])
        self.assertLess(history[0]['checked_at'], history[1]['checked_at'])
        self.assertEqual(history[1]['items'][1]['check'], 'store_ready')

    def test_acceptance_of_an_odoo_that_does_not_answer_is_printed_as_incomplete_and_exits_4(self):
        self.provision_package()
        self.plane.world.journal.fail_at['facts'] = OdooCommandError('odoo shell acceptance_facts failed (exit 1); see the log')
        code, out, err = self.run_cli('acceptance', '--tenant', 'cafe1')
        report = json.loads(out)
        self.assertEqual((code, err, report['outcome'], report['failed']), (4, '', 'incomplete', 0))
        self.assertIn('acceptance_facts failed', report['facts_error'])

    def test_acceptance_of_an_unknown_tenant_or_a_tenant_on_a_plan_exits_2(self):
        self.provision()
        for command, tenant, error in (('acceptance', 'ghost', 'TenantNotFoundError'), ('acceptances', 'ghost', 'TenantNotFoundError'),
                                       ('acceptance', 'cafe1', 'AcceptanceNotApplicableError')):
            with self.subTest(command=command, tenant=tenant):
                code, out, err = self.run_cli(command, '--tenant', tenant)
                self.assertEqual((code, out), (2, ''))
                self.assertIn(error, err)

    def test_a_template_is_built_from_a_plan_or_from_bundles(self):
        code, out, _ = self.run_cli('build-template', '--bundles', 'platform.core,shop.sales', '--database', 'smb_os_tpl_core')
        self.assertEqual((code, json.loads(out)['database_name']), (0, 'smb_os_tpl_core'))
        self.run_cli('build-template', '--plan', 'starter', '--database', 'smb_os_tpl_starter')
        self.assertEqual([(request.plan_name, request.bundles) for request in self.plane.built],
                         [('', ('platform.core', 'shop.sales')), ('starter', ())])
        for argv in (('--database', 'smb_os_tpl_x'), ('--plan', 'starter', '--bundles', 'platform.core', '--database', 'smb_os_tpl_x')):
            code, out, err = self.run_cli('build-template', *argv)
            self.assertEqual((code, out), (2, ''))


class CliConnectorTest(CliCase):
    """Provider credentials enter through standard input only and leave through no command."""

    KEYS = json.dumps({'access_key': 'ACCESS-VALUE-1', 'secret_key': 'SECRET-VALUE-1'})
    NAME = 'connector/toss_place/r_420000000001'

    def setUp(self):
        super().setUp()
        self.provision()
        self.plane.world.admin.connector_stores['smb_os_t_cafe1'] = {'store-0001': 'owner@cafe1'}

    def register(self, *more, stdin=None, **changes):
        options = {'--tenant': 'cafe1', '--store': 'store-0001', '--provider': 'toss_place', '--merchant-ref': '420000000001',
                   '--name': '성수 본점 토스', '--mode': 'mock_contract'}
        options.update({'--' + name.replace('_', '-'): value for name, value in changes.items()})
        argv = [part for item in options.items() if item[1] is not None for part in item]
        return self.run_cli('connector-register', *argv, *more, stdin=self.KEYS if stdin is None else stdin)

    def connections(self):
        return self.plane.world.admin.connections.get('smb_os_t_cafe1', {})

    def test_the_credentials_are_read_from_standard_input_and_no_output_holds_them(self):
        code, out, err = self.register()
        result = json.loads(out)
        self.assertEqual((code, err), (0, ''))
        self.assertEqual((result['tenant_id'], result['provider'], result['merchant_ref'], result['store_ref'], result['created'],
                          result['credential_ref'], result['mode'], result['fulfilment']),
                         ('cafe1', 'toss_place', '420000000001', 'store-0001', True, 'control:' + self.NAME, 'mock_contract', 'immediate'))
        self.assertNotIn('VALUE', out)
        self.assertEqual(json.loads(self.plane.secrets.get('cafe1', self.NAME).reveal())['secret_key'], 'SECRET-VALUE-1')
        self.assertEqual(self.connections()[result['connection_ref']]['credential_ref'], 'control:' + self.NAME)
        code, out, err = self.run_cli('connectors', '--tenant', 'cafe1')
        self.assertEqual((code, json.loads(out), err), (0, {'tenant_id': 'cafe1', 'credentials': [self.NAME]}, ''))

    def test_registering_again_replaces_the_credentials_of_the_one_connection(self):
        first = json.loads(self.register()[1])
        code, out, _err = self.register(stdin=json.dumps({'access_key': 'ACCESS-VALUE-2', 'secret_key': 'SECRET-VALUE-2'}))
        self.assertEqual((code, json.loads(out)['created'], json.loads(out)['connection_ref']), (0, False, first['connection_ref']))
        self.assertEqual(json.loads(self.plane.secrets.get('cafe1', self.NAME).reveal())['access_key'], 'ACCESS-VALUE-2')

    def test_the_policy_and_the_owner_are_taken_from_the_command_line(self):
        code, out, _err = self.register(fulfilment='deferred', owner_login='owner@cafe1')
        connection = self.connections()[json.loads(out)['connection_ref']]
        self.assertEqual((code, connection['fulfilment'], connection['owner_login']), (0, 'deferred', 'owner@cafe1'))

    def test_the_mode_is_never_assumed(self):
        # Keys registered for a mock connection are sent to a mock address on this computer. An operator who registers
        # the keys of a real store must not get that mode by leaving an option out.
        with self.assertRaises(SystemExit):
            self.register(mode=None)
        self.assertEqual(self.connections(), {})
        self.assertIsNone(self.plane.secrets.get('cafe1', self.NAME))

    def test_no_option_takes_a_credential(self):
        for option in ('--access-key', '--secret-key', '--credentials', '--token'):
            with self.subTest(option=option), self.assertRaises(SystemExit):
                self.register(option, 'ACCESS-VALUE-1')
        self.assertEqual(self.connections(), {})

    def test_standard_input_that_is_not_one_object_of_texts_exits_2_and_is_not_repeated(self):
        for text in ('', 'ACCESS-VALUE-1', '["ACCESS-VALUE-1"]', '{"access_key": 5, "secret_key": "SECRET-VALUE-1"}',
                     '{"access_key": "ACCESS-VALUE-1"}'):
            with self.subTest(text=text):
                code, out, err = self.register(stdin=text)
                self.assertEqual((code, out), (2, ''))
                self.assertNotIn('VALUE', err)
        self.assertEqual(self.connections(), {})
        self.assertEqual(json.loads(self.run_cli('connectors', '--tenant', 'cafe1')[1])['credentials'], [])

    def test_a_value_that_is_not_a_text_is_refused_with_the_form_the_input_must_have(self):
        # The secret type refuses it as well, but its message says nothing of how the operator must write the input.
        code, out, err = self.register(stdin='{"access_key": 5, "secret_key": "SECRET-VALUE-1"}')
        self.assertEqual((code, out), (2, ''))
        self.assertIn('one JSON object of text values', json.loads(err)['message'])
        self.assertEqual(self.connections(), {})

    def test_a_refusal_exits_2_and_an_odoo_that_fails_exits_1_and_neither_stores_credentials(self):
        cases = ((dict(store='store-9999'), 2, 'ConnectorRefusedError'), (dict(provider='naver_smartstore'), 2, 'UnknownProviderError'),
                 (dict(merchant_ref='SHOP-77'), 2, 'InvalidConnectorError'), (dict(tenant='ghost'), 2, 'TenantNotFoundError'),
                 (dict(fulfilment='later'), 2, 'InvalidConnectorError'))
        for changes, expected, error in cases:
            with self.subTest(changes=changes):
                code, out, err = self.register(**changes)
                self.assertEqual((code, out, json.loads(err)['error']), (expected, '', error))
                self.assertNotIn('VALUE', err)
        self.plane.world.admin.fail_register = OdooCommandError('odoo shell register_connection failed (exit 1); see the log')
        code, out, err = self.register()
        self.assertEqual((code, out, json.loads(err)['error']), (1, '', 'OdooCommandError'))
        self.assertEqual(json.loads(self.run_cli('connectors', '--tenant', 'cafe1')[1])['credentials'], [])

    def test_provider_credentials_are_refused_while_the_secret_store_is_not_encrypted(self):
        self.plane.secrets_encrypted = False
        code, out, err = self.register()
        self.assertEqual((code, out), (2, ''))
        self.assertIn('SMB_OS_SECRET_KEY_FILE', err)
        self.assertNotIn('VALUE', err)
        self.assertEqual(self.connections(), {})
        self.assertIsNone(self.plane.secrets.get('cafe1', self.NAME))

    def test_connectors_of_an_unknown_tenant_exits_2(self):
        code, out, err = self.run_cli('connectors', '--tenant', 'ghost')
        self.assertEqual((code, out, json.loads(err)['error']), (2, '', 'TenantNotFoundError'))

    def test_secret_key_new_asks_for_one_key_file_and_prints_only_where_it_is(self):
        code, out, err = self.run_cli('secret-key-new', '--out', 'keys/secret-store.key')
        self.assertEqual((code, err, json.loads(out)), (0, '', {'key_file': str(Path('keys/secret-store.key'))}))
        self.assertEqual(self.plane.made_keys, [Path('keys/secret-store.key')])

    def test_secrets_encrypt_prints_how_many_values_of_each_tenant_were_moved(self):
        code, out, err = self.run_cli('secrets-encrypt')
        self.assertEqual((code, err, json.loads(out)), (0, '', {'cafe1': {'moved': 5, 'already_encrypted': 0}}))

    def test_secrets_rekey_changes_the_key_to_the_new_key_file_and_prints_the_report_without_any_value(self):
        code, out, err = self.run_cli('secrets-rekey', '--new-key-file', 'keys/new.key')
        self.assertEqual((code, err), (0, ''))
        self.assertEqual(self.plane.rekeyed, [(Path('keys/new.key'), False)])
        self.assertEqual(json.loads(out), {'dry_run': False, 'old_key_id': 'aaaa', 'new_key_id': 'bbbb', 'backup': 'secrets.before-rekey-x',
                                           'tenants': {'cafe1': {'rekeyed': 5, 'already_new': 0}}})

    def test_secrets_rekey_dry_run_asks_for_the_check_only(self):
        code, out, err = self.run_cli('secrets-rekey', '--new-key-file', 'keys/new.key', '--dry-run')
        self.assertEqual((code, err), (0, ''))
        self.assertEqual(self.plane.rekeyed, [(Path('keys/new.key'), True)])
        self.assertTrue(json.loads(out)['dry_run'])

    def test_secrets_rekey_needs_the_new_key_file(self):
        with self.assertRaises(SystemExit) as caught:
            self.run_cli('secrets-rekey')
        self.assertEqual(caught.exception.code, 2)
        self.assertEqual(self.plane.rekeyed, [])

    def test_secrets_rekey_reports_a_secret_store_that_cannot_be_used_as_an_error(self):
        def refuses(new_key_file, dry_run=False):
            raise SecretStoreError('the secret store is being written by another process; nothing was changed')
        self.plane.rekey_secrets = refuses
        code, out, err = self.run_cli('secrets-rekey', '--new-key-file', 'keys/new.key')
        self.assertEqual((code, out, json.loads(err)['error']), (1, '', 'SecretStoreError'))

    def test_extra_provider_folders_are_taken_from_the_command_line(self):
        self.run_cli('--provider-addons', 'dev/smb_os/addons', 'connectors', '--tenant', 'cafe1')
        self.assertEqual(self.plane.settings.provider_addon_dirs,
                         (ControlPlaneSettings().provider_addon_dirs[0], Path('dev/smb_os/addons')))


class CliTrialRunTest(CliCase):
    """An operator requests one trial run of a delivered workflow; nothing but the run is created."""

    CLOSE = 'shop.daily_close'

    def setUp(self):
        super().setUp()
        spec = Path(tempfile.mkdtemp()) / 'cafe1.json'
        self.addCleanup(shutil.rmtree, spec.parent, True)
        spec.write_text(json.dumps({'tenant_id': 'cafe1', 'revision': 1, 'bundles': ['platform.core', 'shop.sales'], 'workflows': [self.CLOSE]}),
                        encoding='utf-8')
        self.run_cli('provision', '--package', str(spec), '--request-key', 'k1')
        self.plane.world.admin.connector_stores['smb_os_t_cafe1'] = {'store-0001': 'owner@cafe1'}
        self.plane.world.admin.trial_workflows['smb_os_t_cafe1'] = {'store-0001': {self.CLOSE}}
        self.plane.world.admin.connections['smb_os_t_cafe1'] = {'connection-0001': {}}

    def trial(self, **changes):
        options = {'--tenant': 'cafe1', '--store': 'store-0001', '--workflow': self.CLOSE, '--connection': 'connection-0001', '--date': '2026-11-10'}
        options.update({'--' + name.replace('_', '-'): value for name, value in changes.items()})
        return self.run_cli('trial-run', *[part for item in options.items() if item[1] is not None for part in item])

    def test_the_run_is_requested_and_the_command_prints_which_run_it_is(self):
        code, out, err = self.trial(owner_login='owner@cafe1')
        view = json.loads(out)
        self.assertEqual((code, err), (0, ''))
        self.assertEqual((view['tenant_id'], view['workflow'], view['business_date'], view['run_ref'], view['owner_login']),
                         ('cafe1', self.CLOSE, '2026-11-10', 'run-0001', 'owner@cafe1'))
        self.assertEqual(self.plane.world.admin.trial_runs['smb_os_t_cafe1'], [('store-0001', self.CLOSE, 'connection-0001', '2026-11-10')])

    def test_a_refusal_exits_2_and_an_odoo_that_fails_exits_1_and_neither_makes_a_run(self):
        cases = ((dict(store='store-9999'), 'TrialRunRefusedError'), (dict(workflow='shop.other'), 'TrialRunRefusedError'),
                 (dict(connection='nope'), 'TrialRunRefusedError'), (dict(date='2026-02-30'), 'InvalidTrialRunError'),
                 (dict(tenant='ghost'), 'TenantNotFoundError'))
        for changes, error in cases:
            with self.subTest(changes=changes):
                code, out, err = self.trial(**changes)
                self.assertEqual((code, out, json.loads(err)['error']), (2, '', error))
        self.plane.world.admin.fail_trial_run = OdooCommandError('odoo shell trial_run failed (exit 1); see the log')
        code, out, err = self.trial()
        self.assertEqual((code, out, json.loads(err)['error']), (1, '', 'OdooCommandError'))
        self.assertEqual(self.plane.world.admin.trial_runs.get('smb_os_t_cafe1', []), [])

    def test_the_workflow_and_the_day_must_be_given(self):
        for option in ('workflow', 'date', 'connection', 'store'):
            with self.subTest(option=option), self.assertRaises(SystemExit):
                self.trial(**{option: None})

    def test_a_named_manager_who_is_not_a_manager_of_the_store_is_refused_and_makes_no_run(self):
        code, out, err = self.trial(owner_login='someone@else')
        self.assertEqual((code, out, json.loads(err)['error']), (2, '', 'TrialRunRefusedError'))
        self.assertIn('owner_not_manager', json.loads(err)['message'])
        self.assertEqual(self.plane.world.admin.trial_runs.get('smb_os_t_cafe1', []), [])


class CliReplenishmentTest(CliCase):
    """An operator registers the replenishment of one product of a customer store; a refusal leaves nothing behind."""

    def setUp(self):
        super().setUp()
        spec = Path(tempfile.mkdtemp()) / 'cafe1.json'
        self.addCleanup(shutil.rmtree, spec.parent, True)
        spec.write_text(json.dumps({'tenant_id': 'cafe1', 'revision': 1, 'bundles': ['platform.core', 'inventory.replenishment']}), encoding='utf-8')
        self.run_cli('provision', '--package', str(spec), '--request-key', 'k1')
        admin = self.plane.world.admin
        admin.connector_stores['smb_os_t_cafe1'] = {'store-0001': 'owner@cafe1'}
        admin.replenishment_masters['smb_os_t_cafe1'] = {'warehouses': {'WH'}, 'products': {'COFFEE-1KG'}, 'suppliers': set()}

    def register(self, **changes):
        options = {'--tenant': 'cafe1', '--store': 'store-0001', '--warehouse': 'WH', '--product': 'COFFEE-1KG', '--supplier': '성수 원두 납품',
                   '--unit-price': '15000', '--reorder-point': '3', '--target-qty': '12', '--budget': '200000'}
        options.update({'--' + name.replace('_', '-'): value for name, value in changes.items()})
        return self.run_cli('replenishment-register', *[part for item in options.items() if item[1] is not None for part in item])

    def test_the_registration_is_made_and_the_command_prints_what_was_created(self):
        code, out, err = self.register(supplier_email='order@bean.example.com', owner_login='owner@cafe1')
        view = json.loads(out)
        self.assertEqual((code, err), (0, ''))
        self.assertEqual((view['tenant_id'], view['store_ref'], view['product_code'], view['name'], view['owner_login']),
                         ('cafe1', 'store-0001', 'COFFEE-1KG', 'COFFEE-1KG 재고 보충', 'owner@cafe1'))
        self.assertEqual((view['environment_created'], view['monitor_created'], view['supplier_created']), (True, True, True))
        self.assertEqual((view['environments'], view['monitors']), (1, 1))
        self.assertEqual(list(self.plane.world.admin.replenishments['smb_os_t_cafe1']), [('store-0001', 'WH', 'COFFEE-1KG')])
        (known,) = self.plane.world.admin.replenishments['smb_os_t_cafe1'].values()
        self.assertEqual((known['binding'], known['policy']), (('성수 원두 납품', 15000, 168), (3, 12, 200000, 60, 100)))  # the defaults: a week, every 60 s, 100 tasks

    def test_running_the_command_again_creates_nothing_and_says_so(self):
        self.register()
        code, out, err = self.register()
        view = json.loads(out)
        self.assertEqual((code, err), (0, ''))
        self.assertEqual((view['environment_created'], view['monitor_created'], view['supplier_created']), (False, False, False))
        self.assertEqual(len(self.plane.world.admin.replenishments['smb_os_t_cafe1']), 1)

    def test_the_monitor_options_reach_the_customer_database(self):
        code, _out, err = self.register(interval_seconds='30', max_tasks='50', name='성수점 원두')
        self.assertEqual((code, err), (0, ''))
        (known,) = self.plane.world.admin.replenishments['smb_os_t_cafe1'].values()
        self.assertEqual(known['policy'], (3, 12, 200000, 30, 50))

    def test_the_deadline_option_reaches_the_customer_database(self):
        code, _out, err = self.register(deadline_hours='200')
        self.assertEqual((code, err), (0, ''))
        (known,) = self.plane.world.admin.replenishments['smb_os_t_cafe1'].values()
        self.assertEqual(known['binding'], ('성수 원두 납품', 15000, 200))

    def test_a_refusal_exits_2_and_an_odoo_that_fails_exits_1_and_neither_registers_anything(self):
        cases = ((dict(store='store-9999'), 'ReplenishmentRefusedError'), (dict(deadline_hours='24'), 'InvalidReplenishmentError'), (dict(product='NOPE'), 'ReplenishmentRefusedError'),
                 (dict(warehouse='NOPE'), 'ReplenishmentRefusedError'), (dict(owner_login='someone@else'), 'ReplenishmentRefusedError'),
                 (dict(unit_price='0'), 'InvalidReplenishmentError'), (dict(reorder_point='13'), 'InvalidReplenishmentError'),
                 (dict(supplier_email='no-at-sign'), 'InvalidReplenishmentError'), (dict(tenant='ghost'), 'TenantNotFoundError'))
        for changes, error in cases:
            with self.subTest(changes=changes):
                code, out, err = self.register(**changes)
                self.assertEqual((code, out, json.loads(err)['error']), (2, '', error))
        self.plane.world.admin.fail_replenishment = OdooCommandError('odoo shell register_replenishment failed (exit 1); see the log')
        code, out, err = self.register()
        self.assertEqual((code, out, json.loads(err)['error']), (1, '', 'OdooCommandError'))
        self.assertEqual(self.plane.world.admin.replenishments.get('smb_os_t_cafe1', {}), {})

    def test_the_terms_that_decide_the_registration_must_be_given_and_be_numbers(self):
        for option in ('store', 'warehouse', 'product', 'supplier', 'unit_price', 'reorder_point', 'target_qty', 'budget'):
            with self.subTest(option=option), self.assertRaises(SystemExit):
                self.register(**{option: None})
        with self.assertRaises(SystemExit):
            self.register(unit_price='fifteen thousand')


class CliCustomModuleTest(CliCase):
    """The rules for a module made for one customer, applied to a folder on this computer."""

    def module(self, name='customer_cafe1_loyalty', depends='["sale"]', tests=True, code=None):
        folder = Path(tempfile.mkdtemp()) / name
        self.addCleanup(shutil.rmtree, folder.parent, True)
        (folder / 'tests').mkdir(parents=True)
        (folder / '__manifest__.py').write_text('{"name": "Loyalty", "depends": %s}' % depends, encoding='utf-8')
        if tests:
            (folder / 'tests' / '__init__.py').write_text('from . import test_loyalty\n', encoding='utf-8')
            (folder / 'tests' / 'test_loyalty.py').write_text('class T(Base):\n    def test_a(self): pass\n', encoding='utf-8')
        if code is not None:
            (folder / 'patch.py').write_text(code, encoding='utf-8')
        return folder

    def test_a_module_that_follows_the_rules_exits_0_and_a_module_that_breaks_them_exits_4_with_every_broken_rule(self):
        code, out, err = self.run_cli('custom-module-check', '--tenant', 'cafe1', '--path', str(self.module()))
        self.assertEqual((code, err, json.loads(out)['passed'], json.loads(out)['violations']), (0, '', True, []))
        code, out, err = self.run_cli('custom-module-check', '--tenant', 'cafe1', '--path',
                                      str(self.module(depends='["customer_other1_loyalty", "nowhere"]', tests=False)))
        report = json.loads(out)
        self.assertEqual((code, err, report['passed']), (4, '', False))
        self.assertEqual([item['rule'] for item in report['violations']], ['depends_on_other_customer', 'depends_on_unknown_module', 'no_tests'])

    def test_a_module_that_changes_the_process_passes_the_rules_and_says_it_is_not_ready_for_a_shared_cell(self):
        folder = self.module(code='import odoo.tools\nodoo.tools.float_round = None\n')
        code, out, err = self.run_cli('custom-module-check', '--tenant', 'cafe1', '--path', str(folder))
        report = json.loads(out)
        self.assertEqual((code, err, report['passed'], report['shared_cell_ready']), (0, '', True, False))
        self.assertEqual(report['shared_cell_findings'], [{'rule': 'patch_assign', 'detail': 'patch.py:2 odoo.tools.float_round'}])
        ready = json.loads(self.run_cli('custom-module-check', '--tenant', 'cafe1', '--path', str(self.module()))[1])
        self.assertEqual((ready['shared_cell_ready'], ready['shared_cell_findings']), (True, []))

    def test_a_module_of_another_customer_is_a_broken_rule_not_an_error(self):
        code, out, _err = self.run_cli('custom-module-check', '--tenant', 'cafe2', '--path', str(self.module()))
        self.assertEqual((code, [item['rule'] for item in json.loads(out)['violations']]), (4, ['name']))

    def test_a_folder_that_is_not_a_module_and_a_bad_tenant_id_exit_2(self):
        empty = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, empty, True)
        for argv in (('--tenant', 'cafe1', '--path', str(empty)), ('--tenant', 'cafe1', '--path', str(empty / 'nothing')),
                     ('--tenant', 'Bad Id', '--path', str(self.module()))):
            with self.subTest(argv=argv):
                code, out, err = self.run_cli('custom-module-check', *argv)
                self.assertEqual((code, out), (2, ''))
                self.assertIn('error', json.loads(err))


class CliCellTest(CliCase):
    """A command runs in one cell: the shared one unless --cell names another."""

    def test_a_command_runs_in_the_shared_cell_unless_another_is_named(self):
        self.run_cli('list')
        self.assertEqual(self.plane.settings.cell, 'shared')
        self.run_cli('--cell', 'cafe1cell', 'list')
        self.assertEqual(self.plane.settings.cell, 'cafe1cell')

    def test_a_cells_file_is_passed_on_to_the_settings(self):
        self.run_cli('--cells-file', 'my-cells.json', 'list')
        self.assertEqual(self.plane.settings.cells_file, Path('my-cells.json'))
        self.run_cli('list')
        self.assertIsNone(self.plane.settings.cells_file)

    def test_the_cells_command_lists_every_cell_with_its_customers(self):
        self.provision()
        code, out, err = self.run_cli('cells')
        cells = json.loads(out)
        self.assertEqual((code, err, [cell['name'] for cell in cells]), (0, '', ['shared', 'cafe1cell']))
        self.assertEqual((cells[0]['tenants'], cells[1]['tenants']), (['cafe1'], []))
        self.assertEqual((cells[0]['custom_modules_allowed'], cells[1]['custom_modules_allowed']), (False, True))

    def test_the_tenant_view_names_its_cell(self):
        self.provision()
        self.assertEqual(json.loads(self.run_cli('show', '--tenant', 'cafe1')[1])['cell'], 'shared')


if __name__ == '__main__':
    unittest.main()
