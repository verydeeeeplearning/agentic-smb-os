"""OdooShellTenantAdmin without starting Odoo: how the process is called and what is kept out of messages."""

import ast
import json
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from saas.application.errors import OdooCommandError
from saas.domain.package import SETUP_STEPS
from saas.domain.secret import Secret
from saas.infrastructure.odoo_shell_admin import MARKER, SCRIPTS, OdooShellTenantAdmin
from saas.tests.fakes import ROLES

PASSWORD = Secret('ADMIN-PASSWORD-VALUE')
KST = timezone(timedelta(hours=9))


def completed(stdout='', returncode=0):
    return subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout)


class OdooShellTenantAdminUnitTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.logs = Path(folder.name)
        self.admin = OdooShellTenantAdmin(root=Path('C:/odoo'), python=Path('C:/py/python.exe'), config=Path('C:/odoo.conf'),
                                          log_dir=self.logs, timeout=5)

    def keys_output(self, **keys):
        return completed(MARKER + json.dumps({'keys': keys}) + '\n')

    def test_the_payload_travels_on_standard_input_and_never_on_the_command_line(self):
        output = self.keys_output(control_worker='KEY-A', crm_worker='KEY-B')
        with mock.patch('subprocess.run', return_value=output) as run:
            keys = self.admin.initialize('smb_os_t_cafe1', PASSWORD, ROLES, datetime(2027, 2, 6, 18, 0, tzinfo=KST))
        command, options = run.call_args.args[0], run.call_args.kwargs
        self.assertNotIn('ADMIN-PASSWORD-VALUE', ' '.join(command))
        self.assertIn('ADMIN-PASSWORD-VALUE', options['input'])
        self.assertEqual(command[2:4], ['shell', '-c'])
        self.assertIn('--no-http', command)
        self.assertEqual(options['timeout'], 5)
        self.assertEqual(keys, {'control_worker': Secret('KEY-A'), 'crm_worker': Secret('KEY-B')})
        self.assertNotIn('KEY-A', repr(keys))

    def test_the_expiry_is_sent_as_utc_text(self):
        with mock.patch('subprocess.run', return_value=self.keys_output(control_worker='K', crm_worker='K2')) as run:
            self.admin.issue_service_keys('smb_os_t_cafe1', ROLES, datetime(2027, 2, 6, 18, 0, tzinfo=KST))
        self.assertIn('2027-02-06 09:00:00', run.call_args.kwargs['input'])

    def test_the_script_source_follows_the_payload_in_one_piece(self):
        with mock.patch('subprocess.run', return_value=self.keys_output(control_worker='K', crm_worker='K2')) as run:
            self.admin.issue_service_keys('smb_os_t_cafe1', ROLES, datetime(2027, 1, 1, tzinfo=timezone.utc))
        source = run.call_args.kwargs['input']
        compile(source, '<test>', 'exec')  # the concatenated text is valid Python
        self.assertTrue(source.startswith('PAYLOAD = '))
        self.assertIn('def issue_keys', source)

    def test_a_failure_message_never_repeats_what_the_process_printed(self):
        output = completed('stdout holds KEY-SHOULD-NOT-LEAK\n', returncode=1)
        with mock.patch('subprocess.run', return_value=output):
            with self.assertRaises(OdooCommandError) as raised:
                self.admin.issue_service_keys('smb_os_t_cafe1', ROLES, datetime(2027, 1, 1, tzinfo=timezone.utc))
        self.assertNotIn('KEY-SHOULD-NOT-LEAK', str(raised.exception))
        self.assertIn('stderr.log', str(raised.exception))

    def test_a_run_without_a_result_line_is_a_failure_even_with_exit_code_0(self):
        with mock.patch('subprocess.run', return_value=completed('no marker here\n')):
            with self.assertRaises(OdooCommandError):
                self.admin.set_modules_locked('smb_os_t_cafe1', ['sale'], True)

    def test_a_timeout_becomes_a_command_error(self):
        with mock.patch('subprocess.run', side_effect=subprocess.TimeoutExpired('odoo', 5)):
            with self.assertRaises(OdooCommandError) as raised:
                self.admin.set_modules_locked('smb_os_t_cafe1', ['sale'], True)
        self.assertIn('timed out', str(raised.exception))

    def test_keys_that_do_not_match_the_roles_are_refused(self):
        with mock.patch('subprocess.run', return_value=self.keys_output(control_worker='KEY-A')):
            with self.assertRaises(OdooCommandError):
                self.admin.issue_service_keys('smb_os_t_cafe1', ROLES, datetime(2027, 1, 1, tzinfo=timezone.utc))

    def test_nothing_runs_when_there_is_nothing_to_change(self):
        with mock.patch('subprocess.run') as run:
            self.admin.set_service_accounts_active('smb_os_t_cafe1', [], False)
            self.admin.set_modules_locked('smb_os_t_cafe1', [], True)
        run.assert_not_called()

    def test_the_tool_pack_list_is_sent_sorted_and_an_empty_list_still_runs_because_it_switches_every_pack_off(self):
        with mock.patch('subprocess.run', return_value=completed(MARKER + '{}\n')) as run:
            self.admin.set_tool_packs('smb_os_t_cafe1', ['sales.settlement', 'inventory.replenishment'])
            sent = run.call_args.kwargs['input']
            self.admin.set_tool_packs('smb_os_t_cafe1', [])
            cleared = run.call_args.kwargs['input']
        self.assertIn('[\\"inventory.replenishment\\", \\"sales.settlement\\"]', sent)
        self.assertIn('agentic_smb.tool_packs', sent)
        self.assertIn('{\\"packs\\": []}', cleared)
        compile(sent, '<test>', 'exec')

    def test_account_and_lock_changes_send_what_the_scripts_need(self):
        with mock.patch('subprocess.run', return_value=completed(MARKER + '{}\n')) as run:
            self.admin.set_service_accounts_active('smb_os_t_cafe1', ROLES, False)
            accounts = run.call_args.kwargs['input']
            self.admin.set_modules_locked('smb_os_t_cafe1', {'sale', 'crm'}, True)
            locking = run.call_args.kwargs['input']
        self.assertIn('svc_control_worker', accounts)
        self.assertIn('svc_crm_worker', accounts)
        self.assertIn('[\\"crm\\", \\"sale\\"]', locking)  # modules are sorted so the call is repeatable


class RunSetupUnitTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.admin = OdooShellTenantAdmin(root=Path('C:/odoo'), python=Path('C:/py/python.exe'), config=Path('C:/odoo.conf'),
                                          log_dir=Path(folder.name), timeout=5)

    @staticmethod
    def reply(**steps):
        return completed(MARKER + json.dumps({'steps': steps}) + '\n')

    def test_the_steps_are_sent_in_the_given_order_to_the_setup_script(self):
        with mock.patch('subprocess.run', return_value=self.reply(company_currency_krw='unchanged', warehouse='changed')) as run:
            self.admin.run_setup('smb_os_t_cafe1', ('company_currency_krw', 'warehouse'))
        source = run.call_args.kwargs['input']
        compile(source, '<test>', 'exec')
        payload = json.loads(ast.literal_eval(source.splitlines()[0].split(' = ', 1)[1]))
        self.assertEqual(payload, {'steps': ['company_currency_krw', 'warehouse']})
        self.assertIn('def step_warehouse', source)

    def test_every_step_a_bundle_may_name_has_its_function_in_the_script(self):
        source = (SCRIPTS / 'run_setup.py').read_text(encoding='utf-8')
        for step in SETUP_STEPS:
            with self.subTest(step=step):
                self.assertIn(f"'{step}': step_{step}", source)
                self.assertIn(f'def step_{step}(env):', source)

    def test_no_step_does_not_start_odoo(self):
        with mock.patch('subprocess.run') as run:
            self.admin.run_setup('smb_os_t_cafe1', ())
        run.assert_not_called()

    def test_a_step_the_script_did_not_report_is_an_error(self):
        with mock.patch('subprocess.run', return_value=self.reply(warehouse='changed')):
            with self.assertRaisesRegex(OdooCommandError, 'company_currency_krw'):
                self.admin.run_setup('smb_os_t_cafe1', ('company_currency_krw', 'warehouse'))


if __name__ == '__main__':
    unittest.main()
