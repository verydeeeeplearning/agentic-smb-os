"""Lease rules: one holder at a time, expiry, takeover with a higher epoch, strict renewal. No clock, no database."""

import unittest
from datetime import datetime, timedelta, timezone

from saas.domain.errors import InvalidLeaseError, LeaseLostError
from saas.domain.lease import Lease, claim, release, renew, valid_holder, valid_ttl, valid_workload

T0 = datetime(2026, 11, 8, 9, 0, tzinfo=timezone.utc)
TTL = timedelta(seconds=60)


def lease(holder='worker-a', epoch=1, expires=T0 + TTL):
    return Lease('cafe1', 'monitor:m1', holder, epoch, expires)


class ClaimTest(unittest.TestCase):
    def test_the_first_claim_gets_epoch_1_and_expires_after_the_ttl(self):
        got = claim(None, tenant_id='cafe1', workload='monitor:m1', holder='worker-a', now=T0, ttl=TTL)
        self.assertEqual(got, lease())

    def test_the_holder_claiming_again_keeps_its_epoch_and_extends_the_expiry(self):
        later = T0 + timedelta(seconds=30)
        got = claim(lease(), tenant_id='cafe1', workload='monitor:m1', holder='worker-a', now=later, ttl=TTL)
        self.assertEqual((got.epoch, got.expires_at), (1, later + TTL))

    def test_another_holder_cannot_take_an_active_lease(self):
        self.assertIsNone(claim(lease(), tenant_id='cafe1', workload='monitor:m1', holder='worker-b', now=T0 + timedelta(seconds=59), ttl=TTL))

    def test_an_expired_lease_goes_to_the_next_claimant_with_a_higher_epoch(self):
        got = claim(lease(epoch=4), tenant_id='cafe1', workload='monitor:m1', holder='worker-b', now=T0 + TTL, ttl=TTL)
        self.assertEqual((got.holder, got.epoch), ('worker-b', 5))

    def test_a_holder_whose_lease_expired_starts_a_new_epoch_because_it_may_have_been_replaced(self):
        got = claim(lease(epoch=4), tenant_id='cafe1', workload='monitor:m1', holder='worker-a', now=T0 + TTL, ttl=TTL)
        self.assertEqual((got.holder, got.epoch), ('worker-a', 5))


class RenewTest(unittest.TestCase):
    def test_the_holder_extends_an_active_lease_and_keeps_the_epoch(self):
        got = renew(lease(epoch=3), holder='worker-a', epoch=3, now=T0 + timedelta(seconds=30), ttl=TTL)
        self.assertEqual((got.epoch, got.expires_at), (3, T0 + timedelta(seconds=90)))

    def test_every_way_of_not_owning_the_lease_is_lost(self):
        cases = {
            'no lease': (None, 'worker-a', 1, T0),
            'expired': (lease(), 'worker-a', 1, T0 + TTL),
            'other holder': (lease(), 'worker-b', 1, T0),
            'old epoch': (lease(epoch=2), 'worker-a', 1, T0),
        }
        for name, (current, holder, epoch, now) in cases.items():
            with self.subTest(name):
                with self.assertRaises(LeaseLostError):
                    renew(current, holder=holder, epoch=epoch, now=now, ttl=TTL)


class LeaseValueTest(unittest.TestCase):
    def test_active_and_held_by(self):
        current = lease(epoch=2)
        self.assertTrue(current.is_active(T0))
        self.assertFalse(current.is_active(T0 + TTL))
        self.assertTrue(current.is_held_by('worker-a', 2, T0))
        self.assertFalse(current.is_held_by('worker-a', 1, T0))
        self.assertFalse(current.is_held_by('worker-b', 2, T0))
        self.assertFalse(current.is_held_by('worker-a', 2, T0 + TTL))


class ValidationTest(unittest.TestCase):
    def test_ttl_must_be_between_5_and_600_seconds(self):
        self.assertEqual(valid_ttl(5), timedelta(seconds=5))
        self.assertEqual(valid_ttl(600), timedelta(seconds=600))
        for bad in (0, 4, 601, -1, 1.5, '60', True):
            with self.subTest(ttl=bad):
                with self.assertRaises(InvalidLeaseError):
                    valid_ttl(bad)

    def test_workload_names_are_short_lowercase_words_with_colons_dots_and_dashes(self):
        for good in ('monitor:12345678-1234-5678-1234-567812345678', 'studio:7', 'a', 'i7.operations'):
            with self.subTest(name=good):
                self.assertEqual(valid_workload(good), good)
        for bad in ('', 'Monitor', 'a b', 'x;drop', '1abc', 'a' * 101, 'ünï'):
            with self.subTest(name=bad):
                with self.assertRaises(InvalidLeaseError):
                    valid_workload(bad)


class ReleaseTest(unittest.TestCase):
    def test_releasing_a_held_lease_expires_it_now_and_keeps_the_epoch(self):
        got = release(lease(epoch=3), holder='worker-a', epoch=3, now=T0 + timedelta(seconds=10))
        self.assertEqual((got.holder, got.epoch, got.expires_at), ('worker-a', 3, T0 + timedelta(seconds=10)))
        self.assertFalse(got.is_active(T0 + timedelta(seconds=10)))

    def test_the_next_claim_after_a_release_is_a_takeover_with_a_higher_epoch(self):
        released = release(lease(epoch=3), holder='worker-a', epoch=3, now=T0 + timedelta(seconds=10))
        got = claim(released, tenant_id='cafe1', workload='monitor:m1', holder='worker-b', now=T0 + timedelta(seconds=10), ttl=TTL)
        self.assertEqual((got.holder, got.epoch), ('worker-b', 4))

    def test_releasing_a_lease_one_does_not_hold_changes_nothing(self):
        for current, holder, epoch in ((None, 'worker-a', 1), (lease(), 'worker-b', 1), (lease(epoch=2), 'worker-a', 1)):
            with self.subTest(holder=holder, epoch=epoch):
                self.assertIsNone(release(current, holder=holder, epoch=epoch, now=T0))

    def test_an_expired_lease_needs_no_release(self):
        self.assertIsNone(release(lease(), holder='worker-a', epoch=1, now=T0 + TTL))


class HolderNameTest(unittest.TestCase):
    def test_a_holder_is_a_short_printable_name(self):
        self.assertEqual(valid_holder('worker-a@host1:4242'), 'worker-a@host1:4242')

    def test_empty_long_or_odd_names_are_refused(self):
        for name in ('', ' ', 'a b', 'x' * 101, 'tab' + chr(9) + 'name', 'line' + chr(10) + 'break', None, 7):
            with self.subTest(name=name):
                with self.assertRaises(InvalidLeaseError):
                    valid_holder(name)


if __name__ == '__main__':
    unittest.main()
