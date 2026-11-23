import json
import shutil
import subprocess
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from saas.infrastructure.cli import main
from saas.infrastructure.composition import module_versions_checker


@unittest.skipUnless(shutil.which('git'), 'Git is needed for committed revisions')
class GitModuleChangesTest(unittest.TestCase):
    def test_cli_requires_a_new_version_and_migration_without_opening_a_database(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)

            def git(*args):
                return subprocess.run(['git', *args], cwd=root, check=True, capture_output=True, text=True).stdout.strip()

            git('init')
            git('config', 'user.name', 'Store OS verification')
            git('config', 'user.email', 'store-os@example.invalid')
            addon = root / 'custom_addons' / 'agentic_smb_example'
            models = addon / 'models'
            models.mkdir(parents=True)
            manifest = addon / '__manifest__.py'
            manifest.write_text("{'version': '20.0.1.0.0'}", encoding='utf-8')
            model = models / 'operator.py'
            model.write_text("MODEL = 'smb.operator'\nclass Operator(models.Model):\n    _name = MODEL\n    note = fields.Char()\n",
                             encoding='utf-8')
            git('add', '.')
            git('commit', '-m', 'First version')
            base = git('rev-parse', 'HEAD')
            git('mv', 'custom_addons/agentic_smb_example/models/operator.py',
                'custom_addons/agentic_smb_example/models/record.py')
            moved = models / 'record.py'
            moved.write_text(moved.read_text(encoding='utf-8').replace('fields.Char()', 'fields.Integer()'), encoding='utf-8')
            git('add', '.')
            git('commit', '-m', 'Change a stored field')

            def run_check():
                def fail_if_connected(_settings):
                    raise AssertionError('The version check opened the control plane.')

                output = StringIO()
                with patch('saas.infrastructure.cli.module_versions_checker', lambda: module_versions_checker(root)), redirect_stdout(output):
                    status = main(['module-versions-check', '--base', base], plane_factory=fail_if_connected)
                return status, json.loads(output.getvalue())

            status, report = run_check()
            self.assertEqual(status, 4)
            self.assertEqual({row['code'] for row in report['violations']}, {'version_not_raised', 'migration_missing'})
            manifest.write_text("{'version': '20.0.1.1.0'}", encoding='utf-8')
            migration = addon / 'migrations' / '1.1.0'
            migration.mkdir(parents=True)
            (migration / 'post-data.py').write_text('def migrate(cr, version):\n    pass\n', encoding='utf-8')
            git('add', '.')
            git('commit', '-m', 'Record the migration version')
            status, report = run_check()
            self.assertEqual(status, 0)
            self.assertTrue(report['passed'])

            migrated = git('rev-parse', 'HEAD')
            manifest.write_text("{'version': '20.0.1.2.0'}", encoding='utf-8')
            git('add', '.')
            git('commit', '-m', 'Release a later version')
            status, report = run_check()
            self.assertEqual(status, 0)
            self.assertTrue(report['passed'])

            base = migrated
            moved.write_text(moved.read_text(encoding='utf-8').replace('fields.Integer()', 'fields.Float()'), encoding='utf-8')
            git('add', '.')
            git('commit', '-m', 'Change storage after the migration')
            status, report = run_check()
            self.assertEqual(status, 4)
            self.assertEqual({row['code'] for row in report['violations']}, {'migration_missing'})
