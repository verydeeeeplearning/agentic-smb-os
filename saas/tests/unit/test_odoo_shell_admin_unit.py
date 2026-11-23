"""OdooShellTenantAdmin without starting Odoo: how the process is called and what is kept out of messages."""

import ast
import json
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from saas.application.dtos import ConnectionRegistered, ReplenishmentRegistered, TrialRunRequested
from saas.application.errors import ConnectorRefusedError, OdooCommandError, ReplenishmentRefusedError, TrialRunRefusedError
from saas.domain.acceptance import StoreFacts, WorkflowFacts
from saas.domain.package import SETUP_STEPS
from saas.domain.replenishment import check_terms
from saas.domain.secret import Secret
from saas.infrastructure.odoo_shell_admin import MARKER, SCRIPTS, OdooShellTenantAdmin
from saas.tests.fakes import ROLES
from saas.tests.wiring import REPLENISHMENT_LIMITS

PASSWORD = Secret('ADMIN-PASSWORD-VALUE')
KST = timezone(timedelta(hours=9))


def completed(stdout='', returncode=0):
    return subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout)


class ServiceAccountLabelTest(unittest.TestCase):
    def test_service_account_uses_the_role_label_for_creation_and_existing_users(self):
        source = (SCRIPTS / '_prelude.py').read_text(encoding='utf-8')
        body = [node for node in ast.parse(source).body if isinstance(node, ast.FunctionDef) and node.name == 'service_user']
        namespace = {'Command': SimpleNamespace(set=lambda ids: ('set', ids))}
        exec(compile(ast.Module(body=body, type_ignores=[]), '<service account fixture>', 'exec'), namespace)
        users = mock.Mock()
        env = mock.MagicMock()
        env.__getitem__.return_value.with_context.return_value = users
        env.ref.return_value = SimpleNamespace(id=42, name='자동 실행 계정: 재고 보충')
        role = {'name': 'replenishment_worker', 'login': 'svc_replenishment_worker', 'groups': ['example.role']}
        users.search.return_value = False
        namespace['service_user'](env, role)
        values = users.with_context.return_value.create.call_args.args[0]
        self.assertEqual(values['name'], '자동 실행 계정: 재고 보충')
        self.assertEqual(values['group_ids'], [('set', [42])])
        existing = users.search.return_value = mock.Mock()
        env.ref.return_value.name = 'Virtual replenishment worker'
        namespace['service_user'](env, role)
        self.assertEqual(existing.write.call_args.args[0]['name'], values['name'])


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
        self.assertEqual((options['encoding'], options['env']['PYTHONIOENCODING']), ('utf-8', 'utf-8'))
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

    def test_a_process_that_cannot_be_started_becomes_a_command_error_that_names_no_path_of_the_payload(self):
        with mock.patch('subprocess.run', side_effect=FileNotFoundError(2, 'No such file or directory', 'C:/py/python.exe')):
            with self.assertRaises(OdooCommandError) as raised:
                self.admin.set_modules_locked('smb_os_t_cafe1', ['sale'], True)
        self.assertIn('could not be started', str(raised.exception))
        self.assertIn('set_modules_locked', str(raised.exception))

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
        steps = ('company_currency_krw', 'warehouse', 'korean_language', 'owner_role')
        with mock.patch('subprocess.run', return_value=self.reply(**dict.fromkeys(steps, 'changed'))) as run:
            self.admin.run_setup('smb_os_t_cafe1', steps)
        source = run.call_args.kwargs['input']
        compile(source, '<test>', 'exec')
        payload = json.loads(ast.literal_eval(source.splitlines()[0].split(' = ', 1)[1]))
        self.assertEqual(payload, {'steps': list(steps)})
        self.assertIn('def step_korean_language', source)

    def test_every_step_a_bundle_may_name_has_its_function_in_the_script(self):
        source = (SCRIPTS / 'run_setup.py').read_text(encoding='utf-8')
        shared = (SCRIPTS.parents[2] / 'custom_addons' / 'agentic_smb' / 'bundle_setup.py').read_text(encoding='utf-8')
        for step in SETUP_STEPS:
            with self.subTest(step=step):
                self.assertIn(f"'{step}': step_{step}", source)
                self.assertIn(f'def step_{step}(env):', source + shared)

    def test_no_step_does_not_start_odoo(self):
        with mock.patch('subprocess.run') as run:
            self.admin.run_setup('smb_os_t_cafe1', ())
        run.assert_not_called()

    def test_a_step_the_script_did_not_report_is_an_error(self):
        with mock.patch('subprocess.run', return_value=self.reply(warehouse='changed')):
            with self.assertRaisesRegex(OdooCommandError, 'company_currency_krw'):
                self.admin.run_setup('smb_os_t_cafe1', ('company_currency_krw', 'warehouse'))


class InstallWorkflowsUnitTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.admin = OdooShellTenantAdmin(root=Path('C:/odoo'), python=Path('C:/py/python.exe'), config=Path('C:/odoo.conf'),
                                          log_dir=Path(folder.name), timeout=5)

    @staticmethod
    def reply(workflows, **more):
        return completed(MARKER + json.dumps(dict(workflows=workflows, installed={}, skipped_stores=[], **more)) + '\n')

    def payload(self, run):
        source = run.call_args.kwargs['input']
        compile(source, '<test>', 'exec')
        return json.loads(ast.literal_eval(source.splitlines()[0].split(' = ', 1)[1])), source

    def test_the_ids_are_sent_sorted_and_once_to_the_install_script(self):
        with mock.patch('subprocess.run', return_value=self.reply(['pos.daily_close', 'shop.close'])) as run:
            self.admin.install_workflows('smb_os_t_cafe1', ('shop.close', 'pos.daily_close', 'shop.close'))
        payload, source = self.payload(run)
        self.assertEqual(payload, {'workflows': ['pos.daily_close', 'shop.close']})
        self.assertIn("PARAMETER = 'agentic_smb.workflows'", source)
        self.assertIn('_install_delivered_workflows', source)

    def test_an_empty_list_is_sent_too_because_it_means_no_delivered_workflow(self):
        with mock.patch('subprocess.run', return_value=self.reply([])) as run:
            self.admin.install_workflows('smb_os_t_cafe1', ())
        self.assertEqual(self.payload(run)[0], {'workflows': []})

    def test_a_database_that_reports_another_list_is_an_error(self):
        with mock.patch('subprocess.run', return_value=self.reply(['pos.daily_close'])):
            with self.assertRaisesRegex(OdooCommandError, 'shop.close'):
                self.admin.install_workflows('smb_os_t_cafe1', ('pos.daily_close', 'shop.close'))


class AcceptanceFactsUnitTest(unittest.TestCase):
    STORE = {'store_ref': 'store-1', 'name': '성수 1호점', 'managers': 1, 'members': ['owner', 'svc_control_worker'], 'connections': 1,
             'catalog_collections': 2, 'order_collections': 3, 'reconciled_days': 1, 'live_connections': {'toss_place': 1},
             'replenishment_environments': 2, 'replenishment_monitors': 1, 'pos_warehouse_mismatches': 0, 'pos_product_faults': 2,
             'workflows': {'pos.daily_close': {'installed': True, 'published': True, 'evidence_verified': True, 'enabled_schedules': 1}}}

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.admin = OdooShellTenantAdmin(root=Path('C:/odoo'), python=Path('C:/py/python.exe'), config=Path('C:/odoo.conf'),
                                          log_dir=Path(folder.name), timeout=5)

    def read(self, providers=(), **reply):
        answer = dict(tool_packs=['core.synthetic', 'pos.sales'], setup={'warehouse': True}, stores=[self.STORE], unread={})
        answer.update(reply)
        with mock.patch('subprocess.run', return_value=completed(MARKER + json.dumps(answer) + '\n')) as run:
            facts = self.admin.read_acceptance_facts('smb_os_t_cafe1', ('company_currency_krw', 'warehouse'), ('pos.daily_close',), providers)
        return facts, run

    @staticmethod
    def payload_of(run):
        source = run.call_args.kwargs['input']
        compile(source, '<test>', 'exec')
        return json.loads(ast.literal_eval(source.splitlines()[0].split(' = ', 1)[1]))

    def test_the_steps_and_workflows_are_sent_to_a_script_that_can_only_read(self):
        _facts, run = self.read()
        self.assertEqual(self.payload_of(run), {'steps': ['company_currency_krw', 'warehouse'], 'workflows': ['pos.daily_close'], 'providers': []})
        script = (SCRIPTS / 'acceptance_facts.py').read_text(encoding='utf-8')
        code = [line for line in script.splitlines() if line.strip() and not line.lstrip().startswith('#')]
        self.assertEqual(code[0], "env.cr.execute('SET TRANSACTION READ ONLY')")  # PostgreSQL refuses every write after this line
        for forbidden in ('commit(', '.write(', '.create(', '.unlink(', 'set_str(', '_set('):
            self.assertNotIn(forbidden, script)

    def test_only_a_connection_whose_keys_the_control_plane_keeps_counts_as_registered(self):
        script = ' '.join((SCRIPTS / 'acceptance_facts.py').read_text(encoding='utf-8').split())
        self.assertIn("count( 'smb.provider.connection', here + [('credential_ref', '=like', 'control:%')])", script)

    def test_a_live_connection_is_counted_per_provider_and_only_when_it_reads_a_real_store_with_keys_the_control_plane_keeps(self):
        script = ' '.join((SCRIPTS / 'acceptance_facts.py').read_text(encoding='utf-8').split())
        part = script.split("'live_connections':", 1)[1].split("'catalog_collections':", 1)[0]
        for fragment in ("('provider', '=', provider)", "('mode', '=', 'live_readonly')", "('credential_ref', '=like', 'control:%')",
                         "for provider in DATA['providers']"):
            self.assertIn(fragment, part)
        self.assertNotIn('mock_contract', part)

    def test_the_providers_are_sent_sorted_and_once_each_whatever_the_order_they_were_given_in(self):
        providers = ('toss_place', 'zeta_pos', 'alpha_pos', 'sample_pos', 'mid_pos', 'toss_place', 'beta_pos')   # six, so that the hash seed of the process cannot sort them
        self.assertEqual(self.payload_of(self.read(providers)[1])['providers'], ['alpha_pos', 'beta_pos', 'mid_pos', 'sample_pos', 'toss_place', 'zeta_pos'])

    def test_what_the_database_reports_becomes_facts_and_the_installed_modules_are_left_to_the_caller(self):
        facts, _run = self.read()
        delivered = WorkflowFacts(installed=True, published=True, evidence_verified=True, enabled_schedules=1)
        self.assertEqual(facts.installed_modules, None)
        self.assertEqual((facts.tool_packs, facts.setup), (frozenset({'core.synthetic', 'pos.sales'}), {'warehouse': True}))
        counts = dict(connections=1, catalog_collections=2, order_collections=3, reconciled_days=1,
                      replenishment_environments=2, replenishment_monitors=1, pos_warehouse_mismatches=0, pos_product_faults=2)
        self.assertEqual(facts.stores, (StoreFacts('store-1', '성수 1호점', 1, frozenset({'owner', 'svc_control_worker'}),
                                                   {'pos.daily_close': delivered}, {'toss_place': 1}, counts),))

    def test_a_part_the_database_could_not_read_stays_unread(self):
        facts, _run = self.read(tool_packs=None, setup={}, stores=None, unread={'stores': 'KeyError'})
        self.assertEqual((facts.tool_packs, facts.setup, facts.stores), (None, {}, None))
        unread_counts = dict(self.STORE, connections=None, catalog_collections=None, order_collections=None, reconciled_days=None, workflows=None,
                             live_connections=None, replenishment_environments=None, replenishment_monitors=None,
                             pos_warehouse_mismatches=None, pos_product_faults=None)
        store = self.read(stores=[unread_counts])[0].stores[0]
        self.assertEqual(len(store.counts), 8)
        self.assertTrue(all(value is None for value in store.counts.values()))
        self.assertEqual((store.workflows, store.live_connections), (None, None))
        self.assertEqual(self.read(stores=[])[0].stores, ())
        no_provider = self.read(stores=[dict(self.STORE, live_connections={})])[0].stores[0]
        self.assertEqual(no_provider.live_connections, {})                  # nobody asked for a provider: nothing to count, nothing unread

    def test_a_reply_that_is_not_shaped_as_agreed_is_never_guessed(self):
        self.assertEqual(self.read(tool_packs='pos.sales')[0].tool_packs, None)
        self.assertEqual(self.read(tool_packs=['pos.sales', 7])[0].tool_packs, None)
        self.assertEqual(self.read(setup=['warehouse'])[0].setup, None)
        self.assertEqual(self.read(setup={'warehouse': 'yes', 'company_currency_krw': False})[0].setup, {'company_currency_krw': False})
        published = {'installed': True, 'published': 'yes', 'evidence_verified': True, 'enabled_schedules': 1}
        no_counts = {key: value for key, value in self.STORE.items() if key != 'live_connections'}
        for bad in ('stores', [no_counts], [dict(self.STORE, live_connections={'toss_place': -1})],
                    [dict(self.STORE, live_connections={'toss_place': True})], [dict(self.STORE, live_connections={'toss_place': '1'})],
                    [dict(self.STORE, live_connections=['toss_place'])], [dict(self.STORE, live_connections='toss_place')],
                    [dict(self.STORE, live_connections={'': 1})], [dict(self.STORE, live_connections={'toss_place': None})],
                    [dict(self.STORE, managers='1')], [dict(self.STORE, connections=-1)], [dict(self.STORE, connections=True)],
                    [dict(self.STORE, replenishment_environments=-1)], [dict(self.STORE, replenishment_monitors=True)],
                    [dict(self.STORE, replenishment_monitors='1')], [dict(self.STORE, pos_warehouse_mismatches=-1)],
                    [dict(self.STORE, pos_product_faults=True)], [dict(self.STORE, pos_product_faults='1')],
                    [{key: value for key, value in self.STORE.items() if key != 'pos_warehouse_mismatches'}],
                    [{key: value for key, value in self.STORE.items() if key != 'pos_product_faults'}], [{key: value for key, value in self.STORE.items() if key != 'replenishment_monitors'}],
                    [dict(self.STORE, members='owner')], [{'name': 'no reference'}], [dict(self.STORE, workflows={'pos.daily_close': published})],
                    [dict(self.STORE, workflows=['pos.daily_close'])], [self.STORE, 'second store']):
            with self.subTest(stores=bad):
                self.assertEqual(self.read(stores=bad)[0].stores, None)

    def test_an_odoo_that_fails_is_an_error_and_not_an_empty_set_of_facts(self):
        with mock.patch('subprocess.run', return_value=completed('Traceback ...\n', returncode=1)):
            with self.assertRaises(OdooCommandError):
                self.admin.read_acceptance_facts('smb_os_t_cafe1', (), ())


class RegisterConnectionUnitTest(unittest.TestCase):
    WANTED = dict(store_ref='store-0001', provider='toss_place', merchant_ref='420000000001', name='성수 본점 토스', mode='mock_contract',
                  credential_ref='control:connector/toss_place/r_420000000001', fulfilment='deferred', owner_login=None)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.admin = OdooShellTenantAdmin(root=Path('C:/odoo'), python=Path('C:/py/python.exe'), config=Path('C:/odoo.conf'),
                                          log_dir=Path(folder.name), timeout=5)

    def register(self, reply, **changes):
        with mock.patch('subprocess.run', return_value=completed(MARKER + json.dumps(reply) + '\n')) as run:
            result = self.admin.register_connection('smb_os_t_cafe1', **dict(self.WANTED, **changes))
        return result, run

    def test_the_connection_is_described_to_the_script_without_any_credential(self):
        result, run = self.register({'connection_ref': 'conn-1', 'created': True, 'owner_login': 'owner@cafe1'})
        source = run.call_args.kwargs['input']
        compile(source, '<test>', 'exec')
        payload = json.loads(ast.literal_eval(source.splitlines()[0].split(' = ', 1)[1]))
        self.assertEqual(payload, self.WANTED)
        self.assertEqual(result, ConnectionRegistered('conn-1', True, 'owner@cafe1'))
        self.assertIn("env['smb.provider.connection']", source)
        self.assertIn('--no-http', run.call_args.args[0])

    def test_a_connection_that_was_there_is_reported_as_not_created(self):
        result, _run = self.register({'connection_ref': 'conn-1', 'created': False, 'owner_login': 'owner@cafe1'}, owner_login='owner@cafe1')
        self.assertEqual((result.connection_ref, result.created), ('conn-1', False))

    def test_a_refusal_of_the_database_carries_its_code(self):
        for code in ('store_not_found', 'store_has_no_manager', 'provider_unknown', 'connection_exists_with_other_reference',
                     'credential_reference_in_use'):
            with self.subTest(code=code), self.assertRaises(ConnectorRefusedError) as caught:
                self.register({'refused': code})
            self.assertEqual(caught.exception.code, code)

    def test_a_reply_that_is_not_shaped_as_agreed_is_an_error(self):
        for reply in ({}, {'connection_ref': 'conn-1'}, {'connection_ref': '', 'created': True, 'owner_login': 'o'},
                      {'connection_ref': 'conn-1', 'created': 'yes', 'owner_login': 'o'}, {'refused': 5}, {'refused': 'has blanks in it'}):
            with self.subTest(reply=reply), self.assertRaises(OdooCommandError):
                self.register(reply)

    def test_the_script_saves_only_after_every_check_and_reports_a_refusal_without_saving(self):
        script = (SCRIPTS / 'register_connection.py').read_text(encoding='utf-8')
        self.assertEqual(script.count('env.cr.commit()'), 1)
        self.assertLess(script.rindex('refuse('), script.index('env.cr.commit()'))  # no refusal is decided after the commit
        self.assertNotIn('credentials', script.replace('credential_ref', ''))

    def test_the_script_refuses_a_name_of_keys_that_another_connection_uses_before_it_creates_anything(self):
        # The control plane stores the keys under that name after the database accepted: a second connection under the
        # name would have the keys of the first replaced.
        script = (SCRIPTS / 'register_connection.py').read_text(encoding='utf-8')
        self.assertIn("('credential_ref', '=', DATA['credential_ref'])", script)
        self.assertLess(script.index("refuse('credential_reference_in_use')"), script.index('connections._new('))


class RequestTrialRunUnitTest(unittest.TestCase):
    WANTED = dict(store_ref='store-0001', workflow='pos.daily_close', connection_ref='conn-1', business_date='2026-11-10', owner_login=None)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.admin = OdooShellTenantAdmin(root=Path('C:/odoo'), python=Path('C:/py/python.exe'), config=Path('C:/odoo.conf'),
                                          log_dir=Path(folder.name), timeout=5)

    def request(self, reply, **changes):
        with mock.patch('subprocess.run', return_value=completed(MARKER + json.dumps(reply) + '\n')) as run:
            result = self.admin.request_trial_run('smb_os_t_cafe1', **dict(self.WANTED, **changes))
        return result, run

    def test_the_request_is_described_to_the_script_and_the_reply_is_the_run(self):
        result, run = self.request({'run_ref': 'run-1', 'version_ref': 'version-1', 'owner_login': 'owner@cafe1'})
        source = run.call_args.kwargs['input']
        compile(source, '<test>', 'exec')
        payload = json.loads(ast.literal_eval(source.splitlines()[0].split(' = ', 1)[1]))
        self.assertEqual(payload, self.WANTED)
        self.assertEqual(result, TrialRunRequested('run-1', 'version-1', 'owner@cafe1'))
        self.assertIn('--no-http', run.call_args.args[0])

    def test_a_refusal_of_the_database_carries_its_code(self):
        for code in ('store_not_found', 'store_has_no_manager', 'owner_not_manager', 'workflow_not_installed', 'workflow_not_compiled',
                     'connection_not_found', 'invalid_pack_subject'):
            with self.subTest(code=code), self.assertRaises(TrialRunRefusedError) as caught:
                self.request({'refused': code})
            self.assertEqual(caught.exception.code, code)

    def test_a_reply_that_is_not_shaped_as_agreed_is_an_error(self):
        for reply in ({}, {'run_ref': 'run-1'}, {'run_ref': '', 'version_ref': 'v', 'owner_login': 'o'},
                      {'run_ref': 'run-1', 'version_ref': 'v', 'owner_login': 5}, {'refused': 5}, {'refused': 'has blanks in it'}, []):
            with self.subTest(reply=reply), self.assertRaises(OdooCommandError):
                self.request(reply)

    def test_the_script_saves_only_after_every_check_and_acts_in_the_name_of_a_manager(self):
        script = (SCRIPTS / 'trial_run.py').read_text(encoding='utf-8')
        self.assertEqual(script.count('env.cr.commit()'), 1)
        self.assertLess(script.rindex('refuse('), script.index('env.cr.commit()'))  # no refusal is decided after the commit
        self.assertLess(script.index("refuse('workflow_not_installed')"), script.index('._new('))
        self.assertLess(script.index("refuse('connection_not_found')"), script.index('._new('))
        self.assertIn('with_user(manager)', script)                                  # the rules of the models decide, not sudo
        self.assertNotIn('sudo()._new', script)


class RegisterReplenishmentUnitTest(unittest.TestCase):
    TERMS = check_terms(limits=REPLENISHMENT_LIMITS, warehouse_code='WH', product_code='COFFEE-1KG', supplier_name='성수 원두 납품', supplier_email='order@bean.example.com',
                        unit_price_minor=15000, reorder_point=3, target_qty=12, budget_minor=200000, interval_seconds=60, max_tasks=100,
                        name=None, deadline_hours=200)
    WANTED = dict(store_ref='store-0001', terms=TERMS, owner_login=None, worker_login='svc_replenishment_worker')
    REPLY = {'environment_ref': 'env-1', 'monitor_ref': 'mon-1', 'environment_created': True, 'monitor_created': True, 'supplier_created': True,
             'owner_login': 'owner@cafe1', 'environments': 1, 'monitors': 1}

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.admin = OdooShellTenantAdmin(root=Path('C:/odoo'), python=Path('C:/py/python.exe'), config=Path('C:/odoo.conf'),
                                          log_dir=Path(folder.name), timeout=5)

    def register(self, reply, **changes):
        with mock.patch('subprocess.run', return_value=completed(MARKER + json.dumps(reply) + '\n')) as run:
            result = self.admin.register_replenishment('smb_os_t_cafe1', **dict(self.WANTED, **changes))
        return result, run

    def test_the_terms_are_described_to_the_script_as_text_and_whole_numbers_and_the_reply_is_the_registration(self):
        result, run = self.register(self.REPLY)
        source = run.call_args.kwargs['input']
        compile(source, '<test>', 'exec')
        payload = json.loads(ast.literal_eval(source.splitlines()[0].split(' = ', 1)[1]))
        self.assertEqual(payload, {
            'store_ref': 'store-0001', 'owner_login': None, 'worker_login': 'svc_replenishment_worker', 'warehouse_code': 'WH',
            'product_code': 'COFFEE-1KG', 'supplier_name': '성수 원두 납품', 'supplier_email': 'order@bean.example.com',
            'unit_price_minor': '15000', 'reorder_point': '3', 'target_qty': '12', 'budget_minor': '200000', 'interval_seconds': 60,
            'max_tasks': 100, 'deadline_hours': 200, 'name': 'COFFEE-1KG 재고 보충', 'monitor_name': 'COFFEE-1KG 재고 보충 감시'})
        self.assertEqual(result, ReplenishmentRegistered('env-1', 'mon-1', True, True, True, 'owner@cafe1', 1, 1))
        self.assertIn("env['smb.replenishment.environment']", source)
        self.assertIn('--no-http', run.call_args.args[0])

    def test_what_was_there_already_is_reported_as_not_created(self):
        result, _run = self.register(dict(self.REPLY, environment_created=False, monitor_created=False, supplier_created=False))
        self.assertEqual((result.environment_created, result.monitor_created, result.supplier_created), (False, False, False))

    def test_a_refusal_of_the_database_carries_its_code(self):
        for code in ('store_not_found', 'store_has_no_replenishment_manager', 'owner_not_manager', 'warehouse_not_found', 'product_not_found',
                     'product_ambiguous', 'supplier_ambiguous', 'customer_environment_scope_required', 'environment_exists_with_other_terms',
                     'monitor_exists_with_other_policy', 'monitor_worker_required', 'monitor_worker_not_found'):
            with self.subTest(code=code), self.assertRaises(ReplenishmentRefusedError) as caught:
                self.register({'refused': code})
            self.assertEqual(caught.exception.code, code)

    def test_a_reply_that_is_not_shaped_as_agreed_is_an_error(self):
        for reply in ({}, {'environment_ref': 'env-1'}, dict(self.REPLY, environment_ref=''), dict(self.REPLY, monitor_created='yes'),
                      dict(self.REPLY, supplier_created='yes'), dict(self.REPLY, environment_created=1), dict(self.REPLY, environments=True), dict(self.REPLY, monitors=-1), dict(self.REPLY, owner_login=5), {'refused': 5},
                      {'refused': 'has blanks in it'}, []):
            with self.subTest(reply=reply), self.assertRaises(OdooCommandError):
                self.register(reply)

    def test_the_script_saves_once_after_every_check_and_acts_in_the_name_of_a_replenishment_manager(self):
        script = (SCRIPTS / 'register_replenishment.py').read_text(encoding='utf-8')
        self.assertEqual(script.count('env.cr.commit()'), 1)
        self.assertLess(script.rindex('refuse('), script.index('env.cr.commit()'))  # no refusal is decided after the commit
        self.assertIn('group_replenishment_manager', script)
        self.assertIn('with_user(manager)', script)                                 # the rules of the models decide, not sudo
        self.assertNotIn('sudo()._register_customer', script)
        self.assertLess(script.index('._register_customer('), script.index('._register_customer_monitor('))
        self.assertLess(script.index("refuse('monitor_worker_not_found')"), script.index('._register_customer('))  # nothing is made for a missing worker


if __name__ == '__main__':
    unittest.main()
