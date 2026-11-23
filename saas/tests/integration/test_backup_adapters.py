"""The database adapter's fingerprint and file archive, the pg_dump backup and the snapshot backup, on the isolated local cluster.

The pg_dump tests need the real pg_dump and pg_restore: they are looked for in the PATH and in .local/smb-os/pg-client, and the
tests are skipped when the tools are not found. Scratch databases only; nothing of a tenant or a template is touched."""

import hashlib
import json
import shutil
import tempfile
import threading
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from saas.application.errors import BackupRestoreError, DatabaseOperationError
from saas.domain.backup import PG_DUMP, SNAPSHOT
from saas.domain.fingerprint import restore_differences
from saas.infrastructure.cluster_snapshot_backup import ClusterSnapshotBackup
from saas.infrastructure.pg_dump_backup import PgDumpBackup
from saas.tests.integration.test_postgres_tenant_database import ScratchDatabaseCase, raw

ROOT = Path(__file__).resolve().parents[3]
TAKEN_AT = datetime(2026, 12, 1, 9, 30, 15, tzinfo=timezone.utc)


def find_tool(name):
    for candidate in (name, f'{name}.exe'):
        found = shutil.which(candidate) or next((str(path) for path in [ROOT / '.local' / 'smb-os' / 'pg-client' / candidate] if path.is_file()), None)
        if found:
            return found
    return None


class TenantCase(ScratchDatabaseCase):
    """A tenant database cloned from the scratch source, with a data table of its own and a file in its file store."""

    def setUp(self):
        super().setUp()
        self.tenant = self.target()
        self.adapter.clone(self.source, self.tenant)
        with raw(self.tenant) as connection:
            connection.execute('CREATE TABLE smb_pack_run (id serial PRIMARY KEY, state text)')
            connection.execute("INSERT INTO smb_pack_run (state) VALUES ('verified'), ('pending')")
            connection.execute('CREATE TABLE ir_config_parameter (key text, value text)')
            connection.execute("INSERT INTO ir_config_parameter VALUES ('agentic_smb.live_effects', '1')")
        (self.filestore / self.tenant / 'cd').mkdir(parents=True, exist_ok=True)
        (self.filestore / self.tenant / 'cd' / 'note.txt').write_bytes(b'hello')


class FingerprintTest(TenantCase):
    def test_it_counts_every_table_and_lists_the_installed_modules_and_the_files(self):
        fingerprint = self.adapter.fingerprint(self.tenant)
        self.assertEqual(fingerprint.table_counts, {'ir_module_module': 3, 'marker': 1, 'smb_pack_run': 2, 'ir_config_parameter': 1})
        self.assertEqual(fingerprint.modules, frozenset({'base', 'sale'}))
        self.assertEqual((fingerprint.file_count, fingerprint.file_bytes), (2, 2048 + 5))

    def test_the_content_of_the_tables_that_hold_tenant_data_is_checksummed_and_the_others_are_not(self):
        fingerprint = self.adapter.fingerprint(self.tenant)
        self.assertEqual(set(fingerprint.checksums), {'ir_module_module', 'smb_pack_run', 'ir_config_parameter'})
        self.assertTrue(all(len(value) == 32 for value in fingerprint.checksums.values()))

    def test_manual_fields_and_models_are_counted_and_custom_tables_are_checksummed(self):
        self.assertIsNone(self.adapter.fingerprint(self.tenant).custom_counts)
        with raw(self.tenant) as connection:
            connection.execute('CREATE TABLE ir_model_fields (state text)')
            connection.execute('CREATE TABLE ir_model (state text)')
            connection.execute('CREATE TABLE x_smb_probe (value text)')
            connection.execute("INSERT INTO ir_model_fields VALUES ('manual'), ('manual'), ('base')")
            connection.execute("INSERT INTO ir_model VALUES ('manual'), ('base')")
            connection.execute("INSERT INTO x_smb_probe VALUES ('one')")
        fingerprint = self.adapter.fingerprint(self.tenant)
        self.assertEqual(fingerprint.custom_counts, {'fields': 2, 'models': 1})
        self.assertIn('x_smb_probe', fingerprint.checksums)

    def test_a_clone_has_the_same_fingerprint_as_its_source(self):
        other = self.target()
        self.adapter.clone(self.tenant, other)
        self.assertEqual(restore_differences(self.adapter.fingerprint(self.tenant), self.adapter.fingerprint(other)), ())

    def test_a_changed_value_with_the_same_row_count_changes_the_checksum_only(self):
        before = self.adapter.fingerprint(self.tenant)
        with raw(self.tenant) as connection:
            connection.execute("UPDATE smb_pack_run SET state = 'failed' WHERE id = 1")
        differences = restore_differences(before, self.adapter.fingerprint(self.tenant))
        self.assertEqual(len(differences), 1)
        self.assertIn('smb_pack_run', differences[0])

    def test_a_new_row_a_new_file_and_a_new_module_are_all_seen(self):
        before = self.adapter.fingerprint(self.tenant)
        with raw(self.tenant) as connection:
            connection.execute("INSERT INTO marker VALUES ('another')")
            connection.execute("UPDATE ir_module_module SET state = 'installed' WHERE name = 'crm'")
        (self.filestore / self.tenant / 'cd' / 'more.txt').write_bytes(b'12345678')
        text = ' | '.join(restore_differences(before, self.adapter.fingerprint(self.tenant)))
        for expected in ('marker', 'crm', 'file store'):
            self.assertIn(expected, text)

    def test_a_database_without_the_module_table_or_a_file_store_still_has_a_fingerprint(self):
        name = self.target()
        self.adapter.create_empty(name)
        fingerprint = self.adapter.fingerprint(name)
        self.assertEqual((fingerprint.table_counts, fingerprint.modules, fingerprint.file_count), ({}, frozenset(), 0))

    def test_an_unsafe_name_never_reaches_sql(self):
        with self.assertRaises(ValueError):
            self.adapter.fingerprint('x"; DROP DATABASE postgres; --')


class ConsistentCopyTest(TenantCase):
    def test_the_fingerprint_belongs_to_the_snapshot_and_not_to_what_happens_afterwards(self):
        with self.adapter.consistent_copy(self.tenant) as copy:
            with raw(self.tenant) as connection:  # a tenant keeps working while the backup runs
                connection.execute("INSERT INTO smb_pack_run (state) VALUES ('arrived during the backup')")
            self.assertEqual(copy.fingerprint.table_counts['smb_pack_run'], 2)
            self.assertTrue(copy.snapshot)
        self.assertEqual(self.adapter.fingerprint(self.tenant).table_counts['smb_pack_run'], 3)

    def test_the_snapshot_can_be_read_by_another_session_while_the_copy_is_open(self):
        with self.adapter.consistent_copy(self.tenant) as copy:
            with raw(self.tenant) as connection:
                connection.execute('BEGIN ISOLATION LEVEL REPEATABLE READ')
                connection.execute(f"SET TRANSACTION SNAPSHOT '{copy.snapshot}'")
                self.assertEqual(connection.execute('SELECT count(*) FROM smb_pack_run').fetchone(), (2,))
                connection.execute('ROLLBACK')


class FilesTest(TenantCase):
    def test_the_file_store_is_packed_and_unpacked_as_the_file_store_of_another_database(self):
        archive = self.filestore / 'files.zip'
        count, size = self.adapter.archive_files(self.tenant, archive)
        self.assertEqual((count, size), (2, 2048 + 5))
        name = self.target()
        self.adapter.create_empty(name)
        self.adapter.unpack_files(name, archive)
        self.assertEqual((self.filestore / name / 'cd' / 'note.txt').read_bytes(), b'hello')
        self.assertEqual((self.filestore / name / 'ab' / 'asset.bin').read_bytes(), b'x' * 2048)

    def test_a_database_without_files_gives_an_empty_archive(self):
        name = self.target()
        self.adapter.create_empty(name)
        archive = self.filestore / 'none.zip'
        self.assertEqual(self.adapter.archive_files(name, archive), (0, 0))
        other = self.target()
        self.adapter.create_empty(other)
        self.adapter.unpack_files(other, archive)
        self.assertEqual(self.adapter.fingerprint(other).file_count, 0)

    def test_unpacking_never_writes_over_an_existing_file_store(self):
        archive = self.filestore / 'files.zip'
        self.adapter.archive_files(self.tenant, archive)
        with self.assertRaises(FileExistsError):
            self.adapter.unpack_files(self.tenant, archive)
        self.assertEqual((self.filestore / self.tenant / 'cd' / 'note.txt').read_bytes(), b'hello')

    def test_an_archive_that_names_a_path_outside_the_file_store_is_refused(self):
        archive = self.filestore / 'evil.zip'
        with zipfile.ZipFile(archive, 'w') as bundle:
            bundle.writestr('../escaped.txt', 'x')
        name = self.target()
        self.adapter.create_empty(name)
        with self.assertRaises(ValueError):
            self.adapter.unpack_files(name, archive)
        self.assertFalse((self.filestore / 'escaped.txt').exists())

    def test_create_empty_refuses_an_existing_database_and_a_name_without_an_allowed_prefix(self):
        with self.assertRaises(ValueError):
            self.adapter.create_empty(self.tenant)
        for bad in ('smb_os_dev', 'smb_os_tpl_x', 'postgres'):
            with self.subTest(name=bad), self.assertRaises(ValueError):
                self.adapter.create_empty(bad)


class PgDumpBackupTest(TenantCase):
    def setUp(self):
        super().setUp()
        pg_dump, pg_restore = find_tool('pg_dump'), find_tool('pg_restore')
        if not (pg_dump and pg_restore):
            self.skipTest('pg_dump and pg_restore were not found')
        self.root = Path(tempfile.mkdtemp(prefix='saas-backups-'))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.backup = PgDumpBackup(self.adapter, root=self.root, pg_dump=pg_dump, pg_restore=pg_restore, host='127.0.0.1', port=54329,
                                   user='smb_os')

    def take(self):
        return self.backup.create('cafe1', self.tenant, TAKEN_AT)

    def folder(self, record):
        return self.root / record.location

    def test_a_backup_is_a_folder_with_a_dump_a_file_archive_and_a_manifest_and_the_record_says_where(self):
        record = self.take()
        self.assertEqual((record.kind, record.location, record.taken_at), (PG_DUMP, 'cafe1/20261201093015', TAKEN_AT))
        self.assertEqual(sorted(path.name for path in self.folder(record).iterdir()), ['database.dump', 'files.zip', 'manifest.json'])
        self.assertEqual(record.size_bytes, sum(path.stat().st_size for path in self.folder(record).iterdir()))

    def test_the_manifest_names_the_checksums_the_tools_and_the_fingerprint(self):
        manifest = json.loads((self.folder(self.take()) / 'manifest.json').read_text(encoding='utf-8'))
        self.assertEqual((manifest['format'], manifest['kind'], manifest['tenant_id'], manifest['source_database']),
                         (1, PG_DUMP, 'cafe1', self.tenant))
        dump = self.root / 'cafe1' / '20261201093015' / 'database.dump'
        self.assertEqual(manifest['dump']['sha256'], hashlib.sha256(dump.read_bytes()).hexdigest())
        self.assertIn('pg_dump', manifest['tools']['pg_dump'])
        self.assertEqual(manifest['fingerprint']['table_counts']['smb_pack_run'], 2)
        self.assertEqual(manifest['fingerprint']['file_count'], 2)

    def test_the_expected_fingerprint_is_the_one_read_from_the_snapshot_the_dump_was_made_from(self):
        record = self.take()
        self.assertEqual(restore_differences(self.backup.expected_fingerprint(record), self.adapter.fingerprint(self.tenant)), ())

    def test_a_restored_database_equals_the_backed_up_one_in_rows_content_modules_and_files(self):
        record = self.take()
        with raw(self.tenant) as connection:  # the tenant changes after the backup: the restore must still give the old state
            connection.execute("INSERT INTO smb_pack_run (state) VALUES ('later')")
        restored = self.target()
        self.backup.restore(record, restored)
        self.assertEqual(restore_differences(self.backup.expected_fingerprint(record), self.adapter.fingerprint(restored)), ())
        with raw(restored) as connection:
            self.assertEqual(connection.execute('SELECT count(*) FROM smb_pack_run').fetchone(), (2,))
        self.assertEqual((self.filestore / restored / 'cd' / 'note.txt').read_bytes(), b'hello')

    def test_a_restore_into_an_existing_database_is_refused_and_leaves_that_database_alone(self):
        record = self.take()
        with self.assertRaises(BackupRestoreError):
            self.backup.restore(record, self.tenant)
        self.assertTrue(self.adapter.exists(self.tenant))
        self.assertEqual(self.adapter.fingerprint(self.tenant).table_counts['smb_pack_run'], 2)

    def test_a_dump_that_no_longer_matches_its_manifest_is_refused_and_nothing_is_created(self):
        record = self.take()
        dump = self.folder(record) / 'database.dump'
        dump.write_bytes(dump.read_bytes() + b'tampered')
        restored = self.target()
        with self.assertRaises(BackupRestoreError):
            self.backup.restore(record, restored)
        self.assertFalse(self.adapter.exists(restored))

    def test_a_file_archive_that_no_longer_matches_its_manifest_is_refused(self):
        record = self.take()
        (self.folder(record) / 'files.zip').write_bytes(b'not the archive')
        restored = self.target()
        with self.assertRaises(BackupRestoreError):
            self.backup.restore(record, restored)
        self.assertFalse(self.adapter.exists(restored))
        self.assertFalse((self.filestore / restored).exists())

    def test_a_dump_that_pg_restore_cannot_read_leaves_neither_a_database_nor_files(self):
        record = self.take()
        folder = self.folder(record)
        garbage = b'this is not a dump'
        (folder / 'database.dump').write_bytes(garbage)
        manifest = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
        manifest['dump'].update(sha256=hashlib.sha256(garbage).hexdigest(), bytes=len(garbage))
        (folder / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
        restored = self.target()
        with self.assertRaises(BackupRestoreError) as raised:
            self.backup.restore(record, restored)
        self.assertIn('pg_restore', str(raised.exception))
        self.assertFalse(self.adapter.exists(restored))
        self.assertFalse((self.filestore / restored).exists())

    def test_a_backup_with_a_missing_or_unreadable_manifest_is_refused(self):
        record = self.take()
        (self.folder(record) / 'manifest.json').write_text('{ not json', encoding='utf-8')
        with self.assertRaises(BackupRestoreError):
            self.backup.expected_fingerprint(record)
        (self.folder(record) / 'manifest.json').unlink()
        with self.assertRaises(BackupRestoreError):
            self.backup.restore(record, self.target())

    def test_a_failed_dump_leaves_no_folder_behind(self):
        with self.assertRaises(DatabaseOperationError):
            self.backup.create('cafe1', 'smb_os_t_does_not_exist', TAKEN_AT)
        self.assertEqual(list(self.root.rglob('*')), [])

    def test_a_second_backup_at_the_same_second_is_refused_and_the_first_stays_intact(self):
        first = self.take()
        with self.assertRaises(BackupRestoreError):
            self.take()
        self.assertTrue((self.folder(first) / 'manifest.json').is_file())

    def test_remove_deletes_the_folder_and_a_second_remove_is_harmless(self):
        record = self.take()
        self.backup.remove(record)
        self.assertFalse(self.folder(record).exists())
        self.backup.remove(record)

    def test_a_location_that_points_outside_the_backup_root_is_never_followed(self):
        outside = self.root.parent / f'outside-{self.suffix}'
        outside.mkdir()
        self.addCleanup(shutil.rmtree, outside, True)
        (outside / 'keep.txt').write_text('keep', encoding='utf-8')
        from saas.domain.backup import BackupRecord
        evil = BackupRecord(PG_DUMP, f'../outside-{self.suffix}', TAKEN_AT, 1)
        with self.assertRaises(BackupRestoreError):
            self.backup.remove(evil)
        with self.assertRaises(BackupRestoreError):
            self.backup.expected_fingerprint(evil)
        self.assertTrue((outside / 'keep.txt').is_file())

    def test_a_backup_of_a_busy_database_still_restores_to_exactly_the_snapshot(self):
        stop, failures = threading.Event(), []

        def write_all_the_time():
            try:
                with raw(self.tenant) as connection:
                    while not stop.is_set():
                        connection.execute("INSERT INTO smb_pack_run (state) VALUES ('busy')")
            except Exception as error:  # reported by the test below
                failures.append(error)

        writer = threading.Thread(target=write_all_the_time)
        writer.start()
        try:
            records = [self.backup.create('cafe1', self.tenant, datetime(2026, 12, 1, 9, 30, second, tzinfo=timezone.utc)) for second in range(3)]
        finally:
            stop.set()
            writer.join(30)
        self.assertEqual(failures, [])
        for record in records:
            restored = self.target()
            self.backup.restore(record, restored)
            self.assertEqual(restore_differences(self.backup.expected_fingerprint(record), self.adapter.fingerprint(restored)), ())


class ClusterSnapshotAdapterTest(TenantCase):
    def setUp(self):
        super().setUp()
        self.backup = ClusterSnapshotBackup(self.adapter)
        self.record = self.backup.create('cafe1', self.tenant, TAKEN_AT)
        self.created.append(self.record.location)

    def test_the_kind_and_the_expected_fingerprint(self):
        self.assertEqual(self.record.kind, SNAPSHOT)
        self.assertEqual(restore_differences(self.backup.expected_fingerprint(self.record), self.adapter.fingerprint(self.tenant)), ())

    def test_a_snapshot_is_restored_by_cloning_it_back_under_a_new_name(self):
        restored = self.target()
        self.backup.restore(self.record, restored)
        self.assertEqual(restore_differences(self.backup.expected_fingerprint(self.record), self.adapter.fingerprint(restored)), ())

    def test_restoring_over_an_existing_database_is_refused(self):
        with self.assertRaises(BackupRestoreError):
            self.backup.restore(self.record, self.tenant)

    def test_remove_drops_the_snapshot_and_a_second_remove_is_harmless(self):
        self.backup.remove(self.record)
        self.assertFalse(self.adapter.exists(self.record.location))
        self.backup.remove(self.record)


if __name__ == '__main__':
    import unittest
    unittest.main()
