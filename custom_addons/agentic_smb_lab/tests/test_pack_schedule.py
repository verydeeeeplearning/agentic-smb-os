"""Schedules of published tool pack workflows.

A schedule says when a published workflow runs without a person. A manager switches it on; a worker asks which targets
are due and starts them; the server creates at most one run for a schedule and a target, however often it is asked.
The pack of this module takes a connection only, so these tests use interval schedules; the business day rule is
tested without Odoo (dev/smb_os/test_schedule_rules.py) and with the POS sales pack in its own module."""

from datetime import datetime, timedelta
from unittest.mock import patch
from uuid import uuid4

from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import new_test_user, tagged

from odoo.addons.agentic_smb.models import pack_compiler, pack_schedule
from odoo.addons.agentic_smb.models.control_record import ControlError
from odoo.addons.agentic_smb.tests.http_case import SmbHttpCase
from odoo.addons.agentic_smb.tests.pack_settings import set_tool_packs
from .test_pack_publish import PublishFixture
from .test_pack_runtime import DRAFT, PACK, PackFixture, assign_pack_accounting

T0 = datetime(2026, 11, 10, 8, 17)
SLOT, NEXT_SLOT = '2026-11-10T08:10Z', '2026-11-10T08:20Z'


class ScheduleFixture(PublishFixture):
    def setUp(self):
        super().setUp()
        self.clock = T0
        patcher = patch.object(pack_schedule, 'now', lambda env: self.clock)
        patcher.start()
        self.addCleanup(patcher.stop)

    def published(self):
        _draft, report, candidate = self.candidate()
        self.verified(candidate)
        return report._publish()

    def schedule(self, version=None, connection=None, user=None, minutes=10, key=None, **options):
        connection = connection or self.connection('partial_refund')
        subject = options.pop('subject', {'connection_ref': connection.public_id})
        return self.env_for(user)['smb.pack.schedule']._new(version or self.published(), subject, options.pop('kind', 'interval'), minutes,
                                                            options.pop('prepare', ''), key or str(uuid4()))

    def enabled(self, **options):
        schedule = self.schedule(**options)
        schedule.with_user(self.manager)._enable(str(uuid4()))
        return schedule

    def due(self, user=None):
        return self.env_for(user or self.worker)['smb.pack.schedule']._due()

    def start(self, schedule, target=SLOT, user=None, key=None):
        return schedule.with_user(user or self.worker)._start(target, key or str(uuid4()))

    def refused(self, code, call, *args, **kwargs):
        with self.assertRaises(ControlError) as caught:
            call(*args, **kwargs)
        self.assertEqual(caught.exception.code, code)

    def finish(self, run, status='verified'):
        """Drive a started run to its end the way a worker does, with the model stand-in of the fixtures."""
        run = run.with_user(self.worker)
        run._begin('stub', {'sdk': 'fixture'}, str(uuid4()))
        if status != 'verified':
            return run._finish(status, {'verified': False, 'code': 'fixture'})
        facts = self.read_both(run)
        self.model_call(run)
        draft = run._draft('draft_settlement_note', self.note(facts), str(uuid4()))
        return run._finish('verified', {'verified': True, 'run_ref': run.public_id, 'draft_ref': draft.public_id,
                                        'facts_hash': run.facts_hash, 'evaluation': run._evaluate()})


class ScheduleCreateTest(ScheduleFixture):
    def test_a_manager_makes_a_schedule_for_a_published_version_and_it_starts_switched_off(self):
        version, connection = self.published(), self.connection('partial_refund')
        schedule = self.schedule(version, connection)
        self.assertEqual((schedule.version_id, schedule.store_id, schedule.name, schedule.pack_ref), (version, self.store, version.name, 'sales.settlement'))
        self.assertEqual((schedule.subject, schedule.kind, schedule.minutes, schedule.prepare), ({'connection_ref': connection.public_id}, 'interval', 10, False))
        self.assertEqual((schedule.enabled, schedule.enabled_at, schedule.rule_text), (False, False, '10분마다'))
        self.assertEqual(self.due(), [])  # nobody switched it on

    def test_only_a_published_version_can_be_scheduled(self):
        _draft, report, candidate = self.candidate()
        self.refused('published_asset_required', self.schedule, candidate)
        self.verified(candidate)
        self.assertTrue(self.schedule(report._publish()))

    def test_the_same_version_and_subject_have_one_schedule(self):
        version, connection = self.published(), self.connection('partial_refund')
        key = str(uuid4())
        first = self.schedule(version, connection, key=key)
        self.assertEqual(self.schedule(version, connection, key=key), first)
        self.assertEqual(self.schedule(version, connection), first)
        self.assertNotEqual(self.schedule(version, self.connection('duplicate')), first)
        self.assertEqual(len(self.env['smb.pack.schedule'].sudo().search([('version_id', '=', version.id)])), 2)

    def test_the_rule_and_the_subject_are_checked(self):
        version, connection = self.published(), self.connection('partial_refund')
        self.refused('schedule_rule_invalid', self.schedule, version, connection, minutes=4)
        self.refused('schedule_rule_invalid', self.schedule, version, connection, kind='cron')
        self.refused('schedule_subject_invalid', self.schedule, version, connection, kind='business_day_close', minutes=30)  # the pack takes no business day
        self.refused('schedule_rule_invalid', self.schedule, version, connection, prepare='pos_sales_day')  # only before a business day run
        for subject in ({}, {'connection_ref': connection.public_id, 'extra': 'x'}, {'connection_ref': 7}, 'text'):
            with self.subTest(subject=subject):
                self.refused('invalid_subject', self.schedule, version, subject=subject)
        with self.assertRaises((ControlError, AccessError)):
            self.schedule(version, self.connection('partial_refund', store=self.other_store))  # a connection of another store

    def test_only_a_manager_of_the_store_makes_switches_on_or_off_a_schedule(self):
        version = self.published()
        self.refused('role_forbidden', self.schedule, version, user=self.worker)
        with self.assertRaises((ControlError, AccessError)):
            self.schedule(version, user=self.other_manager)
        schedule = self.schedule(version)
        self.refused('role_forbidden', schedule.with_user(self.worker)._enable, str(uuid4()))
        with self.assertRaises((ControlError, AccessError)):
            schedule.with_user(self.other_manager)._enable(str(uuid4()))
        self.assertFalse(schedule.enabled)

    def test_a_pack_that_is_off_accepts_no_schedule(self):
        version = self.published()
        set_tool_packs(self.env, [])
        self.refused('tool_pack_not_enabled', self.schedule, version)


class ScheduleSwitchTest(ScheduleFixture):
    def test_switching_on_records_who_and_when_and_the_first_slot_becomes_due(self):
        schedule = self.schedule()
        schedule.with_user(self.manager)._enable(str(uuid4()))
        self.assertEqual((schedule.enabled, schedule.enabled_at, schedule.enabled_by_id), (True, T0, self.manager))
        self.assertEqual([(item['schedule_ref'], item['target']) for item in self.due()], [(schedule.public_id, SLOT)])
        self.assertEqual(schedule.next_due_at, T0)

    def test_switching_off_stops_new_runs_and_switching_on_again_does_not_catch_up(self):
        schedule = self.enabled()
        schedule.with_user(self.manager)._disable(str(uuid4()))
        self.assertEqual((schedule.enabled, self.due()), (False, []))
        self.refused('schedule_not_enabled', self.start, schedule)
        self.clock = T0 + timedelta(hours=3)
        schedule.with_user(self.manager)._enable(str(uuid4()))
        self.assertEqual(schedule.enabled_at, self.clock)
        self.assertEqual([item['target'] for item in self.due()], ['2026-11-10T11:10Z'])

    def test_switching_twice_changes_nothing_and_each_change_is_recorded_once(self):
        schedule = self.schedule()
        key = str(uuid4())
        schedule.with_user(self.manager)._enable(key)
        self.clock = T0 + timedelta(minutes=30)
        schedule.with_user(self.manager)._enable(key)
        schedule.with_user(self.manager)._enable(str(uuid4()))
        self.assertEqual(schedule.enabled_at, T0)
        events = self.env['smb.control.event'].sudo().search([('store_id', '=', self.store.id), ('kind', 'like', 'pack.schedule.')])
        self.assertEqual(sorted(events.mapped('kind')), ['pack.schedule.created', 'pack.schedule.enabled'])

    def test_the_buttons_of_the_screen_call_the_same_methods(self):
        schedule = self.schedule()
        schedule.with_user(self.manager).action_enable()
        self.assertTrue(schedule.enabled)
        schedule.with_user(self.manager).action_disable()
        self.assertFalse(schedule.enabled)
        self.refused('role_forbidden', schedule.with_user(self.worker).action_enable)


class ScheduleRunTest(ScheduleFixture):
    def test_a_worker_starts_the_due_target_and_gets_a_pending_run_of_the_published_version(self):
        version, connection = self.published(), self.connection('partial_refund')
        schedule = self.enabled(version=version, connection=connection)
        run = self.start(schedule)
        self.assertEqual((run.status, run.version_id, run.subject), ('pending', version, {'connection_ref': connection.public_id}))
        self.assertEqual((run.schedule_id, run.schedule_target, run.schedule_attempt), (schedule, SLOT, 1))
        self.assertEqual(self.finish(run).status, 'verified')

    def test_asking_twice_for_the_same_schedule_and_target_makes_one_run(self):
        schedule = self.enabled()
        key = str(uuid4())
        first = self.start(schedule, key=key)
        self.assertEqual(self.start(schedule, key=key), first)
        self.assertEqual(self.start(schedule), first)
        self.assertEqual(self.start(schedule, user=self.worker), first)
        self.assertEqual(len(schedule.run_ids), 1)

    def test_a_run_that_has_not_ended_is_offered_again_with_its_reference_so_a_worker_resumes_it(self):
        schedule = self.enabled()
        run = self.start(schedule)
        due = self.due()
        self.assertEqual([(item['target'], item['run_ref']) for item in due], [(SLOT, run.public_id)])
        run.with_user(self.worker)._begin('stub', {'sdk': 'fixture'}, str(uuid4()))
        self.assertEqual(self.due()[0]['run_ref'], run.public_id)

    def test_a_verified_target_is_not_due_again_and_the_next_slot_is(self):
        schedule = self.enabled()
        self.finish(self.start(schedule))
        self.assertEqual(self.due(), [])
        self.refused('schedule_target_not_due', self.start, schedule)
        self.clock = T0 + timedelta(minutes=5)
        self.assertEqual([item['target'] for item in self.due()], [NEXT_SLOT])
        self.assertEqual(self.start(schedule, NEXT_SLOT).schedule_attempt, 1)
        self.assertEqual(len(schedule.run_ids), 2)

    def test_a_failed_run_is_tried_again_up_to_three_times_and_a_stopped_one_is_not(self):
        schedule = self.enabled()
        for attempt in (1, 2, 3):
            run = self.start(schedule)
            self.assertEqual(run.schedule_attempt, attempt)
            self.finish(run, 'failed')
        self.assertEqual(self.due(), [])
        self.refused('schedule_target_not_due', self.start, schedule)
        self.clock = T0 + timedelta(minutes=5)
        self.finish(self.start(schedule, NEXT_SLOT), 'stopped')
        self.assertEqual(self.due(), [])

    def test_a_target_that_is_not_due_or_not_a_target_is_refused(self):
        schedule = self.enabled()
        self.refused('schedule_target_not_due', self.start, schedule, NEXT_SLOT)  # a slot that has not begun
        self.refused('schedule_target_not_due', self.start, schedule, '2026-11-10T08:00Z')  # a slot that is over
        for bad in ('2026-11-10', 'now', None, 5):
            with self.subTest(target=bad):
                self.refused('schedule_target_invalid', self.start, schedule, bad)
        self.assertFalse(schedule.run_ids)

    def test_only_a_worker_of_the_store_sees_and_starts_its_schedules(self):
        schedule = self.enabled()
        self.assertEqual(self.due(self.outsider), [])  # a worker who is not a member of the store
        with self.assertRaises((ControlError, AccessError)):
            self.start(schedule, user=self.outsider)
        self.refused('role_forbidden', self.due, self.manager)
        self.refused('role_forbidden', self.start, schedule, user=self.manager)
        self.assertFalse(schedule.run_ids)

    def test_a_schedule_is_not_visible_from_another_store(self):
        schedule = self.enabled()
        for user in (self.other_manager, self.outsider):
            self.assertNotIn(schedule, self.env['smb.pack.schedule'].with_user(user).search([]))
        self.assertIn(schedule, self.env['smb.pack.schedule'].with_user(self.worker).search([]))
        with self.assertRaises(AccessError):
            schedule.with_user(self.other_manager).read(['subject'])

    def test_a_schedule_of_a_pack_that_was_switched_off_is_not_due_and_cannot_start(self):
        schedule = self.enabled()
        set_tool_packs(self.env, [])
        self.assertEqual(self.due(), [])
        self.refused('tool_pack_not_enabled', self.start, schedule)

    def test_what_a_worker_is_told_names_the_workflow_the_subject_and_the_preparation(self):
        version, connection = self.published(), self.connection('partial_refund')
        schedule = self.enabled(version=version, connection=connection)
        self.assertEqual(self.due(), [{
            'schedule_ref': schedule.public_id, 'store_ref': self.store.public_id, 'workflow': version.name, 'pack_id': 'sales.settlement',
            'version_ref': version.public_id, 'kind': 'interval', 'target': SLOT, 'prepare': None,
            'subject': {'connection_ref': connection.public_id}, 'timezone': 'Asia/Seoul', 'attempt': 1, 'run_ref': None}])

    def test_a_run_made_by_hand_belongs_to_no_schedule(self):
        version = self.published()
        run = self.new_run(self.connection('partial_refund'), version)
        self.assertEqual((run.schedule_id.id, run.schedule_target, run.schedule_attempt), (False, False, 0))


class SchedulePublicationTest(ScheduleFixture):
    def test_a_schedule_follows_the_workflow_to_its_next_published_version(self):
        draft, report, candidate = self.candidate()
        self.verified(candidate)
        first = report._publish()
        schedule = self.enabled(version=first)
        draft._save(self.definition(), draft.revision, str(uuid4()))  # the same content again is a new revision and a new compilation
        next_report = draft._compile()
        self.verified(next_report._candidate())
        second = next_report._publish()
        schedule.invalidate_recordset()
        self.assertNotEqual(second, first)
        self.assertEqual((schedule.version_id, schedule.enabled), (second, True))
        self.assertEqual(self.start(schedule).version_id, second)


@tagged('-at_install', 'post_install')
class ScheduleHttpTest(SmbHttpCase):
    """The routes a schedule service uses. They add nothing to the model methods tested above."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.manager = new_test_user(cls.env, login='schedule_http_manager', groups='agentic_smb.group_smb_manager')
        cls.worker = new_test_user(cls.env, login='schedule_http_worker', groups='agentic_smb.group_smb_worker')
        cls.outsider = new_test_user(cls.env, login='schedule_http_outsider', groups='agentic_smb.group_smb_worker')
        expiry = datetime.now() + timedelta(days=1)
        for name in ('manager', 'worker', 'outsider'):
            user = getattr(cls, name)
            setattr(cls, name + '_key', user.env['res.users.apikeys'].with_user(user)._generate('smb_control', 'schedule ' + name, expiry))
        cls.store = cls.env['smb.store'].with_user(cls.manager).create({'name': 'Schedule HTTP store', 'member_ids': [Command.link(cls.worker.id)]})
        assign_pack_accounting(cls.env, cls.manager, cls.store)
        set_tool_packs(cls.env, None)
        cls.connection = cls.env['smb.connector.connection'].with_user(cls.manager).create(
            {'name': 'Schedule HTTP POS', 'store_id': cls.store.id, 'external_store_id': uuid4().hex})
        cls.env['smb.synthetic.pos.scenario'].with_user(cls.manager).create({'connection_id': cls.connection.id, 'scenario': 'partial_refund'}).action_run()
        env = cls.env['smb.agent.definition'].with_user(cls.manager).env
        report = env['smb.agent.definition']._new(cls.store, 'HTTP schedule', pack_compiler.template(PACK), str(uuid4()))._compile()
        cls.report, cls.candidate = report, report._candidate()
        cls.subject = {'connection_ref': cls.connection.public_id}

    def call(self, path, body=None, *, credential=None, key=None):
        response = self.url_open('/smb/v1/' + path, json={'jsonrpc': '2.0', 'method': 'call', 'params': body or {}, 'id': 1},
                                 headers={'Authorization': 'Bearer ' + (credential or self.worker_key), 'Idempotency-Key': key or str(uuid4())})
        packet = response.json()
        self.assertNotIn('error', packet)
        return packet['result']

    def publish(self):
        run = self.env['smb.pack.run'].with_user(self.manager)._new(self.candidate, self.subject, str(uuid4())).with_user(self.worker)
        run._begin('real', {'sdk': 'fixture', 'decision_protocol': 2}, str(uuid4()))
        facts = PackFixture.read_both(self, run)
        choice = {'summary': PackFixture.note(self, facts)['summary']}
        PackFixture.model_call(self, run, decision=choice)
        draft = run._draft(DRAFT, choice, str(uuid4()))
        run._finish('verified', {'verified': True, 'run_ref': run.public_id, 'draft_ref': draft.public_id, 'facts_hash': run.facts_hash,
                                 'evaluation': run._evaluate()})
        return self.report.with_user(self.manager)._publish()

    def test_a_manager_schedules_a_published_version_and_a_worker_starts_what_is_due(self):
        version = self.publish()
        made = self.call(f'packs/versions/{version.public_id}/schedule', {'subject': self.subject, 'kind': 'interval', 'minutes': 5},
                         credential=self.manager_key)
        self.assertTrue(made['ok'], made.get('error'))
        reference = made['data']['schedule_ref']
        self.assertEqual((made['data']['enabled'], made['data']['kind'], made['data']['minutes']), (False, 'interval', 5))
        self.assertEqual(self.call('schedules/due/list')['data']['due'], [])
        self.env['smb.pack.schedule'].with_user(self.manager).search([('public_id', '=', reference)])._enable(str(uuid4()))
        due = self.call('schedules/due/list')['data']['due']
        self.assertEqual([(item['schedule_ref'], item['run_ref'], item['attempt']) for item in due], [(reference, None, 1)])
        started = self.call(f'schedules/{reference}/start', {'target': due[0]['target']})
        self.assertTrue(started['ok'], started.get('error'))
        self.assertEqual((started['data']['status'], started['data']['subject']), ('pending', self.subject))
        again = self.call(f'schedules/{reference}/start', {'target': due[0]['target']})
        self.assertEqual(again['data']['run_ref'], started['data']['run_ref'])
        self.assertEqual(self.call('schedules/due/list')['data']['due'][0]['run_ref'], started['data']['run_ref'])

    def test_the_routes_refuse_the_wrong_role_a_stranger_and_extra_fields(self):
        version = self.publish()
        made = self.call(f'packs/versions/{version.public_id}/schedule', {'subject': self.subject, 'kind': 'interval', 'minutes': 5},
                         credential=self.manager_key)['data']
        reference = made['schedule_ref']
        self.assertEqual(self.call('schedules/due/list', credential=self.manager_key)['error']['code'], 'role_forbidden')
        self.assertEqual(self.call('schedules/due/list', {'store': 'x'})['error']['code'], 'invalid_fields')
        self.assertEqual(self.call('schedules/due/list', credential=self.outsider_key)['data']['due'], [])
        self.assertEqual(self.call(f'schedules/{reference}/start', {'target': '2026-11-10T08:10Z'}, credential=self.outsider_key)['error']['code'], 'not_found')
        self.assertEqual(self.call(f'schedules/{reference}/start', {'target': '2026-11-10T08:10Z'})['error']['code'], 'schedule_not_enabled')
        self.assertEqual(self.call(f'schedules/{reference}/start', {})['error']['code'], 'invalid_fields')
        self.assertEqual(self.call(f'schedules/{reference}/stop', {})['error']['code'], 'unsupported_action')
        self.assertEqual(self.call(f'packs/versions/{version.public_id}/schedule', {'subject': self.subject, 'kind': 'interval', 'minutes': 5})['error']['code'],
                         'role_forbidden')
        self.assertEqual(self.call(f'packs/versions/{self.candidate.public_id}/schedule', {'subject': self.subject, 'kind': 'interval', 'minutes': 5},
                                   credential=self.manager_key)['error']['code'], 'published_asset_required')
