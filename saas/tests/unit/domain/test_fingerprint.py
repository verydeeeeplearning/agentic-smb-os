"""What a restored database must equal, and what an upgrade must not lose. No ports, no I/O."""

import json
import unittest
from dataclasses import replace

from saas.domain.fingerprint import (CHECKSUM_TABLE_PATTERNS, DATA_TABLE_PATTERNS, DataFingerprint, loss_differences, matches,
                                     restore_differences)


def fingerprint(counts=None, checksums=None, modules=('base', 'agentic_smb'), file_count=3, file_bytes=300):
    return DataFingerprint(table_counts=dict(counts if counts is not None else {'res_partner': 5, 'smb_pack_run': 2, 'ir_ui_view': 900}),
                           checksums=dict(checksums if checksums is not None else {'res_partner': 'aa', 'smb_pack_run': 'bb'}),
                           modules=frozenset(modules), file_count=file_count, file_bytes=file_bytes)


class MatchesTest(unittest.TestCase):
    def test_a_trailing_percent_means_a_prefix_and_anything_else_is_exact(self):
        self.assertTrue(matches('smb_pack_run', ['smb_%']))
        self.assertTrue(matches('res_partner', ['res_partner']))
        self.assertFalse(matches('res_partner_bank', ['res_partner']))
        self.assertFalse(matches('smb', ['smb_%']))
        self.assertFalse(matches('ir_ui_view', DATA_TABLE_PATTERNS))
        self.assertTrue(matches('smb_pack_effect', CHECKSUM_TABLE_PATTERNS))
        self.assertFalse(matches('smb_pack_effect', ['smb']))

    def test_custom_tables_count_as_business_data_and_are_checksummed(self):
        self.assertTrue(matches('x_smb_probe', DATA_TABLE_PATTERNS))
        self.assertTrue(matches('x_smb_probe', CHECKSUM_TABLE_PATTERNS))


class RestoreDifferencesTest(unittest.TestCase):
    def test_equal_fingerprints_have_no_difference_whatever_the_order(self):
        reordered = fingerprint(counts={'ir_ui_view': 900, 'smb_pack_run': 2, 'res_partner': 5})
        self.assertEqual(restore_differences(fingerprint(), reordered), ())

    def test_a_missing_extra_or_changed_table_is_named(self):
        for label, actual, expected_text in (
            ('fewer rows', fingerprint(counts={'res_partner': 4, 'smb_pack_run': 2, 'ir_ui_view': 900}), 'res_partner'),
            ('more rows', fingerprint(counts={'res_partner': 5, 'smb_pack_run': 3, 'ir_ui_view': 900}), 'smb_pack_run'),
            ('missing table', fingerprint(counts={'res_partner': 5, 'ir_ui_view': 900}), 'smb_pack_run'),
            ('extra table', fingerprint(counts={'res_partner': 5, 'smb_pack_run': 2, 'ir_ui_view': 900, 'extra_table': 1}), 'extra_table'),
        ):
            with self.subTest(label):
                differences = restore_differences(fingerprint(), actual)
                self.assertEqual(len(differences), 1)
                self.assertIn(expected_text, differences[0])

    def test_equal_counts_with_changed_content_are_still_a_difference(self):
        differences = restore_differences(fingerprint(), fingerprint(checksums={'res_partner': 'aa', 'smb_pack_run': 'XX'}))
        self.assertEqual(len(differences), 1)
        self.assertIn('smb_pack_run', differences[0])

    def test_modules_and_files_are_compared(self):
        self.assertIn('agentic_smb', restore_differences(fingerprint(), fingerprint(modules=('base',)))[0])
        self.assertIn('crm', restore_differences(fingerprint(), fingerprint(modules=('base', 'agentic_smb', 'crm')))[0])
        self.assertIn('file', restore_differences(fingerprint(), fingerprint(file_count=2))[0])
        self.assertIn('file', restore_differences(fingerprint(), fingerprint(file_bytes=301))[0])

    def test_every_difference_is_reported_not_only_the_first(self):
        actual = fingerprint(counts={'res_partner': 1, 'smb_pack_run': 1, 'ir_ui_view': 1}, modules=('base',), file_count=0)
        self.assertGreaterEqual(len(restore_differences(fingerprint(), actual)), 5)

    def test_a_fingerprint_survives_json(self):
        original = fingerprint()
        again = DataFingerprint.from_dict(json.loads(json.dumps(original.to_dict())))
        self.assertEqual(restore_differences(original, again), ())
        self.assertEqual(original.to_dict()['modules'], ['agentic_smb', 'base'])

    def test_manual_definition_counts_are_serialized_and_compared(self):
        original = replace(fingerprint(), custom_counts={'fields': 6, 'models': 1})
        restored = DataFingerprint.from_dict(json.loads(json.dumps(original.to_dict())))
        self.assertEqual(restored, original)
        changed = replace(original, custom_counts={'fields': 7, 'models': 1})
        self.assertEqual(restore_differences(original, changed), ('custom fields: 6 in the backup, 7 after the restore',))

    def test_a_legacy_backup_without_manual_counts_or_custom_checksums_can_be_restored(self):
        current = replace(fingerprint(counts={'x_smb_probe': 3}, checksums={'x_smb_probe': 'aa'}),
                          custom_counts={'fields': 6, 'models': 1})
        payload = current.to_dict()
        del payload['custom_counts']
        del payload['checksums']['x_smb_probe']
        legacy = DataFingerprint.from_dict(payload)
        self.assertIsNone(legacy.custom_counts)
        self.assertEqual(restore_differences(legacy, current), ())
        self.assertEqual(restore_differences(current, replace(current, custom_counts=None)), ())
        self.assertIn('x_smb_probe', restore_differences(current, replace(current, checksums={'x_smb_probe': 'changed'}))[0])


class LossDifferencesTest(unittest.TestCase):
    def test_growth_new_tables_and_new_modules_are_not_a_loss(self):
        after = fingerprint(counts={'res_partner': 9, 'smb_pack_run': 2, 'ir_ui_view': 950, 'smb_new_table': 0}, modules=('base', 'agentic_smb', 'x'))
        self.assertEqual(loss_differences(fingerprint(), after), ())

    def test_fewer_rows_in_a_data_table_is_a_loss(self):
        after = fingerprint(counts={'res_partner': 5, 'smb_pack_run': 1, 'ir_ui_view': 900})
        differences = loss_differences(fingerprint(), after)
        self.assertEqual(len(differences), 1)
        self.assertIn('smb_pack_run', differences[0])

    def test_a_data_table_that_vanished_is_a_loss(self):
        differences = loss_differences(fingerprint(), fingerprint(counts={'smb_pack_run': 2, 'ir_ui_view': 900}))
        self.assertEqual(len(differences), 1)
        self.assertIn('res_partner', differences[0])

    def test_tables_an_upgrade_rewrites_by_design_are_not_checked(self):
        after = fingerprint(counts={'res_partner': 5, 'smb_pack_run': 2})  # ir_ui_view is gone
        self.assertEqual(loss_differences(fingerprint(), after), ())
        after = fingerprint(counts={'res_partner': 5, 'smb_pack_run': 2, 'ir_ui_view': 3})
        self.assertEqual(loss_differences(fingerprint(), after), ())

    def test_a_module_that_is_no_longer_installed_is_a_loss(self):
        differences = loss_differences(fingerprint(), fingerprint(modules=('base',)))
        self.assertEqual(len(differences), 1)
        self.assertIn('agentic_smb', differences[0])

    def test_files_are_not_compared(self):
        self.assertEqual(loss_differences(fingerprint(), fingerprint(file_count=0, file_bytes=0)), ())

    def test_the_patterns_can_be_replaced(self):
        after = fingerprint(counts={'res_partner': 1, 'smb_pack_run': 2, 'ir_ui_view': 900})
        self.assertEqual(loss_differences(fingerprint(), after, patterns=['smb_%']), ())

    def test_custom_table_loss_but_not_a_new_table(self):
        table = fingerprint(counts={'x_smb_probe': 3})
        smaller = fingerprint(counts={'x_smb_probe': 2})
        empty = fingerprint(counts={})
        self.assertEqual(loss_differences(table, smaller), ('table x_smb_probe lost rows: 3 before, 2 after',))
        self.assertEqual(loss_differences(table, empty), ('table x_smb_probe vanished (3 rows before)',))
        self.assertEqual(loss_differences(empty, table), ())

    def test_reduced_manual_counts_are_loss_when_both_sides_record_them(self):
        before = replace(fingerprint(), custom_counts={'fields': 6, 'models': 2})
        after = replace(before, custom_counts={'fields': 5, 'models': 1})
        self.assertEqual(loss_differences(before, after), ('custom fields lost: 6 before, 5 after', 'custom models lost: 2 before, 1 after'))
        self.assertEqual(loss_differences(after, before), ())
        legacy = replace(before, custom_counts=None)
        self.assertEqual(loss_differences(before, legacy), ())
        self.assertEqual(loss_differences(legacy, after), ())


if __name__ == '__main__':
    unittest.main()
