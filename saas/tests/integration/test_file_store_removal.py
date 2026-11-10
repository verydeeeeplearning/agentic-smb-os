"""Odoo writes attachments as read-only files; dropping a tenant must still remove its whole file store (Windows)."""

import os
import shutil
import stat
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

import psycopg

from saas.infrastructure.postgres_tenant_database import PostgresTenantDatabase


class ReadOnlyFileStoreTest(unittest.TestCase):
    def test_read_only_files_are_removed_with_the_database(self):
        try:
            psycopg.connect(dbname='postgres', host='127.0.0.1', port=54329, user='smb_os', connect_timeout=5).close()
        except psycopg.OperationalError as error:
            self.skipTest(f'local PostgreSQL is not available: {error}')
        root = Path(tempfile.mkdtemp(prefix='saas-filestore-'))
        self.addCleanup(shutil.rmtree, root, True)
        name = 'smb_os_t_ro' + uuid4().hex[:8]
        folder = root / name / 'ab'
        folder.mkdir(parents=True)
        for index in range(3):
            attachment = folder / f'attachment{index}'
            attachment.write_bytes(b'data')
            os.chmod(attachment, stat.S_IREAD)  # what Odoo does
        PostgresTenantDatabase(filestore_root=root).drop(name)
        self.assertFalse((root / name).exists())


if __name__ == '__main__':
    unittest.main()
