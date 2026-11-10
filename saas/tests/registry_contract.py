"""Behaviour every TenantRegistryPort implementation must have. Mixed into one TestCase per implementation."""

import threading
from datetime import timedelta

from saas.application.errors import IdempotencyConflictError, TenantAlreadyExistsError, TenantNotFoundError
from saas.domain.backup import PG_DUMP, BackupRecord, RestoreCheck
from saas.domain.tenant import Tenant, TenantStatus
from saas.tests.fakes import T0

PRINT_A, PRINT_B = 'a' * 64, 'b' * 64


def new_tenant(tenant_id='cafe1', plan='starter'):
    return Tenant.request(tenant_id, plan, T0)


class RegistryContract:
    def make_registry(self):
        raise NotImplementedError

    def setUp(self):
        self.registry = self.make_registry()

    def test_a_new_tenant_is_stored_and_found(self):
        tenant, created = self.registry.register('k1', PRINT_A, new_tenant())
        self.assertTrue(created)
        self.assertEqual(self.registry.get('cafe1'), tenant)
        self.assertIsNone(self.registry.get('nobody'))

    def test_every_field_survives_a_round_trip(self):
        self.registry.register('k1', PRINT_A, new_tenant())
        full = (new_tenant().activate(('control_worker', 'crm_worker'), T0 + timedelta(days=90))
                .with_plan('growth', frozenset({'crm', 'mail'})).suspend(T0 + timedelta(minutes=3)))
        self.registry.save(full)
        self.assertEqual(self.registry.get('cafe1'), full)
        failed = new_tenant('cafe2').fail('boom ' + 'é' * 10)
        self.registry.register('k2', PRINT_B, new_tenant('cafe2'))
        self.registry.save(failed)
        self.assertEqual(self.registry.get('cafe2'), failed)
        deleted = full.begin_delete().mark_deleted(T0 + timedelta(days=2))
        self.registry.save(deleted)
        self.assertEqual(self.registry.get('cafe1'), deleted)
        self.assertEqual(self.registry.get('cafe1').deleted_at, T0 + timedelta(days=2))

    def test_times_come_back_in_utc_so_a_stored_tenant_prints_like_a_new_one(self):
        self.registry.register('k1', PRINT_A, new_tenant())
        self.registry.save(new_tenant().activate(('control_worker',), T0 + timedelta(days=90)).suspend(T0 + timedelta(hours=1)))
        self.registry.add_backup('cafe1', BackupRecord('cluster_snapshot', 'x', T0 + timedelta(hours=2), 1))
        stored = self.registry.get('cafe1')
        for moment in (stored.created_at, stored.keys_expire_at, stored.suspended_at, self.registry.latest_backup('cafe1').taken_at):
            self.assertEqual(moment.utcoffset(), timedelta(0))
        self.assertEqual(str(stored.keys_expire_at), str(T0 + timedelta(days=90)))

    def test_the_same_key_and_content_returns_the_stored_tenant_without_replacing_it(self):
        first, _ = self.registry.register('k1', PRINT_A, new_tenant())
        self.registry.save(first.activate(('control_worker',), T0 + timedelta(days=1)))
        again, created = self.registry.register('k1', PRINT_A, new_tenant())
        self.assertFalse(created)
        self.assertEqual(again.status, TenantStatus.ACTIVE)

    def test_the_same_key_with_other_content_is_a_conflict(self):
        self.registry.register('k1', PRINT_A, new_tenant())
        with self.assertRaises(IdempotencyConflictError):
            self.registry.register('k1', PRINT_B, new_tenant())

    def test_another_key_for_an_existing_tenant_is_refused_unless_it_failed(self):
        first, _ = self.registry.register('k1', PRINT_A, new_tenant())
        with self.assertRaises(TenantAlreadyExistsError):
            self.registry.register('k2', PRINT_A, new_tenant())
        self.registry.save(first.fail('boom'))
        retry, created = self.registry.register('k2', PRINT_A, new_tenant())
        self.assertTrue(created)
        self.assertEqual((retry.status, retry.failure), (TenantStatus.PROVISIONING, None))
        self.assertEqual(self.registry.get('cafe1').status, TenantStatus.PROVISIONING)

    def test_an_old_key_reports_the_current_state_after_a_retry(self):
        first, _ = self.registry.register('k1', PRINT_A, new_tenant())
        self.registry.save(first.fail('boom'))
        self.registry.register('k2', PRINT_A, new_tenant())
        current, created = self.registry.register('k1', PRINT_A, new_tenant())
        self.assertEqual((created, current.status), (False, TenantStatus.PROVISIONING))

    def test_saving_an_unknown_tenant_is_refused(self):
        with self.assertRaises(TenantNotFoundError):
            self.registry.save(new_tenant('ghost'))

    def test_all_tenants_are_listed_by_id(self):
        for index, tenant_id in enumerate(('cafec', 'cafea', 'cafeb')):
            self.registry.register(f'k{index}', PRINT_A, new_tenant(tenant_id))
        self.assertEqual([tenant.tenant_id for tenant in self.registry.list_all()], ['cafea', 'cafeb', 'cafec'])

    def test_the_latest_backup_is_the_one_taken_last(self):
        self.registry.register('k1', PRINT_A, new_tenant())
        self.assertIsNone(self.registry.latest_backup('cafe1'))
        older = BackupRecord('cluster_snapshot', 'smb_os_bk_cafe1_1', T0, 10)
        newer = BackupRecord('cluster_snapshot', 'smb_os_bk_cafe1_2', T0 + timedelta(hours=1), 20)
        self.registry.add_backup('cafe1', newer)
        self.registry.add_backup('cafe1', older)
        self.assertEqual(self.registry.latest_backup('cafe1'), newer)

    def test_a_backup_for_an_unknown_tenant_is_refused(self):
        with self.assertRaises(TenantNotFoundError):
            self.registry.add_backup('ghost', BackupRecord('cluster_snapshot', 'x', T0, 1))

    def test_concurrent_requests_with_one_key_create_exactly_one_tenant(self):
        outcomes, errors = [], []
        barrier = threading.Barrier(8)

        def attempt():
            barrier.wait()
            try:
                outcomes.append(self.registry.register('shared-key', PRINT_A, new_tenant())[1])
            except Exception as error:  # a worker thread must report, not crash silently
                errors.append(error)

        threads = [threading.Thread(target=attempt) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        self.assertEqual(errors, [])
        self.assertEqual(sorted(outcomes), [False] * 7 + [True])
        self.assertEqual(len(self.registry.list_all()), 1)

    def test_all_backups_of_a_tenant_are_listed_oldest_first(self):
        self.registry.register('k1', PRINT_A, new_tenant())
        self.assertEqual(self.registry.list_backups('cafe1'), ())
        records = [BackupRecord(PG_DUMP, f'dump/cafe1/{hour}', T0 + timedelta(hours=hour), 10 + hour) for hour in (3, 1, 2)]
        for record in records:
            self.registry.add_backup('cafe1', record)
        listed = self.registry.list_backups('cafe1')
        self.assertEqual([record.location for record in listed], ['dump/cafe1/1', 'dump/cafe1/2', 'dump/cafe1/3'])
        self.assertEqual(listed[0], records[1])
        self.assertEqual(listed[0].taken_at.utcoffset(), timedelta(0))

    def test_removing_a_backup_removes_only_that_record(self):
        self.registry.register('k1', PRINT_A, new_tenant())
        self.registry.register('k2', PRINT_B, new_tenant('cafe2'))
        for tenant_id in ('cafe1', 'cafe2'):
            for hour in (1, 2):
                self.registry.add_backup(tenant_id, BackupRecord(PG_DUMP, f'dump/{hour}', T0 + timedelta(hours=hour), 1))
        self.registry.remove_backup('cafe1', 'dump/1')
        self.assertEqual([record.location for record in self.registry.list_backups('cafe1')], ['dump/2'])
        self.assertEqual(len(self.registry.list_backups('cafe2')), 2)
        self.registry.remove_backup('cafe1', 'dump/never-existed')  # removing twice, or removing nothing, is not an error
        self.registry.remove_backup('cafe1', 'dump/1')
        self.assertEqual(len(self.registry.list_backups('cafe1')), 1)

    def test_a_restore_check_survives_a_round_trip_and_the_latest_one_wins(self):
        self.registry.register('k1', PRINT_A, new_tenant())
        self.assertIsNone(self.registry.latest_restore_check('cafe1'))
        passed = RestoreCheck('dump/cafe1/1', T0 + timedelta(hours=1), True, (), 3.25)
        failed = RestoreCheck('dump/cafe1/2', T0 + timedelta(hours=2), False, ('table res_partner: 5 rows in the backup, 4 after the restore', 'é'), 1.5)
        self.registry.add_restore_check('cafe1', failed)
        self.registry.add_restore_check('cafe1', passed)
        latest = self.registry.latest_restore_check('cafe1')
        self.assertEqual(latest, failed)
        self.assertEqual(latest.checked_at.utcoffset(), timedelta(0))

    def test_of_two_restore_checks_at_the_same_moment_the_one_added_last_is_the_latest(self):
        self.registry.register('k1', PRINT_A, new_tenant())
        first = RestoreCheck('dump/cafe1/1', T0, True, (), 1.0)
        second = RestoreCheck('dump/cafe1/2', T0, False, ('x',), 1.0)
        self.registry.add_restore_check('cafe1', first)
        self.registry.add_restore_check('cafe1', second)
        self.assertEqual(self.registry.latest_restore_check('cafe1'), second)

    def test_a_restore_check_for_an_unknown_tenant_is_refused(self):
        with self.assertRaises(TenantNotFoundError):
            self.registry.add_restore_check('ghost', RestoreCheck('x', T0, True, (), 1.0))
