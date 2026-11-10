"""The command line: output shape, exit codes and the rule that only reveal-secret prints a secret."""

import contextlib
import io
import json
import tempfile
import types
import unittest
from datetime import timedelta
from pathlib import Path

from saas.application.backup_tenant import BackupTenant
from saas.application.errors import DatabaseOperationError
from saas.application.change_plan import ChangePlan
from saas.application.compute_package_closure import ComputePackageClosure
from saas.application.rotate_service_keys import RotateServiceKeys
from saas.infrastructure.bundle_catalog_json import read_package_spec
from saas.infrastructure.cli import main
from saas.infrastructure.composition import ControlPlaneSettings
from saas.tests.fakes import ROLES, World
from saas.application.dtos import AcquireLeaseRequest, BuildTemplateResult
from saas.application.plan_tool_packs import ShowPlanToolPacks
from saas.application.errors import BackupRestoreError
from saas.tests.wiring import (acquire_lease, backup_dump, cell_health, change_model_budget, change_package, delete_tenant, export_usage, provision_tenant,
                               prune_backups, report_model_usage, restore_backup, resume_tenant, scheduled_backups, suspend_tenant,
                               upgrade_cell)

LIFETIME = timedelta(days=90)


class FakePlane:
    """Stands in for ControlPlane: the same attribute names, built from the in-memory fakes."""

    def __init__(self, settings):
        self.settings = settings
        w = self.world = World()
        self.registry, self.secrets = w.registry, w.secrets
        self.provision_tenant = provision_tenant(w)
        self.change_plan = ChangePlan(w.registry, w.databases, w.runner, w.admin, w.manifests, w.catalog, w.tool_pack_catalog)
        self.suspend_tenant = suspend_tenant(w)
        self.resume_tenant = resume_tenant(w)
        self.rotate_service_keys = RotateServiceKeys(w.registry, w.admin, w.secrets, w.clock, ROLES, key_lifetime=LIFETIME)
        self.backup_tenant = BackupTenant(w.registry, w.backups, w.clock)
        self.backup_dump = backup_dump(w)
        self.restore_backup = restore_backup(w)
        self.scheduled_backups = scheduled_backups(w)
        self.upgrade_cell = upgrade_cell(w)
        self.export_usage = export_usage(w)
        self.delete_tenant = delete_tenant(w)
        self.show_plan_tool_packs = ShowPlanToolPacks(w.manifests, w.catalog, w.tool_pack_catalog)
        self.leases = w.leases
        self.change_model_budget = change_model_budget(w)
        self.change_package = change_package(w)
        self.read_package = read_package_spec
        self.compute_package_closure = ComputePackageClosure(w.manifests, w.bundles)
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

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(list(argv), plane_factory=self.factory)
        return code, out.getvalue(), err.getvalue()

    def provision(self, tenant='cafe1', key='k1'):
        return self.run_cli('provision', '--tenant', tenant, '--plan', 'starter', '--request-key', key)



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
        report = self.json_of('upgrade-cell')
        self.assertEqual([item['outcome'] for item in report['tenants']], ['upgraded'])
        self.assertEqual((report['rehearsal'], report['stopped']), (False, False))
        self.assertIn(('upgrade', 'smb_os_t_cafe1', ('agentic_smb', 'agentic_smb_replenishment')), list(self.world.journal))

    def test_modules_tenants_and_the_rehearsal_flag_are_passed_on(self):
        self.provision('cafe2', 'k2')
        report = self.json_of('upgrade-cell', '--module', 'base', '--module', 'mail', '--tenants', 'cafe2', '--rehearse', '--no-templates')
        self.assertEqual([(item['tenant_id'], item['outcome']) for item in report['tenants']], [('cafe2', 'rehearsal_passed')])
        self.assertEqual(report['templates'], [])
        self.assertTrue(any(entry[0] == 'upgrade' and entry[2] == ('base', 'mail') for entry in self.world.journal))

    def test_an_upgrade_that_had_to_roll_a_tenant_back_prints_the_report_and_exits_4(self):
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

    def test_a_package_change_that_was_rolled_back_exits_1(self):
        self.provision_package()
        self.plane.world.journal.fail_at['install'] = DatabaseOperationError('the install failed')
        code, out, err = self.run_cli('package-apply', '--file', self.spec_file(2, CORE, SALES, CRM))
        self.assertEqual((code, out), (1, ''))
        self.assertIn('PackageChangeFailedError', err)

    def test_a_template_is_built_from_a_plan_or_from_bundles(self):
        code, out, _ = self.run_cli('build-template', '--bundles', 'platform.core,shop.sales', '--database', 'smb_os_tpl_core')
        self.assertEqual((code, json.loads(out)['database_name']), (0, 'smb_os_tpl_core'))
        self.run_cli('build-template', '--plan', 'starter', '--database', 'smb_os_tpl_starter')
        self.assertEqual([(request.plan_name, request.bundles) for request in self.plane.built],
                         [('', ('platform.core', 'shop.sales')), ('starter', ())])
        for argv in (('--database', 'smb_os_tpl_x'), ('--plan', 'starter', '--bundles', 'platform.core', '--database', 'smb_os_tpl_x')):
            code, out, err = self.run_cli('build-template', *argv)
            self.assertEqual((code, out), (2, ''))


if __name__ == '__main__':
    unittest.main()
