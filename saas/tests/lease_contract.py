"""Behaviour every TenantLeasePort must have. The in-memory fake and the PostgreSQL store run the same tests.

A subclass supplies make_store() -> (leases, registry): a lease store that reads tenants from that registry."""

import threading
import time
from datetime import datetime, timedelta, timezone

from saas.domain.lease import Lease, claim
from saas.domain.tenant import Tenant

T0 = datetime(2026, 11, 8, 9, 0, tzinfo=timezone.utc)
TTL = timedelta(seconds=60)


class Boom(Exception):
    pass


def register_active(registry, tenant_id='cafe1'):
    tenant = Tenant.request(tenant_id, 'starter', T0)
    registry.register('key-' + tenant_id, 'fingerprint-' + tenant_id, tenant)
    active = tenant.activate(('control_worker',), T0 + timedelta(days=90))
    registry.save(active)
    return active


def lease(holder='worker-a', epoch=1, expires=T0 + TTL, tenant_id='cafe1', workload='monitor:m1'):
    return Lease(tenant_id, workload, holder, epoch, expires)


class LeaseStoreContract:
    def setUp(self):
        self.leases, self.registry = self.make_store()

    def store(self, new, tenant_id='cafe1', workload='monitor:m1'):
        return self.leases.transact(tenant_id, workload, lambda _tenant, _current: new)

    def test_decide_receives_no_tenant_and_no_lease_for_something_unknown(self):
        seen = []
        self.leases.transact('ghost', 'monitor:m1', lambda tenant, current: seen.append((tenant, current)))
        self.assertEqual(seen, [(None, None)])

    def test_decide_receives_the_tenant_as_it_is_stored(self):
        active = register_active(self.registry)
        seen = []
        self.leases.transact('cafe1', 'monitor:m1', lambda tenant, current: seen.append(tenant))
        self.assertEqual(seen, [active])

    def test_decide_sees_a_status_change_made_after_the_lease_was_stored(self):
        active = register_active(self.registry)
        self.store(lease())
        self.registry.save(active.suspend(T0))
        seen = []
        self.leases.transact('cafe1', 'monitor:m1', lambda tenant, current: seen.append((tenant.status.value, current.holder)))
        self.assertEqual(seen, [('suspended', 'worker-a')])

    def test_the_lease_decide_returns_is_stored_returned_and_listed(self):
        register_active(self.registry)
        returned = self.store(lease(epoch=3))
        self.assertEqual(returned, lease(epoch=3))
        self.assertEqual(self.leases.list_all(), (lease(epoch=3),))

    def test_times_come_back_in_utc(self):
        register_active(self.registry)
        self.store(lease())
        self.assertEqual(self.leases.list_all()[0].expires_at.utcoffset(), timedelta(0))

    def test_the_next_decide_sees_the_stored_lease(self):
        register_active(self.registry)
        self.store(lease(holder='worker-a', epoch=2))
        seen = []
        self.leases.transact('cafe1', 'monitor:m1', lambda tenant, current: seen.append(current))
        self.assertEqual(seen, [lease(holder='worker-a', epoch=2)])

    def test_returning_nothing_stores_nothing(self):
        register_active(self.registry)
        self.assertIsNone(self.store(None))
        self.assertEqual(self.leases.list_all(), ())

    def test_an_error_in_decide_leaves_the_stored_lease_as_it_was_and_reaches_the_caller(self):
        register_active(self.registry)
        self.store(lease(epoch=1))

        def failing(_tenant, _current):
            raise Boom()

        with self.assertRaises(Boom):
            self.leases.transact('cafe1', 'monitor:m1', failing)
        self.assertEqual(self.leases.list_all(), (lease(epoch=1),))

    def test_workloads_and_tenants_are_stored_apart_and_listed_in_order(self):
        register_active(self.registry, 'cafe1')
        register_active(self.registry, 'shop2')
        self.store(lease(tenant_id='shop2', workload='a'), 'shop2', 'a')
        self.store(lease(workload='monitor:m2'), 'cafe1', 'monitor:m2')
        self.store(lease(workload='monitor:m1'), 'cafe1', 'monitor:m1')
        self.assertEqual([(item.tenant_id, item.workload) for item in self.leases.list_all()],
                         [('cafe1', 'monitor:m1'), ('cafe1', 'monitor:m2'), ('shop2', 'a')])

    def test_two_workers_claiming_at_the_same_moment_cannot_both_win(self):
        register_active(self.registry)
        winners, inside, peak, guard = [], [0], [0], threading.Lock()

        def claim_as(holder):
            def decide(tenant, current):
                with guard:
                    inside[0] += 1
                    peak[0] = max(peak[0], inside[0])
                time.sleep(0.02)  # long enough for the other callers to arrive while this one is still deciding
                new = claim(current, tenant_id='cafe1', workload='monitor:m1', holder=holder, now=T0, ttl=TTL)
                with guard:
                    inside[0] -= 1
                return new
            return self.leases.transact('cafe1', 'monitor:m1', decide)

        def run(holder):
            if claim_as(holder) is not None:
                winners.append(holder)

        threads = [threading.Thread(target=run, args=(f'worker-{n}',)) for n in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
        self.assertEqual(peak[0], 1)  # decisions about one lease never overlap
        self.assertEqual(len(winners), 1)
        self.assertEqual(self.leases.list_all()[0].holder, winners[0])
        self.assertEqual(self.leases.list_all()[0].epoch, 1)
