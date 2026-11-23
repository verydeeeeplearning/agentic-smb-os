"""The delivered workflow 'POS daily close': from the template this module ships to its scheduled runs.

The model is a stand-in: a test states the execution kind a worker would report and writes the trace a model call leaves."""

from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from uuid import uuid4
from zoneinfo import ZoneInfo

from odoo.addons.agentic_smb import workflow_contract
from odoo.addons.agentic_smb.api.schedule import business_day_due_at
from odoo.addons.agentic_smb.models import pack_compiler, pack_schedule
from odoo.addons.agentic_smb.api.records import ControlError
from odoo.tests import tagged

from .test_pos_sales_pack import DRAFT, PACK, PackCommon

WORKFLOW = 'pos.daily_close'
NOON = datetime(2026, 11, 9, 3, 0)  # UTC


@tagged('-at_install', 'post_install')
class TestPosDailyCloseWorkflow(PackCommon):
    def setUp(self):
        super().setUp()
        self.clock = NOON
        patcher = patch.object(pack_schedule, 'now', lambda env: self.clock)
        patcher.start()
        self.addCleanup(patcher.stop)

    def install(self):
        return self.owner_env()['smb.agent.definition']._install_workflow(self.store, WORKFLOW, str(uuid4()))

    def verified(self, version, kind, subject=None):
        with patch.object(type(self.env['smb.pack.run']), '_new_decision_protocol', return_value=2):
            run = self.new_run(subject, version).with_user(self.agent_worker)
        run._begin(kind, {'sdk': 'fixture', 'decision_protocol': 2}, str(uuid4()))
        facts = self.read_both(run)
        choice = {'summary': self.note(facts)['summary']}
        self.model_call(run, decision=choice)
        draft = run._draft(DRAFT, choice, str(uuid4()))
        return run._finish('verified', {'verified': True, 'run_ref': run.public_id, 'draft_ref': draft.public_id,
                                        'facts_hash': run.facts_hash, 'evaluation': run._evaluate()})

    def accepted(self):
        """Installed, tried once on the day of the fixture as a real-model run, and published."""
        draft = self.install()
        report = draft.latest_compilation_id
        self.day_ready()
        self.verified(report.version_ids, 'real')
        return draft, report.with_user(self.owner)._publish()

    def schedule_of(self, version):
        return self.env['smb.pack.schedule'].with_user(self.owner).search([('version_id', '=', version.id)])

    def local_day(self, moment):
        return moment.replace(tzinfo=timezone.utc).astimezone(ZoneInfo(self.store.timezone)).date().isoformat()

    def due(self):
        return self.env['smb.pack.schedule'].with_user(self.agent_worker)._due()

    def test_the_module_ships_the_template_for_its_own_pack(self):
        shipped = workflow_contract.REGISTRY.get(WORKFLOW)
        self.assertEqual((shipped.pack_id, shipped.version, shipped.title), (PACK, 1, 'POS 일 매출 마감'))
        self.assertEqual((shipped.schedule.kind, shipped.schedule.minutes, shipped.schedule.prepare), ('business_day_close', 30, 'pos_sales_day'))

    def test_installing_makes_a_definition_with_the_instruction_of_the_template(self):
        draft = self.install()
        shipped = workflow_contract.REGISTRY.get(WORKFLOW)
        self.assertEqual(draft.current_revision_id.definition, pack_compiler.template(PACK, instruction=shipped.instruction))
        self.assertEqual((draft.name, draft.workflow_ref, draft.workflow_state), ('POS 일 매출 마감', WORKFLOW, 'template'))
        self.assertTrue(draft.latest_compilation_id.valid)

    def test_publishing_makes_one_schedule_from_the_template_switched_off(self):
        draft, version = self.accepted()
        schedule = self.schedule_of(version)
        self.assertEqual(len(schedule), 1)
        self.assertEqual((schedule.kind, schedule.minutes, schedule.prepare, schedule.enabled), ('business_day_close', 30, 'pos_sales_day', False))
        self.assertEqual(schedule.subject, {'connection_ref': self.connection.sudo().public_id})  # the connection it was accepted on
        self.assertEqual((schedule.rule_text, schedule.name), ('영업일이 끝나고 30분 뒤', draft.name))
        self.assertEqual(schedule.subject_text, '연결: ' + self.connection.sudo().name)  # the name of the connection, not its reference
        self.assertEqual(draft.latest_compilation_id.with_user(self.owner)._publish(), version)
        self.assertEqual(len(self.schedule_of(version)), 1)
        self.assertEqual(self.due(), [])

    def test_a_trial_with_the_model_stand_in_publishes_nothing_and_makes_no_schedule(self):
        draft = self.install()
        report = draft.latest_compilation_id
        self.day_ready()
        self.verified(report.version_ids, 'stub')
        with self.assertRaises(ControlError) as caught:
            report.with_user(self.owner)._publish()
        self.assertEqual(caught.exception.code, 'exact_candidate_real_evaluation_required')
        self.assertFalse(self.env['smb.pack.schedule'].sudo().search([('store_id', '=', self.store.id)]))

    def test_after_the_manager_switched_it_on_the_business_day_is_due_30_minutes_after_it_ended(self):
        _draft, version = self.accepted()
        schedule = self.schedule_of(version)
        schedule._enable(str(uuid4()))
        day = self.local_day(NOON)
        close = business_day_due_at(day, self.store.timezone, 30)
        self.clock = close - timedelta(minutes=1)
        self.assertEqual(self.due(), [])
        self.clock = close
        due = self.due()
        self.assertEqual([(item['target'], item['prepare'], item['kind']) for item in due], [(day, 'pos_sales_day', 'business_day_close')])
        self.assertEqual(due[0]['subject'], {'connection_ref': self.connection.sudo().public_id, 'business_date': day})
        run = schedule.with_user(self.agent_worker)._start(day, str(uuid4()))
        self.assertEqual((run.subject, run.version_id, run.schedule_target, run.status), (due[0]['subject'], version, day, 'pending'))
        self.assertEqual(schedule.with_user(self.agent_worker)._start(day, str(uuid4())), run)

    def test_the_scheduled_run_of_a_reconciled_day_ends_verified_and_that_day_is_not_due_again(self):
        _draft, version = self.accepted()
        schedule = self.schedule_of(version)
        self.clock = datetime.strptime(self.day_text, '%Y-%m-%d') + timedelta(hours=1)  # some time on the day of the fixture
        schedule._enable(str(uuid4()))
        self.clock = business_day_due_at(self.day_text, self.store.timezone, 30)
        target = self.due()[0]['target']
        self.assertEqual(target, self.day_text)
        run = schedule.with_user(self.agent_worker)._start(target, str(uuid4()))
        run._begin('stub', {'sdk': 'fixture'}, str(uuid4()))
        facts = self.read_both(run)
        self.model_call(run)
        draft = run._draft(DRAFT, self.note(facts), str(uuid4()))
        run._finish('verified', {'verified': True, 'run_ref': run.public_id, 'draft_ref': draft.public_id, 'facts_hash': run.facts_hash,
                                 'evaluation': run._evaluate()})
        self.assertEqual(self.due(), [])
        self.assertEqual(schedule.run_ids, run)
        shown = run.with_user(self.owner)
        self.assertEqual(shown.subject_line, f'영업일: {self.day_text} · 연결: {self.connection.sudo().name}')
        self.assertEqual(shown.display_name, f'{version.sudo().name} · {self.day_text}')
        self.assertEqual(run.subject['connection_ref'], self.connection.sudo().public_id)  # the stored subject keeps the reference
        self.assertEqual(schedule.next_due_at, business_day_due_at(
            (datetime.strptime(self.day_text, '%Y-%m-%d') + timedelta(days=1)).strftime('%Y-%m-%d'), self.store.timezone, 30))
