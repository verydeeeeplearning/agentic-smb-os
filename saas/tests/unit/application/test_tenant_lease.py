"""Leases and worker assignment. Fake ports only.

A lease decides which worker serves a tenant. These tests pin the cases that would let two workers act for one tenant,
or let a worker keep acting for a tenant that was taken out of service."""

import unittest
from datetime import timedelta

from saas.application.dtos import (AcquireLeaseRequest, AssignWorkerRequest, ProvisionTenantRequest, ReleaseLeaseRequest,
                                   RenewLeaseRequest, TenantRequest)
from saas.application.errors import LeaseUnavailableError, MissingSecretError, TenantNotFoundError
from saas.domain.errors import InvalidLeaseError, InvalidServiceRoleError, InvalidTenantStateError, LeaseLostError
from saas.tests.fakes import T0, World
from saas.tests.wiring import (GATEWAY_URL, acquire_lease, assign_worker, provision_tenant, release_lease, renew_lease,
                               resume_tenant, suspend_tenant)

WORKLOAD = 'monitor:m1'


def active_world():
    w = World()
    provision_tenant(w).execute(ProvisionTenantRequest('req-1', 'cafe1', 'starter'))
    return w


def acquire(w, holder='worker-a', ttl=60, tenant='cafe1', workload=WORKLOAD):
    return acquire_lease(w).execute(AcquireLeaseRequest(tenant, workload, holder, ttl))


class AcquireTest(unittest.TestCase):
    def test_the_first_worker_gets_epoch_1_until_now_plus_the_ttl(self):
        w = active_world()
        grant = acquire(w)
        self.assertEqual((grant.tenant_id, grant.workload, grant.holder, grant.epoch, grant.expires_at),
                         ('cafe1', WORKLOAD, 'worker-a', 1, T0 + timedelta(seconds=60)))

    def test_a_second_worker_is_refused_while_the_lease_is_active(self):
        w = active_world()
        acquire(w, 'worker-a')
        with self.assertRaises(LeaseUnavailableError):
            acquire(w, 'worker-b')

    def test_another_workload_of_the_same_tenant_is_independent(self):
        w = active_world()
        acquire(w, 'worker-a', workload='monitor:m1')
        self.assertEqual(acquire(w, 'worker-b', workload='monitor:m2').epoch, 1)

    def test_after_the_expiry_another_worker_takes_over_with_a_higher_epoch(self):
        w = active_world()
        acquire(w, 'worker-a')
        w.clock.advance(seconds=60)
        self.assertEqual((acquire(w, 'worker-b').holder, acquire(w, 'worker-b').epoch), ('worker-b', 2))

    def test_the_holder_acquiring_again_keeps_its_epoch(self):
        w = active_world()
        acquire(w, 'worker-a')
        w.clock.advance(seconds=30)
        self.assertEqual(acquire(w, 'worker-a').epoch, 1)

    def test_only_an_active_tenant_can_be_served(self):
        w = active_world()
        suspend_tenant(w).execute(TenantRequest('cafe1'))
        with self.assertRaises(InvalidTenantStateError):
            acquire(w)
        self.assertEqual(w.leases.list_all(), ())

    def test_an_unknown_tenant_is_refused(self):
        with self.assertRaises(TenantNotFoundError):
            acquire(active_world(), tenant='ghost')

    def test_bad_names_and_lifetimes_are_refused_before_anything_is_stored(self):
        w = active_world()
        for kwargs in ({'workload': 'Monitor 1'}, {'holder': ''}, {'ttl': 4}, {'ttl': 601}, {'ttl': 60.5}):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(InvalidLeaseError):
                    acquire(w, **kwargs)
        self.assertEqual(w.leases.list_all(), ())


class RenewTest(unittest.TestCase):
    def renew(self, w, holder='worker-a', epoch=1, ttl=60):
        return renew_lease(w).execute(RenewLeaseRequest('cafe1', WORKLOAD, holder, epoch, ttl))

    def test_the_holder_extends_the_lease_from_now(self):
        w = active_world()
        acquire(w)
        w.clock.advance(seconds=40)
        self.assertEqual(self.renew(w).expires_at, T0 + timedelta(seconds=100))

    def test_a_lease_that_has_expired_cannot_be_renewed_even_if_nobody_took_it(self):
        w = active_world()
        acquire(w)
        w.clock.advance(seconds=60)
        with self.assertRaises(LeaseLostError):
            self.renew(w)

    def test_a_worker_that_was_replaced_cannot_renew(self):
        w = active_world()
        acquire(w, 'worker-a')
        w.clock.advance(seconds=61)
        acquire(w, 'worker-b')
        with self.assertRaises(LeaseLostError):
            self.renew(w, 'worker-a', 1)
        self.assertEqual(self.renew(w, 'worker-b', 2).epoch, 2)

    def test_a_wrong_epoch_or_holder_cannot_renew(self):
        w = active_world()
        acquire(w, 'worker-a')
        for holder, epoch in (('worker-a', 2), ('worker-b', 1)):
            with self.subTest(holder=holder, epoch=epoch):
                with self.assertRaises(LeaseLostError):
                    self.renew(w, holder, epoch)

    def test_suspending_the_tenant_stops_the_renewal_before_the_lease_expires(self):
        w = active_world()
        acquire(w)
        suspend_tenant(w).execute(TenantRequest('cafe1'))
        with self.assertRaises(LeaseLostError):
            self.renew(w)

    def test_a_lease_nobody_holds_cannot_be_renewed(self):
        with self.assertRaises(LeaseLostError):
            self.renew(active_world())

    def test_a_tenant_that_does_not_exist_cannot_be_served(self):
        with self.assertRaises(LeaseLostError):
            renew_lease(active_world()).execute(RenewLeaseRequest('ghost', WORKLOAD, 'worker-a', 1, 60))

    def test_a_resumed_tenant_does_not_revive_a_lease_that_expired_while_it_was_suspended(self):
        w = active_world()
        acquire(w)
        suspend_tenant(w).execute(TenantRequest('cafe1'))
        w.clock.advance(seconds=120)
        resume_tenant(w).execute(TenantRequest('cafe1'))
        with self.assertRaises(LeaseLostError):
            self.renew(w)


class ReleaseTest(unittest.TestCase):
    def release(self, w, holder='worker-a', epoch=1):
        return release_lease(w).execute(ReleaseLeaseRequest('cafe1', WORKLOAD, holder, epoch))

    def test_a_released_lease_can_be_taken_at_once_with_a_higher_epoch(self):
        w = active_world()
        acquire(w, 'worker-a')
        self.release(w)
        self.assertEqual(acquire(w, 'worker-b').epoch, 2)

    def test_releasing_a_lease_one_does_not_hold_changes_nothing(self):
        w = active_world()
        acquire(w, 'worker-a')
        self.release(w, 'worker-b', 1)
        self.release(w, 'worker-a', 9)
        with self.assertRaises(LeaseUnavailableError):
            acquire(w, 'worker-b')

    def test_releasing_works_even_after_the_tenant_was_suspended(self):
        w = active_world()
        acquire(w)
        suspend_tenant(w).execute(TenantRequest('cafe1'))
        self.release(w)  # no error: a worker that stops must be able to say so
        self.assertFalse(w.leases.list_all()[0].is_active(w.clock.now()))


class AssignWorkerTest(unittest.TestCase):
    def assign(self, w, holder='worker-a', roles=('control_worker',), tenant='cafe1'):
        return assign_worker(w).execute(AssignWorkerRequest(tenant, WORKLOAD, holder, 60, roles))

    def test_a_worker_receives_its_lease_the_tenant_address_its_keys_and_its_private_connections(self):
        w = active_world()
        got = self.assign(w)
        self.assertEqual((got.lease.epoch, got.odoo_url, got.gateway_url), (1, 'http://cafe1.localhost:8069', GATEWAY_URL))
        self.assertEqual(got.service_keys['control_worker'].reveal(), w.secrets.get('cafe1', 'service/control_worker').reveal())
        self.assertEqual(got.runtime_dsn.reveal(), w.secrets.get('cafe1', 'runtime_dsn').reveal())
        self.assertEqual(got.gateway_token.reveal(), w.secrets.get('cafe1', 'gateway_token').reveal())

    def test_a_worker_receives_only_the_keys_of_the_roles_it_asked_for(self):
        w = active_world()
        self.assertEqual(tuple(self.assign(w, roles=('control_worker',)).service_keys), ('control_worker',))

    def test_a_role_the_tenant_was_not_given_is_refused_and_no_lease_is_kept(self):
        w = active_world()
        with self.assertRaises(InvalidServiceRoleError):
            self.assign(w, roles=('crm_worker',))  # a starter tenant has no crm
        self.assertEqual(acquire(w, 'worker-b').epoch, 2)  # the failed assignment released its lease at once

    def test_a_missing_secret_stops_the_assignment_and_frees_the_lease(self):
        w = active_world()
        w.secrets.values.pop(('cafe1', 'gateway_token'))
        with self.assertRaises(MissingSecretError):
            self.assign(w)
        self.assertEqual(acquire(w, 'worker-b').epoch, 2)

    def test_a_second_worker_gets_no_assignment_and_reads_no_secret(self):
        w = active_world()
        self.assign(w, 'worker-a')
        reads = []
        original = w.secrets.get
        w.secrets.get = lambda tenant_id, name: reads.append(name) or original(tenant_id, name)
        with self.assertRaises(LeaseUnavailableError):
            self.assign(w, 'worker-b')
        self.assertEqual(reads, [])

    def test_the_printed_form_of_an_assignment_shows_no_secret(self):
        w = active_world()
        text = repr(self.assign(w))
        for secret in [w.secrets.get('cafe1', name).reveal() for name in w.secrets.names('cafe1')]:
            self.assertNotIn(secret, text)

    def test_a_suspended_tenant_gets_no_assignment(self):
        w = active_world()
        suspend_tenant(w).execute(TenantRequest('cafe1'))
        with self.assertRaises(InvalidTenantStateError):
            self.assign(w)


if __name__ == '__main__':
    unittest.main()
