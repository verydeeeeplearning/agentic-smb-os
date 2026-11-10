"""Backups of the pg_dump kind, restoring them, the schedule that takes them and the retention that removes them."""

from saas.application.dtos import (DeleteTenantRequest, PruneBackupsRequest, RestoreBackupRequest, ScheduledBackupRequest,
                                   TenantRequest)
from saas.application.errors import (BackupNotFoundError, DatabaseOperationError, BackupRestoreError, RestoreTargetExistsError,
                                     RestoreVerificationError, TenantNotFoundError)
from saas.domain.backup import PG_DUMP, SNAPSHOT
from saas.domain.errors import InvalidTenantStateError
from saas.domain.retention import RetentionPolicy
from saas.tests.ops_case import OpsCase
from saas.tests.wiring import (backup_dump, backup_snapshot, delete_tenant, prune_backups, restore_backup, scheduled_backups,
                               suspend_tenant)

SCRATCH = 'smb_os_bk_check1'


class BackupTenantTest(OpsCase):
    def test_a_snapshot_still_needs_a_suspended_tenant(self):
        self.add_tenant()
        with self.assertRaises(InvalidTenantStateError):
            backup_snapshot(self.w).execute(TenantRequest('cafe1'))

    def test_a_dump_can_be_taken_from_an_active_tenant_without_suspending_it(self):
        self.add_tenant()
        view = backup_dump(self.w).execute(TenantRequest('cafe1'))
        self.assertEqual((view.kind, self.status('cafe1')), (PG_DUMP, 'active'))
        self.assertEqual([record.location for record in self.w.registry.list_backups('cafe1')], [view.location])

    def test_a_dump_can_be_taken_from_a_suspended_tenant(self):
        self.add_tenant(suspended=True)
        self.assertEqual(backup_dump(self.w).execute(TenantRequest('cafe1')).kind, PG_DUMP)

    def test_a_tenant_that_is_not_in_service_has_no_dump(self):
        self.add_raw_tenant('cafe9', 'provisioning')
        with self.assertRaises(InvalidTenantStateError):
            backup_dump(self.w).execute(TenantRequest('cafe9'))
        self.assertEqual(self.w.registry.list_backups('cafe9'), ())

    def test_a_dump_taken_after_the_suspension_is_enough_to_delete_the_tenant(self):
        self.add_tenant(suspended=True)
        self.hours(1)
        backup_dump(self.w).execute(TenantRequest('cafe1'))
        self.assertEqual(delete_tenant(self.w).execute(DeleteTenantRequest('cafe1', 'cafe1')).status, 'deleted')

    def test_a_deleted_tenant_records_when_it_was_deleted(self):
        self.add_tenant(suspended=True)
        self.hours(1)
        backup_snapshot(self.w).execute(TenantRequest('cafe1'))
        self.hours(1)
        delete_tenant(self.w).execute(DeleteTenantRequest('cafe1', 'cafe1'))
        self.assertEqual(self.w.registry.get('cafe1').deleted_at, self.w.clock.now())


class RestoreBackupTest(OpsCase):
    def setUp(self):
        super().setUp()
        self.database = self.add_tenant()
        self.dump = backup_dump(self.w).execute(TenantRequest('cafe1'))
        self.hours(1)

    def restore(self, **options):
        return restore_backup(self.w).execute(RestoreBackupRequest('cafe1', target_database=options.pop('target', SCRATCH), **options))

    def test_the_latest_dump_is_restored_into_a_new_database_and_checked_against_the_backup(self):
        report = self.restore()
        self.assertEqual((report.database, report.location, report.kept), (SCRATCH, self.dump.location, True))
        self.assertEqual(self.w.databases.fingerprint(SCRATCH), self.w.databases.fingerprint(self.database))
        self.assertTrue(self.w.databases.exists(SCRATCH))

    def test_the_result_is_recorded_as_a_passing_restore_check(self):
        self.restore()
        check = self.w.registry.latest_restore_check('cafe1')
        self.assertEqual((check.ok, check.location, check.differences, check.checked_at), (True, self.dump.location, (), self.w.clock.now()))

    def test_a_restore_that_is_only_a_test_leaves_nothing_behind(self):
        self.restore(keep=False)
        self.assertFalse(self.w.databases.exists(SCRATCH))
        self.assertTrue(self.w.registry.latest_restore_check('cafe1').ok)

    def test_a_restored_database_that_differs_from_the_backup_is_dropped_and_reported(self):
        self.w.dumps.damage_restore = lambda database: self.w.databases.rows[database].update(res_partner=4)
        with self.assertRaises(RestoreVerificationError) as raised:
            self.restore()
        self.assertTrue(any('res_partner' in item for item in raised.exception.differences))
        self.assertFalse(self.w.databases.exists(SCRATCH))
        check = self.w.registry.latest_restore_check('cafe1')
        self.assertFalse(check.ok)
        self.assertTrue(any('res_partner' in item for item in check.differences))

    def test_a_restore_that_fails_is_recorded_as_a_failed_check_and_the_error_is_raised(self):
        self.w.dumps.fail_restore = BackupRestoreError('pg_restore exited with 1')
        with self.assertRaises(BackupRestoreError):
            self.restore()
        check = self.w.registry.latest_restore_check('cafe1')
        self.assertFalse(check.ok)
        self.assertIn('pg_restore exited with 1', check.differences[0])

    def test_an_existing_database_is_never_overwritten(self):
        with self.assertRaises(RestoreTargetExistsError):
            self.restore(target=self.database)
        with self.assertRaises(RestoreTargetExistsError):
            restore_backup(self.w).execute(RestoreBackupRequest('cafe1'))  # the default target is the tenant database, which exists
        self.assertEqual(self.w.databases.rows[self.database]['res_partner'], 5)

    def test_without_a_target_a_lost_tenant_database_is_restored_under_its_own_name(self):
        self.w.databases.drop(self.database)
        report = restore_backup(self.w).execute(RestoreBackupRequest('cafe1'))
        self.assertEqual(report.database, self.database)
        self.assertEqual(self.w.databases.rows[self.database], {'res_partner': 5, 'smb_pack_run': 2, 'ir_ui_view': 900})

    def test_a_backup_can_be_chosen_by_location_and_an_unknown_one_is_refused(self):
        self.hours(1)
        newer = backup_dump(self.w).execute(TenantRequest('cafe1'))
        self.assertEqual(self.restore(location=self.dump.location, keep=False).location, self.dump.location)
        self.assertEqual(self.restore(keep=False).location, newer.location)
        with self.assertRaises(BackupNotFoundError):
            self.restore(location='dump/cafe1/never')

    def test_without_any_dump_there_is_nothing_to_restore(self):
        self.add_tenant('cafe2')
        with self.assertRaises(BackupNotFoundError):
            restore_backup(self.w).execute(RestoreBackupRequest('cafe2', target_database=SCRATCH))

    def test_a_snapshot_is_restored_through_the_same_command(self):
        suspend_tenant(self.w).execute(TenantRequest('cafe1'))
        self.hours(1)
        snapshot = backup_snapshot(self.w).execute(TenantRequest('cafe1'))
        report = restore_backup(self.w).execute(RestoreBackupRequest('cafe1', kind=SNAPSHOT, target_database=SCRATCH))
        self.assertEqual(report.location, snapshot.location)

    def test_an_unknown_tenant_is_refused(self):
        with self.assertRaises(TenantNotFoundError):
            restore_backup(self.w).execute(RestoreBackupRequest('ghost', target_database=SCRATCH))


class ScheduledBackupsTest(OpsCase):
    def run_schedule(self, **options):
        return scheduled_backups(self.w).execute(ScheduledBackupRequest(**options))

    def actions(self, items):
        return {item.tenant_id: item.action for item in items}

    def test_every_tenant_in_service_gets_a_dump_and_the_others_are_left_out(self):
        self.add_tenant('cafe1')
        self.add_tenant('cafe2', suspended=True)
        self.add_raw_tenant('cafe3', 'provisioning')
        self.add_raw_tenant('cafe4', 'failed')
        items = self.run_schedule()
        self.assertEqual(self.actions(items), {'cafe1': 'backed_up', 'cafe2': 'backed_up'})
        self.assertEqual(len(self.w.registry.list_backups('cafe1')), 1)

    def test_a_dump_that_is_recent_enough_is_not_repeated(self):
        self.add_tenant('cafe1')
        self.run_schedule(interval_hours=24)
        self.hours(23)
        self.assertEqual(self.actions(self.run_schedule(interval_hours=24)), {'cafe1': 'fresh'})
        self.hours(2)
        self.assertEqual(self.actions(self.run_schedule(interval_hours=24)), {'cafe1': 'backed_up'})
        self.assertEqual(len(self.w.registry.list_backups('cafe1')), 2)

    def test_a_snapshot_does_not_count_as_a_recent_dump(self):
        self.add_tenant('cafe1', suspended=True)
        self.hours(1)
        backup_snapshot(self.w).execute(TenantRequest('cafe1'))
        self.assertEqual(self.actions(self.run_schedule()), {'cafe1': 'backed_up'})

    def test_one_failing_tenant_does_not_stop_the_others(self):
        self.add_tenant('cafe1')
        self.add_tenant('cafe2')
        self.w.dumps.fail_for['smb_os_t_cafe1'] = DatabaseOperationError('pg_dump exited with 1')
        items = {item.tenant_id: item for item in self.run_schedule()}
        self.assertEqual((items['cafe1'].action, items['cafe2'].action), ('failed', 'backed_up'))
        self.assertIn('pg_dump exited with 1', items['cafe1'].error)
        self.assertEqual(self.w.registry.list_backups('cafe1'), ())

    def test_verification_restores_each_new_dump_into_a_scratch_database_and_removes_it(self):
        self.add_tenant('cafe1')
        item, = self.run_schedule(verify=True)
        self.assertEqual((item.action, item.verified, item.error), ('backed_up', True, None))
        self.assertTrue(self.w.registry.latest_restore_check('cafe1').ok)
        self.assertEqual([name for name in self.w.databases.databases if name.startswith('smb_os_bk_chk_')], [])

    def test_a_failed_verification_is_reported_and_the_dump_stays_recorded(self):
        self.add_tenant('cafe1')
        self.w.dumps.damage_restore = lambda database: self.w.databases.rows[database].update(res_partner=0)
        item, = self.run_schedule(verify=True)
        self.assertEqual((item.action, item.verified), ('backed_up', False))
        self.assertIn('res_partner', item.error)
        self.assertEqual(len(self.w.registry.list_backups('cafe1')), 1)
        self.assertFalse(self.w.registry.latest_restore_check('cafe1').ok)

    def test_an_interval_of_zero_hours_or_less_is_refused(self):
        with self.assertRaises(ValueError):
            self.run_schedule(interval_hours=0)


class PruneBackupsTest(OpsCase):
    def prune(self, policy=RetentionPolicy(), **options):
        return prune_backups(self.w, policy).execute(PruneBackupsRequest(**options))

    def take_dumps(self, count, tenant_id='cafe1'):
        for _ in range(count):
            backup_dump(self.w).execute(TenantRequest(tenant_id))
            self.hours(24)

    def test_nothing_is_removed_while_the_backups_are_recent(self):
        self.add_tenant()
        self.take_dumps(3)
        self.assertEqual(self.prune(), [])
        self.assertEqual(len(self.w.registry.list_backups('cafe1')), 3)

    def test_old_backups_beyond_the_count_are_removed_from_storage_and_from_the_registry(self):
        self.add_tenant()
        self.take_dumps(10)
        self.days(20)
        removed = self.prune(RetentionPolicy(keep_last=3, keep_days=14))
        self.assertEqual(len(removed), 7)
        self.assertTrue(all(item.removed and item.error is None for item in removed))
        self.assertEqual(len(self.w.registry.list_backups('cafe1')), 3)
        self.assertEqual(len([name for name in self.w.journal.names() if name == 'backup_removed']), 7)

    def test_a_dry_run_reports_the_same_list_and_changes_nothing(self):
        self.add_tenant()
        self.take_dumps(10)
        self.days(20)
        removed = self.prune(RetentionPolicy(keep_last=3, keep_days=14), dry_run=True)
        self.assertEqual((len(removed), any(item.removed for item in removed)), (7, False))
        self.assertEqual(len(self.w.registry.list_backups('cafe1')), 10)
        self.assertNotIn('backup_removed', self.w.journal.names())

    def test_the_newest_backup_survives_even_a_very_strict_policy(self):
        self.add_tenant()
        self.take_dumps(3)
        self.days(400)
        self.prune(RetentionPolicy(keep_last=1, keep_days=0))
        self.assertEqual(len(self.w.registry.list_backups('cafe1')), 1)

    def test_the_backups_of_a_deleted_tenant_are_destroyed_after_the_grace_period(self):
        self.add_tenant(suspended=True)
        self.hours(1)
        backup_dump(self.w).execute(TenantRequest('cafe1'))
        backup_snapshot(self.w).execute(TenantRequest('cafe1'))
        delete_tenant(self.w).execute(DeleteTenantRequest('cafe1', 'cafe1'))
        self.days(29)
        self.assertEqual(self.prune(), [])
        self.days(2)
        removed = self.prune()
        self.assertEqual(sorted(item.kind for item in removed), sorted([PG_DUMP, SNAPSHOT]))
        self.assertEqual(self.w.registry.list_backups('cafe1'), ())

    def test_a_backup_that_cannot_be_removed_stays_recorded_and_the_rest_is_still_processed(self):
        self.add_tenant()
        self.take_dumps(5)
        self.days(20)
        oldest, second = self.w.registry.list_backups('cafe1')[:2]
        self.w.dumps.fail_remove[oldest.location] = DatabaseOperationError('folder is locked')
        removed = {item.location: item for item in self.prune(RetentionPolicy(keep_last=3, keep_days=14))}
        self.assertFalse(removed[oldest.location].removed)
        self.assertIn('folder is locked', removed[oldest.location].error)
        self.assertTrue(removed[second.location].removed)
        self.assertIn(oldest.location, [record.location for record in self.w.registry.list_backups('cafe1')])
