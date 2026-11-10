"""The Odoo runner builds the update command and reports a failed update without running Odoo."""

import unittest
from pathlib import Path
from unittest import mock

from saas.application.errors import OdooCommandError
from saas.infrastructure.odoo_runner import SubprocessOdooRunner


class UpgradeCommandTest(unittest.TestCase):
    def runner(self, tmp):
        return SubprocessOdooRunner(root=Path('C:/odoo'), python=Path('python.exe'), config=Path('odoo.conf'), log_dir=Path(tmp), port=8070)

    def test_the_update_command_names_the_database_the_modules_and_stops_after_the_run(self):
        with mock.patch('subprocess.run', return_value=mock.Mock(returncode=0)) as run:
            self.runner('.').upgrade_modules('smb_os_t_cafe1', ['agentic_smb', 'agentic_smb_replenishment'])
        command = run.call_args.args[0]
        self.assertEqual(command[command.index('-u') + 1], 'agentic_smb,agentic_smb_replenishment')
        self.assertEqual(command[command.index('-d') + 1], 'smb_os_t_cafe1')
        self.assertEqual(command[command.index('--db-filter') + 1], '^smb_os_t_cafe1$')
        self.assertIn('--stop-after-init', command)
        self.assertNotIn('-i', command)

    def test_a_failed_update_is_an_odoo_command_error_that_names_the_log(self):
        with mock.patch('subprocess.run', return_value=mock.Mock(returncode=1)):
            with self.assertRaises(OdooCommandError) as raised:
                self.runner('.').upgrade_modules('smb_os_t_cafe1', ['agentic_smb'])
        self.assertIn('smb_os_t_cafe1-upgrade.log', str(raised.exception))


if __name__ == '__main__':
    unittest.main()
