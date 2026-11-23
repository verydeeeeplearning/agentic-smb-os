"""PostgreSQL adapter for TenantDatabasePort: clone, drop, inspect and describe tenant databases together with their file stores.

A database name is checked before it reaches SQL or the file system. Only names that start with one of the allowed
prefixes can be created or dropped, so a mistake elsewhere can never reach `smb_os_dev` or a template."""

import contextlib
import os
import re
import shutil
import stat
import zipfile
from collections.abc import Sequence
from pathlib import Path

import psycopg
from psycopg import sql

from saas.application.dtos import ConsistentCopy
from saas.domain.fingerprint import CHECKSUM_TABLE_PATTERNS, DataFingerprint, matches
from saas.infrastructure.postgres_errors import translate_database_errors, translated_errors

_NAME = re.compile(r'[a-z][a-z0-9_]{0,62}')


def _checked(name: str) -> str:
    if not _NAME.fullmatch(name):
        raise ValueError(f'unsafe database name: {name!r}')
    return name


@translate_database_errors
class PostgresTenantDatabase:
    def __init__(self, *, filestore_root: Path, allowed_prefixes: Sequence[str] = ('smb_os_t_', 'smb_os_bk_'),
                 host: str = '127.0.0.1', port: int = 54329, user: str = 'smb_os'):
        self._filestore_root = Path(filestore_root)
        self._prefixes = tuple(allowed_prefixes)
        self._user = user
        self._connection = dict(host=host, port=port, user=user, connect_timeout=5, autocommit=True)

    def _connect(self, database: str = 'postgres'):
        return psycopg.connect(dbname=database, **self._connection)

    def _owned(self, name: str) -> str:
        """A name this adapter may create or drop."""
        if not _checked(name).startswith(self._prefixes):
            raise ValueError(f'{name!r} does not start with an allowed prefix {self._prefixes}')
        return name

    def _filestore(self, name: str) -> Path:
        path = (self._filestore_root / _checked(name)).resolve()
        if path.parent != self._filestore_root.resolve():
            raise ValueError(f'file store path escapes its root: {path}')
        return path

    def exists(self, database: str) -> bool:
        with self._connect() as connection:
            return connection.execute('SELECT 1 FROM pg_database WHERE datname = %s', [_checked(database)]).fetchone() is not None

    def clone(self, source: str, database: str, *, disconnect_source: bool = False) -> None:
        _checked(source)
        self._owned(database)
        if self.exists(database):
            raise ValueError(f'database {database} already exists')
        if not self.exists(source):
            raise ValueError(f'source database {source} does not exist')
        if disconnect_source:
            self._copy_without_sessions(source, database)
        else:
            self._create_from(source, database)
        try:
            self._copy_filestore(source, database)
        except BaseException:
            self.drop(database)  # a clone is either complete (database and files) or absent
            raise

    def _create_from(self, source: str, database: str) -> None:
        statement = sql.SQL("CREATE DATABASE {} OWNER {} ENCODING 'UTF8' TEMPLATE {}").format(
            sql.Identifier(database), sql.Identifier(self._user), sql.Identifier(source))
        with self._connect() as connection:
            connection.execute(statement)

    def _copy_without_sessions(self, source: str, database: str) -> None:
        """PostgreSQL copies a database only when nobody else is connected to it."""
        with self._connect() as connection:
            connection.execute(sql.SQL('ALTER DATABASE {} WITH ALLOW_CONNECTIONS false').format(sql.Identifier(source)))
            try:
                connection.execute('SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s AND pid <> pg_backend_pid()',
                                   [source])
                self._create_from(source, database)
            finally:
                connection.execute(sql.SQL('ALTER DATABASE {} WITH ALLOW_CONNECTIONS true').format(sql.Identifier(source)))

    def _copy_filestore(self, source: str, database: str) -> None:
        origin = self._filestore(source)
        if origin.is_dir():
            shutil.copytree(origin, self._filestore(database))

    def drop(self, database: str) -> None:
        self._owned(database)
        with self._connect() as connection:
            connection.execute(sql.SQL('DROP DATABASE IF EXISTS {} WITH (FORCE)').format(sql.Identifier(database)))
        store = self._filestore(database)
        if store.exists():
            failures = []
            shutil.rmtree(store, onexc=lambda function, path, error: self._retry_writable(function, path, failures))
            if failures:
                raise RuntimeError(f'{len(failures)} files of {database} could not be removed from the file store')

    @staticmethod
    def _retry_writable(function, path: str, failures: list) -> None:
        """Odoo stores attachments as read-only files, which Windows refuses to delete until the flag is cleared."""
        try:
            os.chmod(path, stat.S_IWRITE)
            function(path)
        except OSError:
            failures.append(path)

    def installed_modules(self, database: str) -> frozenset[str]:
        with self._connect(_checked(database)) as connection:
            rows = connection.execute("SELECT name FROM ir_module_module WHERE state = 'installed'").fetchall()
        return frozenset(row[0] for row in rows)

    def size_bytes(self, database: str) -> int:
        with self._connect() as connection:
            database_size = connection.execute('SELECT pg_database_size(%s)', [_checked(database)]).fetchone()[0]
        store = self._filestore(database)
        files = sum(path.stat().st_size for path in store.rglob('*') if path.is_file()) if store.is_dir() else 0
        return int(database_size) + files

    def create_empty(self, database: str) -> None:
        self._owned(database)
        if self.exists(database):
            raise ValueError(f'database {database} already exists')
        with self._connect() as connection:
            connection.execute(sql.SQL("CREATE DATABASE {} OWNER {} ENCODING 'UTF8' TEMPLATE template0").format(
                sql.Identifier(database), sql.Identifier(self._user)))

    def archive_files(self, database: str, archive: Path) -> tuple[int, int]:
        store, count, size = self._filestore(database), 0, 0
        with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as bundle:
            paths = sorted(path for path in store.rglob('*') if path.is_file()) if store.is_dir() else []
            for path in paths:
                name = path.relative_to(store).as_posix()
                try:
                    bundle.write(path, name)
                except FileNotFoundError:
                    continue  # Odoo removes unused attachments while a live tenant is being backed up: what is not there is not archived
                count, size = count + 1, size + bundle.getinfo(name).file_size
        return count, size

    def unpack_files(self, database: str, archive: Path) -> None:
        self._owned(database)
        store = self._filestore(database)
        if store.exists():
            raise FileExistsError(f'the file store of {database} already exists')
        with zipfile.ZipFile(archive) as bundle:
            for name in bundle.namelist():
                if not (store / name).resolve().is_relative_to(store):
                    raise ValueError(f'the archive entry {name!r} leaves the file store')
            store.mkdir(parents=True)
            try:
                bundle.extractall(store)
            except BaseException:
                shutil.rmtree(store, ignore_errors=True)
                raise

    def fingerprint(self, database: str) -> DataFingerprint:
        name = _checked(database)
        with translated_errors('PostgresTenantDatabase.fingerprint'), psycopg.connect(dbname=name, **{**self._connection, 'autocommit': False}) as connection:
            connection.isolation_level, connection.read_only = psycopg.IsolationLevel.REPEATABLE_READ, True
            return self._describe(connection, name)

    @contextlib.contextmanager
    def consistent_copy(self, database: str):
        name = _checked(database)
        with translated_errors('PostgresTenantDatabase.consistent_copy'):
            connection = psycopg.connect(dbname=name, **{**self._connection, 'autocommit': False})
            try:
                connection.isolation_level, connection.read_only = psycopg.IsolationLevel.REPEATABLE_READ, True
                snapshot = connection.execute('SELECT pg_export_snapshot()').fetchone()[0]  # the first statement fixes the view
                copy = ConsistentCopy(snapshot, self._describe(connection, name))
            except BaseException:
                connection.close()
                raise
        try:
            yield copy
        finally:
            connection.close()  # ends the transaction, and with it the exported snapshot

    def _describe(self, connection, name: str) -> DataFingerprint:
        tables = [row[0] for row in connection.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename")]
        counts, checksums = {}, {}
        for table in tables:
            identifier = sql.Identifier(table)
            counts[table] = connection.execute(sql.SQL('SELECT count(*) FROM {}').format(identifier)).fetchone()[0]
            if matches(table, CHECKSUM_TABLE_PATTERNS):  # the text of a row, in the order of the text, so the physical order does not matter
                checksums[table] = connection.execute(sql.SQL("SELECT md5(coalesce(string_agg(t::text, E'\\n' ORDER BY t::text), '')) FROM {} AS t").format(
                    identifier)).fetchone()[0]
        modules = frozenset(row[0] for row in connection.execute("SELECT name FROM ir_module_module WHERE state = 'installed'")) \
            if 'ir_module_module' in counts else frozenset()
        custom_counts = None
        if {'ir_model_fields', 'ir_model'} <= counts.keys():
            manual_fields, manual_models = connection.execute("""
                SELECT (SELECT count(*) FROM ir_model_fields WHERE state = 'manual'),
                       (SELECT count(*) FROM ir_model WHERE state = 'manual')
            """).fetchone()
            custom_counts = {'fields': manual_fields, 'models': manual_models}
        store = self._filestore(name)
        files = [path for path in store.rglob('*') if path.is_file()] if store.is_dir() else []
        return DataFingerprint(table_counts=counts, checksums=checksums, modules=modules, file_count=len(files),
                               file_bytes=sum(path.stat().st_size for path in files), custom_counts=custom_counts)
