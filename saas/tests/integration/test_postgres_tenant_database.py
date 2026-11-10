"""PostgresTenantDatabase and ClusterSnapshotBackup on the isolated local cluster, with small scratch databases.

The scratch source stands in for a template: it has the table the adapter reads (ir_module_module), one data table
and a file store folder. Skipped when PostgreSQL is not running."""

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg import errors

from saas.application.errors import DatabaseOperationError
from saas.infrastructure.cluster_snapshot_backup import ClusterSnapshotBackup
from saas.infrastructure.postgres_tenant_database import PostgresTenantDatabase

CONNECTION = dict(host='127.0.0.1', port=54329, user='smb_os')


def raw(database='postgres'):
    return psycopg.connect(dbname=database, autocommit=True, connect_timeout=5, **CONNECTION)


class ScratchDatabaseCase(unittest.TestCase):
    """Creates a scratch source database and a temporary file store for each test. Holds no tests itself."""

    @classmethod
    def setUpClass(cls):
        try:
            raw().close()
        except psycopg.OperationalError as error:
            raise unittest.SkipTest(f'local PostgreSQL is not available: {error}')

    def setUp(self):
        self.suffix = uuid4().hex[:8]
        self.filestore = Path(tempfile.mkdtemp(prefix='saas-filestore-'))
        self.addCleanup(self._remove_folder, self.filestore)
        self.adapter = PostgresTenantDatabase(filestore_root=self.filestore)
        self.source = f'smb_os_tpl_ut{self.suffix}'
        self.created = [self.source]
        self.addCleanup(self._drop_all)
        with raw() as admin:
            admin.execute(f'CREATE DATABASE "{self.source}" OWNER smb_os ENCODING \'UTF8\' TEMPLATE template0')
        with raw(self.source) as connection:
            connection.execute('CREATE TABLE ir_module_module (name text, state text)')
            connection.execute("INSERT INTO ir_module_module VALUES ('base', 'installed'), ('sale', 'installed'), ('crm', 'uninstalled')")
            connection.execute('CREATE TABLE marker (note text)')
            connection.execute("INSERT INTO marker VALUES ('kept')")
        (self.filestore / self.source / 'ab').mkdir(parents=True)
        (self.filestore / self.source / 'ab' / 'asset.bin').write_bytes(b'x' * 2048)

    @staticmethod
    def _remove_folder(path):
        import shutil
        shutil.rmtree(path, ignore_errors=True)

    def _drop_all(self):
        with raw() as admin:
            for name in self.created:
                admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')

    def target(self, prefix='smb_os_t_'):
        name = f'{prefix}ut{uuid4().hex[:8]}'
        self.created.append(name)
        return name

class PostgresTenantDatabaseTest(ScratchDatabaseCase):
    def test_a_clone_has_the_data_the_modules_and_the_file_store_of_its_source(self):
        name = self.target()
        self.adapter.clone(self.source, name)
        self.assertTrue(self.adapter.exists(name))
        self.assertEqual(self.adapter.installed_modules(name), frozenset({'base', 'sale'}))
        with raw(name) as connection:
            self.assertEqual(connection.execute('SELECT note FROM marker').fetchone(), ('kept',))
        self.assertEqual((self.filestore / name / 'ab' / 'asset.bin').read_bytes(), b'x' * 2048)

    def test_the_clone_is_independent_of_its_source(self):
        name = self.target()
        self.adapter.clone(self.source, name)
        with raw(name) as connection:
            connection.execute("INSERT INTO marker VALUES ('only in clone')")
        with raw(self.source) as connection:
            self.assertEqual(connection.execute('SELECT count(*) FROM marker').fetchone(), (1,))

    def test_size_counts_the_database_and_the_files(self):
        name = self.target()
        self.adapter.clone(self.source, name)
        self.assertGreater(self.adapter.size_bytes(name), 2048)

    def test_only_names_with_an_allowed_prefix_can_be_created_or_dropped(self):
        for bad in ('smb_os_dev', 'smb_os_tpl_x', 'postgres', 'smb_os_test'):
            with self.subTest(name=bad):
                with self.assertRaises(ValueError):
                    self.adapter.clone(self.source, bad)
                with self.assertRaises(ValueError):
                    self.adapter.drop(bad)
        self.assertTrue(self.adapter.exists(self.source))

    def test_unsafe_names_never_reach_sql_or_the_file_system(self):
        for bad in ('x"; DROP DATABASE postgres; --', 'Upper', '', 'a' * 64, '../escape', 'smb_os_t_../x'):
            with self.subTest(name=bad):
                with self.assertRaises(ValueError):
                    self.adapter.clone(self.source, bad)
                with self.assertRaises(ValueError):
                    self.adapter.drop(bad)
                with self.assertRaises(ValueError):
                    self.adapter.exists(bad)

    def test_an_existing_target_is_refused_and_left_alone(self):
        name = self.target()
        self.adapter.clone(self.source, name)
        with self.assertRaises(ValueError):
            self.adapter.clone(self.source, name)
        self.assertTrue(self.adapter.exists(name))

    def test_a_missing_source_is_refused(self):
        with self.assertRaises(ValueError):
            self.adapter.clone('smb_os_tpl_missing_' + self.suffix, self.target())

    def test_a_clone_whose_file_store_cannot_be_copied_leaves_nothing_behind(self):
        name = self.target()
        (self.filestore / name).mkdir()  # copytree refuses an existing folder
        with self.assertRaises(FileExistsError):
            self.adapter.clone(self.source, name)
        self.assertFalse(self.adapter.exists(name))
        self.assertFalse((self.filestore / name).exists())

    def test_drop_removes_the_database_and_its_files_and_a_second_drop_is_harmless(self):
        name = self.target()
        self.adapter.clone(self.source, name)
        self.adapter.drop(name)
        self.assertFalse(self.adapter.exists(name))
        self.assertFalse((self.filestore / name).exists())
        self.adapter.drop(name)

    def test_drop_ends_sessions_that_are_still_open(self):
        name = self.target()
        self.adapter.clone(self.source, name)
        with raw(name):
            self.adapter.drop(name)
        self.assertFalse(self.adapter.exists(name))

    def test_a_source_with_open_sessions_is_copied_only_when_asked_to_disconnect_them(self):
        with raw(self.source):
            with self.assertRaises(DatabaseOperationError) as raised:
                self.adapter.clone(self.source, self.target())
            self.assertIsInstance(raised.exception.__cause__, errors.ObjectInUse)
            name = self.target()
            self.adapter.clone(self.source, name, disconnect_source=True)
        self.assertTrue(self.adapter.exists(name))
        with raw(self.source) as connection:  # connections are allowed again afterwards
            self.assertEqual(connection.execute('SELECT count(*) FROM marker').fetchone(), (1,))


class ClusterSnapshotBackupTest(ScratchDatabaseCase):
    def test_a_snapshot_can_be_restored_into_a_tenant_database(self):
        tenant = self.target()
        self.adapter.clone(self.source, tenant)
        with raw(tenant) as connection:
            connection.execute("INSERT INTO marker VALUES ('written after provisioning')")
        taken_at = datetime(2026, 11, 8, 12, 30, 5, tzinfo=timezone.utc)
        record = ClusterSnapshotBackup(self.adapter).create('cafe1', tenant, taken_at)
        self.created.append(record.location)
        self.assertEqual((record.kind, record.location, record.taken_at), ('cluster_snapshot', 'smb_os_bk_cafe1_20261108123005', taken_at))
        self.assertGreater(record.size_bytes, 2048)
        restored = self.target()
        self.adapter.clone(record.location, restored)  # a snapshot is a database: restoring it is cloning it back
        with raw(restored) as connection:
            notes = sorted(row[0] for row in connection.execute('SELECT note FROM marker'))
        self.assertEqual(notes, ['kept', 'written after provisioning'])
        self.assertEqual((self.filestore / restored / 'ab' / 'asset.bin').read_bytes(), b'x' * 2048)

    def test_a_snapshot_is_taken_even_while_the_tenant_database_has_open_sessions(self):
        tenant = self.target()
        self.adapter.clone(self.source, tenant)
        with raw(tenant):
            record = ClusterSnapshotBackup(self.adapter).create('cafe1', tenant, datetime(2026, 11, 8, 12, 31, tzinfo=timezone.utc))
            self.created.append(record.location)
        self.assertTrue(self.adapter.exists(record.location))


if __name__ == '__main__':
    unittest.main()
