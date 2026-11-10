"""Which backups may be destroyed. The newest ones and the ones a pending deletion depends on are never on the list."""

import unittest
from datetime import datetime, timedelta, timezone

from saas.domain.backup import PG_DUMP, SNAPSHOT, BackupRecord
from saas.domain.errors import InvalidRetentionPolicyError
from saas.domain.retention import RetentionPolicy, expired_backups
from saas.domain.tenant import TenantStatus

NOW = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)


def backup(days_ago, kind=PG_DUMP, name=None):
    taken = NOW - timedelta(days=days_ago)
    return BackupRecord(kind, name or f'{kind}-{days_ago}', taken, 100)


def expired(records, policy=RetentionPolicy(), status=TenantStatus.ACTIVE, **times):
    return [record.location for record in expired_backups(records, policy=policy, now=NOW, tenant_status=status, **times)]


class RetentionPolicyTest(unittest.TestCase):
    def test_defaults_are_the_provisional_values_of_the_plan(self):
        policy = RetentionPolicy()
        self.assertEqual((policy.keep_last, policy.keep_days, policy.deleted_tenant_days), (7, 14, 30))

    def test_bad_values_are_refused(self):
        for options in ({'keep_last': 0}, {'keep_last': -1}, {'keep_days': -1}, {'deleted_tenant_days': -1}, {'keep_last': 1.5},
                        {'keep_days': True}):
            with self.subTest(options=options):
                with self.assertRaises(InvalidRetentionPolicyError):
                    RetentionPolicy(**options)


class ExpiredBackupsTest(unittest.TestCase):
    def test_nothing_expires_while_the_records_are_few_and_recent(self):
        self.assertEqual(expired([backup(0), backup(1), backup(13)]), [])

    def test_a_record_older_than_the_window_expires_when_enough_newer_ones_exist(self):
        records = [backup(day) for day in range(0, 7)] + [backup(20, name='old')]
        self.assertEqual(expired(records), ['old'])

    def test_recent_records_survive_even_beyond_the_count(self):
        records = [backup(day / 2) for day in range(0, 12)]  # 12 records, all within 6 days
        self.assertEqual(expired(records, RetentionPolicy(keep_last=3, keep_days=14)), [])

    def test_a_record_exactly_as_old_as_the_window_is_kept(self):
        records = [backup(day) for day in range(0, 7)] + [backup(14, name='edge'), backup(15, name='over')]
        self.assertEqual(expired(records), ['over'])

    def test_the_newest_record_of_a_kind_is_never_expired_however_old(self):
        self.assertEqual(expired([backup(400, name='only')]), [])
        self.assertEqual(expired([backup(400, name='a'), backup(500, name='b')], RetentionPolicy(keep_last=1)), ['b'])

    def test_the_newest_records_are_kept_by_count_even_when_they_are_old(self):
        self.assertEqual(expired([backup(400, name='a'), backup(500, name='b')]), [])  # keep_last is 7

    def test_each_kind_is_counted_on_its_own(self):
        records = [backup(100, kind=SNAPSHOT, name='snap')] + [backup(day) for day in range(0, 8)]
        self.assertEqual(expired(records), [])  # the lone snapshot is the newest of its kind, the 8th dump is still recent

    def test_a_suspended_tenant_keeps_every_backup_taken_since_it_was_suspended(self):
        records = [backup(day) for day in range(0, 7)] + [backup(20, name='since'), backup(40, name='before')]
        self.assertEqual(expired(records, status=TenantStatus.SUSPENDED, suspended_at=NOW - timedelta(days=25)), ['before'])

    def test_a_deleted_tenant_keeps_everything_until_the_grace_period_is_over(self):
        records = [backup(50), backup(60)]
        self.assertEqual(expired(records, status=TenantStatus.DELETED, deleted_at=NOW - timedelta(days=29)), [])

    def test_a_deleted_tenant_loses_everything_when_the_grace_period_is_over(self):
        records = [backup(50, name='a'), backup(60, name='b'), backup(5, kind=SNAPSHOT, name='c')]
        self.assertEqual(sorted(expired(records, status=TenantStatus.DELETED, deleted_at=NOW - timedelta(days=30))), ['a', 'b', 'c'])

    def test_a_deleted_tenant_without_a_deletion_time_loses_nothing(self):
        self.assertEqual(expired([backup(900)], status=TenantStatus.DELETED, deleted_at=None), [])

    def test_the_grace_period_comes_from_the_policy(self):
        records = [backup(5, name='a')]
        policy = RetentionPolicy(deleted_tenant_days=3)
        self.assertEqual(expired(records, policy, status=TenantStatus.DELETED, deleted_at=NOW - timedelta(days=4)), ['a'])

    def test_the_answer_is_ordered_from_the_oldest(self):
        records = [backup(day) for day in range(0, 7)] + [backup(30, name='b'), backup(20, name='a'), backup(40, name='c')]
        self.assertEqual(expired(records), ['c', 'b', 'a'])


if __name__ == '__main__':
    unittest.main()
