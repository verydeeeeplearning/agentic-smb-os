"""Tenant identity, the lifecycle table, the deletion guard and service roles. No ports, no I/O."""

import unittest
from datetime import datetime, timedelta, timezone

from saas.domain.backup import BackupRecord
from saas.domain.errors import InvalidCellError, InvalidServiceRoleError, InvalidTenantIdError, InvalidTenantStateError
from saas.domain.service_role import ServiceRole
from saas.domain.tenant import Tenant, TenantStatus

T0 = datetime(2026, 11, 8, 9, 0, tzinfo=timezone.utc)
LATER = T0 + timedelta(hours=1)
EXPIRY = T0 + timedelta(days=90)


def provisioning():
    return Tenant.request('cafe1', 'starter', T0)


def active():
    return provisioning().activate(('control_worker',), EXPIRY)


def suspended():
    return active().suspend(T0 + timedelta(minutes=10))


class TenantIdentityTest(unittest.TestCase):
    def test_valid_ids_become_a_database_name(self):
        for tenant_id in ('cafe1', 'abc', 'a' + '0' * 23):
            with self.subTest(tenant_id=tenant_id):
                tenant = Tenant.request(tenant_id, 'starter', T0)
                self.assertEqual(tenant.database_name, 'smb_os_t_' + tenant_id)
                self.assertLessEqual(len(tenant.database_name), 63)

    def test_ids_that_are_unsafe_for_a_database_name_or_a_sub_domain_are_refused(self):
        for bad in ('', 'ab', 'Cafe', '1cafe', 'ca_fe', 'ca-fe', 'a' * 25, 'cafe 1', 'x";drop', 'café'):
            with self.subTest(tenant_id=bad):
                with self.assertRaises(InvalidTenantIdError):
                    Tenant.request(bad, 'starter', T0)

    def test_a_new_tenant_is_provisioning_with_nothing_attached(self):
        tenant = provisioning()
        self.assertEqual((tenant.status, tenant.plan_name, tenant.created_at), (TenantStatus.PROVISIONING, 'starter', T0))
        self.assertEqual((tenant.locked_modules, tenant.service_roles, tenant.keys_expire_at, tenant.suspended_at, tenant.failure),
                         (frozenset(), (), None, None, None))


class TenantCellTest(unittest.TestCase):
    def test_a_tenant_is_in_the_shared_cell_unless_it_is_made_in_another(self):
        self.assertEqual(provisioning().cell, 'shared')
        self.assertEqual(Tenant.request('cafe1', 'starter', T0, cell='cafe1cell').cell, 'cafe1cell')
        self.assertEqual(Tenant.request_package('cafe1', 1, T0, cell='cafe1cell').cell, 'cafe1cell')
        self.assertEqual(Tenant.request_package('cafe1', 1, T0).cell, 'shared')

    def test_a_cell_that_is_no_cell_name_is_refused(self):
        for cell in ('Cafe1', 'c', '', 'cell_1', None):
            with self.subTest(cell=cell), self.assertRaises(InvalidCellError):
                Tenant.request('cafe1', 'starter', T0, cell=cell)

    def test_the_cell_stays_with_the_tenant_through_every_change(self):
        tenant = Tenant.request('cafe1', 'starter', T0, cell='cafe1cell').activate(('control_worker',), EXPIRY)
        for changed in (tenant.suspend(LATER), tenant.with_keys(EXPIRY + timedelta(days=1)), tenant.with_plan('growth', frozenset({'crm'}))):
            self.assertEqual(changed.cell, 'cafe1cell')


class TenantLifecycleTest(unittest.TestCase):
    def test_the_full_path_through_the_lifecycle(self):
        tenant = active()
        self.assertEqual((tenant.status, tenant.service_roles, tenant.keys_expire_at),
                         (TenantStatus.ACTIVE, ('control_worker',), EXPIRY))
        tenant = tenant.suspend(LATER)
        self.assertEqual((tenant.status, tenant.suspended_at), (TenantStatus.SUSPENDED, LATER))
        tenant = tenant.resume()
        self.assertEqual((tenant.status, tenant.suspended_at), (TenantStatus.ACTIVE, None))
        tenant = tenant.suspend(LATER).begin_delete()
        self.assertEqual(tenant.status, TenantStatus.DELETING)
        tenant = tenant.mark_deleted(LATER + timedelta(minutes=5))
        self.assertEqual((tenant.status, tenant.deleted_at), (TenantStatus.DELETED, LATER + timedelta(minutes=5)))

    def test_a_tenant_that_is_not_deleted_has_no_deletion_time(self):
        for tenant in (provisioning(), active(), suspended(), suspended().begin_delete()):
            self.assertIsNone(tenant.deleted_at)

    def test_every_transition_outside_the_table_is_refused(self):
        steps = {
            'activate': lambda t: t.activate((), EXPIRY),
            'fail': lambda t: t.fail('x'),
            'restart': lambda t: t.restart(),
            'suspend': lambda t: t.suspend(LATER),
            'resume': lambda t: t.resume(),
            'begin_delete': lambda t: t.begin_delete(),
            'mark_deleted': lambda t: t.mark_deleted(LATER),
        }
        allowed = {
            TenantStatus.PROVISIONING: {'activate', 'fail'},
            TenantStatus.ACTIVE: {'suspend'},
            TenantStatus.SUSPENDED: {'resume', 'begin_delete'},
            TenantStatus.FAILED: {'restart'},
            TenantStatus.DELETING: {'mark_deleted', 'begin_delete'},
            TenantStatus.DELETED: set(),
        }
        starting = {
            TenantStatus.PROVISIONING: provisioning(),
            TenantStatus.ACTIVE: active(),
            TenantStatus.SUSPENDED: suspended(),
            TenantStatus.FAILED: provisioning().fail('boom'),
            TenantStatus.DELETING: suspended().begin_delete(),
            TenantStatus.DELETED: suspended().begin_delete().mark_deleted(LATER),
        }
        for status, tenant in starting.items():
            for name, step in steps.items():
                with self.subTest(status=status.value, step=name):
                    if name in allowed[status]:
                        step(tenant)
                    else:
                        with self.assertRaises(InvalidTenantStateError):
                            step(tenant)

    def test_a_tenant_cannot_be_deleted_straight_from_active(self):
        with self.assertRaises(InvalidTenantStateError):
            active().begin_delete()

    def test_fail_keeps_a_short_reason_and_restart_clears_it(self):
        failed = provisioning().fail('x' * 1000)
        self.assertEqual(failed.status, TenantStatus.FAILED)
        self.assertLessEqual(len(failed.failure), 300)
        restarted = failed.restart()
        self.assertEqual((restarted.status, restarted.failure), (TenantStatus.PROVISIONING, None))

    def test_plan_and_key_changes_are_only_for_active_tenants(self):
        changed = active().with_plan('growth', frozenset({'crm'}))
        self.assertEqual((changed.status, changed.plan_name, changed.locked_modules), (TenantStatus.ACTIVE, 'growth', frozenset({'crm'})))
        rotated = active().with_keys(EXPIRY + timedelta(days=1))
        self.assertEqual(rotated.keys_expire_at, EXPIRY + timedelta(days=1))
        for tenant in (provisioning(), suspended(), provisioning().fail('x')):
            with self.subTest(status=tenant.status.value):
                with self.assertRaises(InvalidTenantStateError):
                    tenant.with_plan('growth', frozenset())
                with self.assertRaises(InvalidTenantStateError):
                    tenant.with_keys(EXPIRY)


class DeletionGuardTest(unittest.TestCase):
    def backup(self, taken_at):
        return BackupRecord(kind='cluster_snapshot', location='smb_os_bk_cafe1_x', taken_at=taken_at, size_bytes=1)

    def test_a_backup_taken_after_the_suspension_is_enough(self):
        tenant = suspended()
        self.assertTrue(tenant.allows_deletion_with(self.backup(tenant.suspended_at)))
        self.assertTrue(tenant.allows_deletion_with(self.backup(tenant.suspended_at + timedelta(seconds=1))))

    def test_no_backup_or_an_older_backup_is_not_enough(self):
        tenant = suspended()
        self.assertFalse(tenant.allows_deletion_with(None))
        self.assertFalse(tenant.allows_deletion_with(self.backup(tenant.suspended_at - timedelta(seconds=1))))

    def test_a_tenant_that_is_not_suspended_never_qualifies(self):
        self.assertFalse(active().allows_deletion_with(self.backup(LATER)))


class BackupRecordTest(unittest.TestCase):
    def test_a_backup_needs_a_kind_a_location_and_a_size(self):
        with self.assertRaises(ValueError):
            BackupRecord(kind='', location='x', taken_at=T0, size_bytes=1)
        with self.assertRaises(ValueError):
            BackupRecord(kind='cluster_snapshot', location='', taken_at=T0, size_bytes=1)
        with self.assertRaises(ValueError):
            BackupRecord(kind='cluster_snapshot', location='x', taken_at=T0, size_bytes=-1)


class ServiceRoleTest(unittest.TestCase):
    def test_a_role_has_a_login_derived_from_its_name(self):
        role = ServiceRole('control_worker', ('agentic_smb.group_smb_worker',), 'smb_control')
        self.assertEqual((role.login, role.required_module), ('svc_control_worker', None))

    def test_administrator_groups_are_never_allowed(self):
        for group in ('base.group_system', 'base.group_erp_manager'):
            with self.subTest(group=group):
                with self.assertRaises(InvalidServiceRoleError):
                    ServiceRole('control_worker', ('agentic_smb.group_smb_worker', group), 'smb_control')

    def test_malformed_roles_are_refused(self):
        for args in (('', ('a.b',), 's'), ('Bad Name', ('a.b',), 's'), ('ok_name', (), 's'), ('ok_name', ('nogroup',), 's'),
                     ('ok_name', ('a.b',), '')):
            with self.subTest(args=args):
                with self.assertRaises(InvalidServiceRoleError):
                    ServiceRole(*args)


def package_tenant(revision=1):
    return Tenant.request_package('cafe1', revision, T0).activate(('control_worker',), EXPIRY)


class PackageTenantTest(unittest.TestCase):
    def test_a_package_tenant_carries_its_revision_under_the_plan_name_kept_for_packages(self):
        tenant = Tenant.request_package('cafe1', 1, T0)
        self.assertEqual((tenant.plan_name, tenant.package_revision, tenant.status, tenant.database_name),
                         ('package', 1, TenantStatus.PROVISIONING, 'smb_os_t_cafe1'))
        self.assertIsNone(provisioning().package_revision)
        with self.assertRaises(InvalidTenantIdError):
            Tenant.request_package('Bad Id', 1, T0)

    def test_a_new_revision_replaces_the_number_and_the_locked_modules(self):
        changed = package_tenant().with_package(2, frozenset({'crm'}))
        self.assertEqual((changed.package_revision, changed.locked_modules, changed.plan_name, changed.status),
                         (2, frozenset({'crm'}), 'package', TenantStatus.ACTIVE))
        self.assertEqual(changed.with_package(2, frozenset()).locked_modules, frozenset())  # the same revision again is a repeat

    def test_a_revision_never_goes_back_and_only_an_active_package_tenant_takes_one(self):
        for tenant, revision in ((package_tenant(2), 1), (Tenant.request_package('cafe1', 1, T0), 2), (active(), 1),
                                 (package_tenant().suspend(LATER), 2)):
            with self.subTest(status=tenant.status.value, plan=tenant.plan_name, revision=revision):
                with self.assertRaises(InvalidTenantStateError):
                    tenant.with_package(revision, frozenset())

    def test_roles_can_be_added_to_an_active_tenant_only(self):
        self.assertEqual(package_tenant().with_service_roles(('control_worker', 'crm_worker')).service_roles, ('control_worker', 'crm_worker'))
        with self.assertRaises(InvalidTenantStateError):
            package_tenant().suspend(LATER).with_service_roles(('control_worker',))

    def test_a_package_tenant_does_not_move_to_a_plan(self):
        with self.assertRaises(InvalidTenantStateError):
            package_tenant().with_plan('growth', frozenset())


if __name__ == '__main__':
    unittest.main()
