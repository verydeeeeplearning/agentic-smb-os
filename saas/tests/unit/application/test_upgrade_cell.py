"""Upgrading the tenants of a cell: templates first, one tenant at a time, a failed tenant restored from its own dump, and a
rehearsal on copies that never touches a real tenant."""

import unittest

from dataclasses import replace

from saas.application.delivery_snapshots import DeliverySnapshots
from saas.application.dtos import ProvisionTenantRequest, TenantRequest, UpgradeCellRequest, upgrade_plan_payload
from saas.application.errors import (BackupRestoreError, DatabaseOperationError, OdooCommandError, TenantInOtherCellError,
                                     TenantNotFoundError)
from saas.application.upgrade_cell import UpgradeCell
from saas.application.plan_upgrade import PlanUpgrade
from saas.domain.backup import PG_DUMP
from saas.domain.config_summary import ConfigIssue, ConfigSummary
from saas.domain.errors import CellDoesNotOwnTemplatesError
from saas.domain.module_version import ModuleChange
from saas.domain.package import PackageSpec
from saas.domain.upgrade import UpgradeOutcome as O
from saas.tests.fakes import DEDICATED_CELL, SHARED_CELL
from saas.tests.ops_case import ROWS, OpsCase
from saas.tests.wiring import backup_dump, provision_tenant, restore_backup, resume_tenant, suspend_tenant, upgrade_cell

MODULES = ('agentic_smb', 'agentic_smb_replenishment')
STAMP = '20261108090000'  # the fake clock stands still, so scratch names are predictable
MOVES = {'accounts_active', 'backup', 'upgrade', 'restore', 'drop', 'clone'}


class UpgradeCase(OpsCase):
    def setUp(self):
        super().setUp()
        self.d1, self.d2 = self.add_tenant('cafe1'), self.add_tenant('cafe2')
        self.d3 = self.add_tenant('cafe3', suspended=True)

    def run_upgrade(self, **options):
        self.mark = len(self.w.journal)
        options.setdefault('modules', MODULES)
        return upgrade_cell(self.w).execute(UpgradeCellRequest(**options))

    def outcomes(self, report):
        return {item.tenant_id: item.outcome for item in report.tenants}

    def untouched(self, database):
        return self.trail(database, self.mark) == []


class ApplyTest(UpgradeCase):
    def test_invalid_configuration_alone_rolls_back_that_customer(self):
        view = ConfigSummary({'workflow': 1}, 1, 'a' * 64, (), 0, 0, {}, {})

        class Reader:
            reports = iter((view, replace(view, invalid=(ConfigIssue('workflow', 'source', 'workflow_pack_unavailable'),))))

            def read_config_summary(self, _database):
                return next(self.reports)

        snapshots = DeliverySnapshots(Reader(), self.w.registry, self.w.clock, 'release1')
        cell = upgrade_cell(self.w, snapshots=snapshots)
        report = cell.execute(UpgradeCellRequest(modules=MODULES, tenants=('cafe1',), include_templates=False))
        row = report.tenants[0]
        self.assertEqual((row.outcome, row.differences, self.status('cafe1')),
                         ('rolled_back', ('config: workflow invalid 0 -> 1',), 'suspended'))
        self.assertEqual([(record.event, record.error) for record in self.w.registry.list_delivery_snapshots('cafe1')],
                         [('upgrade_before', None), ('upgrade_after', 'DataLost')])

    def test_a_reviewed_plan_checks_guards_before_mutation_then_uses_installed_modules(self):
        w = self.w
        for database in (self.d1, self.d3, 'smb_os_tpl_starter', 'smb_os_tpl_growth'):
            w.databases.databases[database].add('agentic_smb_example')
        w.databases.databases[self.d3].add('website')
        self.add_raw_tenant('unfinished', 'provisioning')
        change = ModuleChange('agentic_smb_example', '20.0.1.0.0', '20.0.1.1.0', (),
                              new_storage=frozenset({('res.users', 'smb_example', 'Char')}), new_views=('operator_form',))

        class Reader:
            row = change

            def read(self, base, head):
                return base, head, (self.row,)

        reader = Reader()
        planner = PlanUpgrade(reader, w.databases, w.registry, w.catalog, cell=SHARED_CELL, template_prefix='smb_os_tpl_')
        run = upgrade_cell(w, planner=planner).execute

        def reviewed():
            return upgrade_plan_payload(planner.execute('older', 'newer'))

        payload = reviewed()
        mark = len(w.journal)
        cases = ((UpgradeCellRequest(plan=payload), 'before switching'),
                 (UpgradeCellRequest(plan=payload, include_templates=False), 'templates first'),
                 (UpgradeCellRequest(plan={**payload, 'unknown': True}), 'has changed'))
        for request, reason in cases:
            with self.assertRaisesRegex(ValueError, reason):
                run(request)
        reader.row = replace(change, old_storage=frozenset({('res.users', 'old_note', 'Char')}))
        with self.assertRaisesRegex(ValueError, 'has blockers'):
            run(UpgradeCellRequest(plan=reviewed()))
        self.assertEqual(len(w.journal), mark)

        reader.row = change
        suspend_tenant(w).execute(TenantRequest('cafe1'))
        report = run(UpgradeCellRequest(plan=payload))
        self.assertEqual(self.outcomes(report), {'cafe1': 'upgraded', 'cafe2': 'skipped', 'cafe3': 'upgraded', 'unfinished': 'skipped'})
        self.assertIn(('upgrade', self.d1, ('agentic_smb_example',)), w.journal)
        self.assertIn(('upgrade', self.d3, ('base',)), w.journal)
        self.assertEqual([self.status(name) for name in ('cafe1', 'cafe2', 'cafe3')], ['suspended', 'active', 'suspended'])

    def test_every_tenant_in_service_is_upgraded_and_ends_in_the_status_it_started_in(self):
        report = self.run_upgrade()
        self.assertEqual(self.outcomes(report), {'cafe1': O.UPGRADED.value, 'cafe2': O.UPGRADED.value, 'cafe3': O.UPGRADED.value})
        self.assertEqual([self.status(name) for name in ('cafe1', 'cafe2', 'cafe3')], ['active', 'active', 'suspended'])
        self.assertFalse(report.stopped)

    def test_an_active_tenant_is_suspended_dumped_upgraded_and_resumed_in_that_order(self):
        self.run_upgrade()
        self.assertEqual(self.trail(self.d1, self.mark, MOVES), ['accounts_active', 'backup', 'upgrade', 'accounts_active'])
        self.assertEqual(self.trail(self.d3, self.mark, MOVES), ['backup', 'upgrade'])  # already suspended: not resumed

    def test_every_tenant_has_a_dump_taken_just_before_its_upgrade(self):
        report = self.run_upgrade()
        for item in report.tenants:
            records = self.w.registry.list_backups(item.tenant_id)
            self.assertEqual(([record.kind for record in records], item.backup), ([PG_DUMP], records[0].location))

    def test_the_tenants_go_one_after_the_other_in_id_order(self):
        self.run_upgrade()
        order = [entry[1] for entry in list(self.w.journal)[self.mark:] if entry[0] == 'upgrade' and entry[1].startswith('smb_os_t_')]
        self.assertEqual(order, [self.d1, self.d2, self.d3])

    def test_the_modules_to_upgrade_are_passed_to_odoo(self):
        self.run_upgrade(modules=('agentic_smb',))
        self.assertIn(('upgrade', self.d1, ('agentic_smb',)), list(self.w.journal))

    def test_a_list_of_tenants_narrows_the_upgrade_and_an_unknown_id_changes_nothing(self):
        report = self.run_upgrade(tenants=('cafe2',))
        self.assertEqual(self.outcomes(report), {'cafe2': O.UPGRADED.value})
        self.assertTrue(self.untouched(self.d1) and self.untouched(self.d3))
        mark = len(self.w.journal)
        with self.assertRaises(TenantNotFoundError):
            upgrade_cell(self.w).execute(UpgradeCellRequest(modules=MODULES, tenants=('cafe1', 'ghost')))
        self.assertEqual(len(self.w.journal), mark)

    def test_tenants_that_are_not_in_service_are_reported_as_skipped(self):
        self.add_raw_tenant('cafe4', 'failed')
        self.add_raw_tenant('cafe5', 'provisioning')
        report = self.run_upgrade()
        self.assertEqual((self.outcomes(report)['cafe4'], self.outcomes(report)['cafe5']), (O.SKIPPED.value, O.SKIPPED.value))
        self.assertEqual({item.tenant_id: item.detail for item in report.tenants if item.outcome == O.SKIPPED.value},
                         {'cafe4': 'failed', 'cafe5': 'provisioning'})

    def test_a_request_without_modules_or_with_a_zero_failure_limit_is_refused(self):
        for options in ({'modules': ()}, {'max_failures': 0}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.run_upgrade(**options)


class RequiredModuleInstallTest(UpgradeCase):
    addon = 'agentic_smb_workspace'

    def setUp(self):
        super().setUp()
        self.w.databases.databases[self.d1].add('agentic_smb')
        self.w.runner.effects[self.addon] = {self.addon}

    def update(self, *, rehearsal=False):
        w = self.w
        cell = UpgradeCell(w.registry, w.databases, w.runner, backup_dump(w), restore_backup(w), suspend_tenant(w),
                           resume_tenant(w), w.catalog, w.clock, cell=SHARED_CELL, packages=w.registry, template_prefix='smb_os_tpl_',
                           required_modules=('agentic_smb', self.addon))
        self.mark = len(w.journal)
        return cell.execute(UpgradeCellRequest(modules=('base',), tenants=('cafe1',), rehearse=rehearsal, include_templates=False))

    def test_missing_required_modules_are_installed_before_upgrade_and_are_not_reinstalled(self):
        report = self.update()
        self.assertEqual(report.tenants[0].outcome, O.UPGRADED.value)
        self.assertEqual(self.trail(self.d1, self.mark, {'install', 'upgrade'}), ['install', 'upgrade'])
        self.assertIn(('install', self.d1, (self.addon,)), self.w.journal)
        self.assertIn(self.addon, self.w.databases.installed_modules(self.d1))
        self.update()
        self.assertEqual(self.trail(self.d1, self.mark, {'install', 'upgrade'}), ['upgrade'])

    def test_install_failure_restores_the_dump_and_keeps_the_tenant_suspended(self):
        self.w.journal.fail_at['install'] = OdooCommandError('install failed')
        report = self.update()
        self.assertEqual((report.tenants[0].outcome, self.status('cafe1')), (O.ROLLED_BACK.value, 'suspended'))
        self.assertEqual(self.trail(self.d1, self.mark, {'backup', 'install', 'upgrade', 'restore'}), ['backup', 'install', 'restore'])
        self.assertNotIn(self.addon, self.w.databases.installed_modules(self.d1))

    def test_uninstalled_modules_after_a_successful_command_fail_the_upgrade(self):
        self.w.runner.effects.clear()
        report = self.update()
        self.assertEqual((report.tenants[0].outcome, self.status('cafe1')), (O.ROLLED_BACK.value, 'suspended'))
        self.assertIn(self.addon, report.tenants[0].detail)

    def test_rehearsal_installs_only_in_the_scratch_database(self):
        report = self.update(rehearsal=True)
        self.assertEqual(report.tenants[0].outcome, O.REHEARSAL_PASSED.value)
        scratch = f'smb_os_bk_rh_cafe1_{STAMP}'
        self.assertEqual(self.trail(scratch, self.mark, {'install', 'upgrade'}), ['install', 'upgrade'])
        self.assertEqual(self.trail(self.d1, self.mark, {'install', 'upgrade'}), [])
        self.assertNotIn(self.addon, self.w.databases.installed_modules(self.d1))


LOYALTY, BOOKING = 'customer_cafe1_loyalty', 'customer_cafe1_booking'


class CustomModuleTest(UpgradeCase):
    """The modules made for a customer are updated with that customer's database and nowhere else."""

    def give_package(self, tenant_id, *custom_modules_by_revision, applied=None):
        """Store a package revision per list of custom modules, and mark the tenant as holding `applied` (the last by default)."""
        for revision, custom_modules in enumerate(custom_modules_by_revision, start=1):
            self.w.registry.add_package_spec(PackageSpec(tenant_id, revision, ('platform.core',), custom_modules=custom_modules),
                                             self.w.clock.now())
        tenant = self.w.registry.get(tenant_id)
        self.w.registry.save(replace(tenant, package_revision=applied or len(custom_modules_by_revision)))

    def upgraded_with(self, database):
        return [entry[2] for entry in self.w.journal if entry[0] == 'upgrade' and entry[1] == database]

    def test_a_customer_with_modules_of_its_own_gets_them_updated_together_with_the_product_modules(self):
        self.give_package('cafe1', (LOYALTY, BOOKING))
        self.run_upgrade()
        self.assertEqual(self.upgraded_with(self.d1), [(*MODULES, LOYALTY, BOOKING)])
        self.assertEqual(self.upgraded_with(self.d2), [MODULES])                       # another customer is not given them

    def test_a_module_the_request_already_names_is_updated_once(self):
        self.give_package('cafe1', (LOYALTY,))
        self.run_upgrade(modules=(LOYALTY, 'agentic_smb'))
        self.assertEqual(self.upgraded_with(self.d1), [(LOYALTY, 'agentic_smb')])

    def test_the_modules_of_the_revision_the_database_holds_count_and_not_those_of_a_later_stored_one(self):
        self.give_package('cafe1', (LOYALTY,), (BOOKING,), applied=1)
        self.run_upgrade()
        self.assertEqual(self.upgraded_with(self.d1), [(*MODULES, LOYALTY)])

    def test_a_tenant_whose_applied_revision_is_not_stored_is_given_the_product_modules_only(self):
        self.give_package('cafe1', (LOYALTY,))
        self.w.registry.save(replace(self.w.registry.get('cafe1'), package_revision=2))
        self.run_upgrade()
        self.assertEqual(self.upgraded_with(self.d1), [MODULES])

    def test_a_rehearsal_updates_the_same_modules_on_the_copy(self):
        self.give_package('cafe1', (LOYALTY,))
        self.run_upgrade(rehearse=True, tenants=('cafe1',))
        self.assertEqual(self.upgraded_with(f'smb_os_bk_rh_cafe1_{STAMP}'), [(*MODULES, LOYALTY)])
        self.assertEqual(self.upgraded_with(self.d1), [])                                # the real database is not touched

    def test_the_templates_get_the_product_modules_only(self):
        self.give_package('cafe1', (LOYALTY,))
        self.run_upgrade()
        self.assertEqual(self.upgraded_with('smb_os_tpl_starter'), [MODULES])


class CellTest(UpgradeCase):
    """A cell upgrades its own customers. The templates every cell copies from belong to the shared cell."""

    def add_dedicated(self, tenant_id='cafe9'):
        provision_tenant(self.w, cell=DEDICATED_CELL).execute(ProvisionTenantRequest(f'key-{tenant_id}', tenant_id, 'starter'))
        return f'smb_os_t_{tenant_id}'

    def test_the_upgrade_of_one_cell_leaves_the_customers_of_another_cell_alone(self):
        other = self.add_dedicated()
        report = self.run_upgrade()
        self.assertEqual(sorted(self.outcomes(report)), ['cafe1', 'cafe2', 'cafe3'])
        self.assertTrue(self.untouched(other))
        self.mark = len(self.w.journal)
        report = upgrade_cell(self.w, DEDICATED_CELL).execute(UpgradeCellRequest(modules=MODULES, include_templates=False))
        self.assertEqual(sorted(self.outcomes(report)), ['cafe9'])
        self.assertTrue(all(self.untouched(database) for database in (self.d1, self.d2, self.d3)))

    def test_a_tenant_of_another_cell_cannot_be_named(self):
        self.add_dedicated()
        with self.assertRaises(TenantInOtherCellError):
            self.run_upgrade(tenants=('cafe9',))

    def test_a_dedicated_cell_refuses_to_upgrade_the_templates_before_anything_is_changed(self):
        self.add_dedicated()
        mark = len(self.w.journal)
        with self.assertRaises(CellDoesNotOwnTemplatesError):
            upgrade_cell(self.w, DEDICATED_CELL).execute(UpgradeCellRequest(modules=MODULES))
        self.assertEqual(len(self.w.journal), mark)

    def test_the_shared_cell_upgrades_the_templates_as_before(self):
        report = self.run_upgrade()
        self.assertEqual([item.outcome for item in report.templates if item.database == 'smb_os_tpl_starter'], [O.UPGRADED.value])


class FailureTest(UpgradeCase):
    def test_a_tenant_whose_upgrade_fails_is_restored_from_its_dump_and_the_others_are_not_affected(self):
        self.w.runner.fail_upgrade[self.d2] = OdooCommandError('odoo update exited with 1')
        report = self.run_upgrade(max_failures=2)
        self.assertEqual(self.outcomes(report), {'cafe1': O.UPGRADED.value, 'cafe2': O.ROLLED_BACK.value, 'cafe3': O.UPGRADED.value})
        self.assertEqual(self.w.databases.rows[self.d2], ROWS)
        self.assertEqual(self.w.databases.fingerprint(self.d2), self.w.dumps.stored[report.tenants[1].backup])
        self.assertEqual(self.status('cafe2'), 'suspended')  # the code is the new one; the operator decides when to resume
        failed = report.tenants[1]
        self.assertIn('odoo update exited with 1', failed.detail)
        self.assertEqual(self.trail(self.d1, self.mark, {'restore', 'drop'}), [])
        self.assertEqual(self.trail(self.d3, self.mark, {'restore', 'drop'}), [])
        self.assertEqual((self.status('cafe1'), self.status('cafe3')), ('active', 'suspended'))

    def test_by_default_the_rollout_stops_at_the_first_failure_and_leaves_the_rest_untouched(self):
        self.w.runner.fail_upgrade[self.d1] = OdooCommandError('boom')
        report = self.run_upgrade()
        self.assertEqual(self.outcomes(report), {'cafe1': O.ROLLED_BACK.value, 'cafe2': O.NOT_STARTED.value, 'cafe3': O.NOT_STARTED.value})
        self.assertTrue(report.stopped)
        self.assertTrue(self.untouched(self.d2) and self.untouched(self.d3))
        self.assertEqual((self.status('cafe2'), self.status('cafe3')), ('active', 'suspended'))

    def test_a_loss_of_rows_is_caught_and_rolled_back(self):
        self.w.runner.on_upgrade[self.d1] = lambda database: self.w.databases.rows[database].update(smb_pack_run=0)
        report = self.run_upgrade(max_failures=2)
        item = report.tenants[0]
        self.assertEqual(item.outcome, O.ROLLED_BACK.value)
        self.assertTrue(any('smb_pack_run' in difference for difference in item.differences))
        self.assertEqual(self.w.databases.rows[self.d1]['smb_pack_run'], 2)

    def test_rows_of_tables_that_an_upgrade_rewrites_are_not_a_loss(self):
        self.w.runner.on_upgrade[self.d1] = lambda database: self.w.databases.rows[database].update(ir_ui_view=10, smb_pack_run=3)
        self.assertEqual(self.run_upgrade().tenants[0].outcome, O.UPGRADED.value)

    def test_when_the_dump_cannot_be_restored_the_tenant_is_left_suspended_and_reported_as_not_restored(self):
        self.w.runner.fail_upgrade[self.d1] = OdooCommandError('boom')
        self.w.dumps.fail_restore = BackupRestoreError('disk full')
        report = self.run_upgrade()
        item = report.tenants[0]
        self.assertEqual(item.outcome, O.ROLLBACK_FAILED.value)
        self.assertIn('disk full', item.detail)
        self.assertEqual(self.status('cafe1'), 'suspended')
        self.assertTrue(report.stopped)

    def test_a_tenant_whose_dump_fails_is_not_touched_and_is_put_back_in_service(self):
        self.w.dumps.fail_for[self.d1] = DatabaseOperationError('pg_dump exited with 1')
        report = self.run_upgrade(max_failures=2)
        self.assertEqual(report.tenants[0].outcome, O.BACKUP_FAILED.value)
        self.assertEqual(self.trail(self.d1, self.mark, {'upgrade', 'drop'}), [])
        self.assertEqual(self.status('cafe1'), 'active')
        self.assertEqual(report.tenants[1].outcome, O.UPGRADED.value)

    def test_an_upgrade_that_worked_but_could_not_resume_the_tenant_is_reported(self):
        class BrokenResume:
            def execute(self, request):
                raise DatabaseOperationError('the accounts could not be switched on')

        w = self.w
        cell = UpgradeCell(w.registry, w.databases, w.runner, backup_dump(w), restore_backup(w), suspend_tenant(w), BrokenResume(),
                           w.catalog, w.clock, cell=SHARED_CELL, packages=w.registry, template_prefix='smb_os_tpl_')
        report = cell.execute(UpgradeCellRequest(modules=MODULES, tenants=('cafe1',)))
        self.assertEqual(report.tenants[0].outcome, O.UPGRADED_NOT_RESUMED.value)
        self.assertEqual(self.status('cafe1'), 'suspended')


class BrokenStep:
    """A suspend or resume use case that always fails."""

    def execute(self, request):
        raise DatabaseOperationError('the accounts could not be switched')


class StepFailureTest(UpgradeCase):
    def cell(self, *, suspend=None, resume=None):
        w = self.w
        return UpgradeCell(w.registry, w.databases, w.runner, backup_dump(w), restore_backup(w), suspend or suspend_tenant(w),
                           resume or BrokenStep(), w.catalog, w.clock, cell=SHARED_CELL, packages=w.registry, template_prefix='smb_os_tpl_')

    def test_a_tenant_that_cannot_be_suspended_is_not_touched(self):
        mark = len(self.w.journal)
        report = self.cell(suspend=BrokenStep()).execute(UpgradeCellRequest(modules=MODULES, tenants=('cafe1',), include_templates=False))
        self.assertEqual(report.tenants[0].outcome, O.FAILED.value)
        self.assertIn('could not be suspended', report.tenants[0].detail)
        self.assertEqual(self.trail(self.d1, mark, {'backup', 'upgrade', 'drop'}), [])
        self.assertEqual(self.status('cafe1'), 'active')

    def test_a_failed_dump_that_cannot_put_the_tenant_back_in_service_says_so(self):
        self.w.dumps.fail_for[self.d1] = DatabaseOperationError('pg_dump exited with 1')
        report = self.cell().execute(UpgradeCellRequest(modules=MODULES, tenants=('cafe1',), include_templates=False))
        item = report.tenants[0]
        self.assertEqual(item.outcome, O.BACKUP_FAILED.value)
        self.assertIn('pg_dump exited with 1', item.detail)
        self.assertIn('could not be resumed either', item.detail)
        self.assertEqual(self.status('cafe1'), 'suspended')


    def test_a_failed_dump_of_a_tenant_that_was_suspended_before_leaves_it_suspended(self):
        self.w.dumps.fail_for[self.d3] = DatabaseOperationError('pg_dump exited with 1')
        report = self.run_upgrade(tenants=('cafe3',), include_templates=False)
        self.assertEqual((report.tenants[0].outcome, report.tenants[0].detail), (O.BACKUP_FAILED.value, 'pg_dump exited with 1'))
        self.assertEqual(self.status('cafe3'), 'suspended')


class TemplateTest(UpgradeCase):
    def test_a_template_that_worked_on_its_copy_but_fails_in_place_is_reported_and_stops_the_rollout(self):
        self.w.runner.fail_upgrade['smb_os_tpl_starter'] = OdooCommandError('in place failed')
        report = self.run_upgrade()
        self.assertEqual(report.templates[0].outcome, O.FAILED.value)
        self.assertIn('rebuild the template', report.templates[0].detail)
        self.assertTrue(report.stopped)
        self.assertEqual(set(self.outcomes(report).values()), {O.NOT_STARTED.value})

    def test_a_scratch_copy_that_cannot_be_dropped_does_not_hide_the_result(self):
        self.w.databases.fail_drop = True
        report = self.run_upgrade(tenants=('cafe1',))
        self.assertEqual({item.outcome for item in report.templates}, {O.UPGRADED.value})
        self.assertEqual(self.outcomes(report), {'cafe1': O.UPGRADED.value})

    def test_a_template_is_upgraded_on_a_copy_first_and_then_in_place_before_any_tenant(self):
        report = self.run_upgrade()
        self.assertEqual({item.database: item.outcome for item in report.templates},
                         {'smb_os_tpl_starter': O.UPGRADED.value, 'smb_os_tpl_growth': O.UPGRADED.value})
        entries = [(entry[0], entry[1:]) for entry in list(self.w.journal)[self.mark:]]
        scratch = f'smb_os_bk_tpl_starter_{STAMP}'
        about_starter = [step for step in entries if 'smb_os_tpl_starter' in str(step) or scratch in str(step)]
        self.assertEqual(about_starter, [('clone', ('smb_os_tpl_starter', scratch)), ('upgrade', (scratch, MODULES)), ('drop', (scratch,)),
                                         ('upgrade', ('smb_os_tpl_starter', MODULES))])
        first_tenant_step = next(index for index, step in enumerate(entries) if self.d1 in str(step))
        last_template_step = max(index for index, step in enumerate(entries) if step[0] == 'upgrade' and 'smb_os_tpl_' in str(step))
        self.assertLess(last_template_step, first_tenant_step)

    def test_the_template_packages_are_copied_from_is_upgraded_with_the_plan_templates(self):
        w = self.w
        cell = UpgradeCell(w.registry, w.databases, w.runner, backup_dump(w), restore_backup(w), suspend_tenant(w), resume_tenant(w),
                           w.catalog, w.clock, cell=SHARED_CELL, packages=w.registry, template_prefix='smb_os_tpl_',
                           extra_templates=('smb_os_tpl_core', 'smb_os_tpl_gone'))
        report = cell.execute(UpgradeCellRequest(modules=MODULES, tenants=('cafe1',)))
        self.assertEqual({item.database: item.outcome for item in report.templates},
                         {'smb_os_tpl_starter': O.UPGRADED.value, 'smb_os_tpl_growth': O.UPGRADED.value,
                          'smb_os_tpl_core': O.UPGRADED.value, 'smb_os_tpl_gone': O.SKIPPED.value})
        self.assertIn(('clone', 'smb_os_tpl_core', f'smb_os_bk_tpl_core_{STAMP}'), list(w.journal))

    def test_a_template_that_fails_on_its_copy_stops_the_rollout_before_any_tenant_is_touched(self):
        self.w.runner.fail_upgrade[f'smb_os_bk_tpl_starter_{STAMP}'] = OdooCommandError('template update failed')
        report = self.run_upgrade()
        self.assertEqual(report.templates[0].outcome, O.REHEARSAL_FAILED.value)
        self.assertNotIn(('upgrade', 'smb_os_tpl_starter', MODULES), list(self.w.journal))
        self.assertEqual(set(self.outcomes(report).values()), {O.NOT_STARTED.value})
        self.assertTrue(report.stopped)
        for database in (self.d1, self.d2, self.d3):
            self.assertTrue(self.untouched(database))
        self.assertFalse(self.w.databases.exists(f'smb_os_bk_tpl_starter_{STAMP}'))  # the copy is removed even when it failed

    def test_a_template_that_does_not_exist_is_skipped(self):
        del self.w.databases.databases['smb_os_tpl_growth']
        report = self.run_upgrade()
        self.assertEqual({item.database: item.outcome for item in report.templates}['smb_os_tpl_growth'], O.SKIPPED.value)
        self.assertEqual(self.outcomes(report)['cafe1'], O.UPGRADED.value)

    def test_templates_can_be_left_out(self):
        report = self.run_upgrade(include_templates=False)
        self.assertEqual(report.templates, ())
        self.assertNotIn(('upgrade', 'smb_os_tpl_starter', MODULES), list(self.w.journal))

    def test_a_template_that_fails_stops_the_templates_after_it_and_they_are_neither_copied_nor_upgraded(self):
        self.w.runner.fail_upgrade[f'smb_os_bk_tpl_starter_{STAMP}'] = OdooCommandError('template update failed')
        report = self.run_upgrade()
        self.assertEqual([(item.database, item.outcome) for item in report.templates], [('smb_os_tpl_starter', O.REHEARSAL_FAILED.value)])
        self.assertTrue(self.untouched('smb_os_tpl_growth'))


class RehearsalTest(UpgradeCase):
    def test_a_rehearsal_upgrades_restored_copies_and_never_touches_a_real_tenant(self):
        report = self.run_upgrade(rehearse=True)
        self.assertEqual(self.outcomes(report), {name: O.REHEARSAL_PASSED.value for name in ('cafe1', 'cafe2', 'cafe3')})
        self.assertTrue(report.rehearsal)
        upgraded = [entry[1] for entry in list(self.w.journal)[self.mark:] if entry[0] == 'upgrade']
        self.assertTrue(all(name.startswith(('smb_os_bk_rh_', 'smb_os_bk_tpl_')) for name in upgraded), upgraded)
        for database in (self.d1, self.d2, self.d3):
            self.assertEqual(self.trail(database, self.mark, {'accounts_active', 'upgrade', 'drop', 'restore'}), [])
        self.assertEqual([self.status(name) for name in ('cafe1', 'cafe2', 'cafe3')], ['active', 'active', 'suspended'])
        self.assertEqual([name for name in self.w.databases.databases if name.startswith(('smb_os_bk_rh_', 'smb_os_bk_tpl_'))], [])

    def test_a_rehearsal_does_not_change_the_templates_in_place(self):
        self.run_upgrade(rehearse=True)
        self.assertNotIn(('upgrade', 'smb_os_tpl_starter', MODULES), list(self.w.journal))

    def test_a_tenant_whose_copy_fails_is_reported_and_the_others_are_still_rehearsed(self):
        self.w.runner.fail_upgrade[f'smb_os_bk_rh_cafe2_{STAMP}'] = OdooCommandError('copy failed')
        report = self.run_upgrade(rehearse=True)
        self.assertEqual(self.outcomes(report), {'cafe1': O.REHEARSAL_PASSED.value, 'cafe2': O.REHEARSAL_FAILED.value,
                                                 'cafe3': O.REHEARSAL_PASSED.value})
        self.assertFalse(report.stopped)
        self.assertFalse(self.w.databases.exists(f'smb_os_bk_rh_cafe2_{STAMP}'))

    def test_a_rehearsal_finds_a_loss_of_rows_on_the_copy(self):
        self.w.runner.on_upgrade[f'smb_os_bk_rh_cafe1_{STAMP}'] = lambda database: self.w.databases.rows[database].update(res_partner=1)
        item = self.run_upgrade(rehearse=True).tenants[0]
        self.assertEqual(item.outcome, O.REHEARSAL_FAILED.value)
        self.assertTrue(any('res_partner' in difference for difference in item.differences))
        self.assertEqual(self.w.databases.rows[self.d1]['res_partner'], 5)

    def test_a_dump_that_cannot_be_restored_fails_the_rehearsal(self):
        self.w.dumps.fail_restore = BackupRestoreError('pg_restore exited with 1')
        item = self.run_upgrade(rehearse=True).tenants[0]
        self.assertEqual(item.outcome, O.REHEARSAL_FAILED.value)
        self.assertIn('pg_restore exited with 1', item.detail)

    def test_a_rehearsal_leaves_a_dump_and_a_passing_restore_check_for_each_tenant(self):
        self.run_upgrade(rehearse=True)
        for name in ('cafe1', 'cafe2', 'cafe3'):
            self.assertEqual(len(self.w.registry.list_backups(name)), 1)
            self.assertTrue(self.w.registry.latest_restore_check(name).ok)


if __name__ == '__main__':
    unittest.main()
