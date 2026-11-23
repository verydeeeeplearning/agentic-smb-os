"""Schedules: when a published tool pack workflow runs without a person.

A schedule binds one published pack asset to the fixed part of its subject and to a time rule (``schedule_rules``). A
manager makes it and switches it on; until then nothing runs. A worker asks which targets are due and starts them. The
server decides what is due and creates the run, so asking twice for the same schedule and target gives the same run.

A run that has not ended is offered again with its reference, so a worker that stopped half way resumes it. A failed
run is tried again up to ``schedule_rules.MAX_ATTEMPTS`` times; a verified or a stopped one ends its target.

When a delivered workflow is published, its schedule is made from the template, switched off, for the subject its
evidence run had. When a workflow gets a newer published version, its schedules follow it.
"""

from odoo import api, fields, models

from .. import schedule_rules as rules
from ..bundle_contract import REGISTRY as BUNDLES
from ..pack_run_view import describe_subject
from . import workflow as delivered
from .control_record import ControlError, atomic, digest, identifier, lookup, now, remember, role
from .pack_handlers import SUBJECT_CHECKS, handler, names_of_subject
from .pack_runtime import check_pack_admission
from .tool_pack import installed_modules, require_pack

UNFINISHED = ('pending', 'running', 'waiting_answer')


def checked(call, *args):
    """Run a schedule rule and turn its refusal into the error the routes report."""
    try:
        return call(*args)
    except rules.ScheduleError as error:
        raise ControlError(error.code, 422) from error


class PackSchedule(models.Model):
    _name = 'smb.pack.schedule'
    _inherit = 'smb.control.record'
    _description = 'When a published tool pack workflow runs without a person'
    _order = 'id desc'
    _rec_name = 'name'

    name = fields.Char(required=True, readonly=True)
    version_id = fields.Many2one('smb.agent.version', required=True, readonly=True, ondelete='restrict', check_company=True)
    pack_ref = fields.Char(required=True, readonly=True)
    subject = fields.Json(required=True, readonly=True)  # the fixed part; a business day schedule adds the day to each run
    subject_hash = fields.Char(required=True, readonly=True)
    kind = fields.Selection([(rules.BUSINESS_DAY_CLOSE, '영업일 마감 뒤'), (rules.INTERVAL, '일정 간격')], required=True, readonly=True)
    minutes = fields.Integer(required=True, readonly=True)
    prepare = fields.Char(readonly=True)
    enabled = fields.Boolean(readonly=True)
    enabled_at = fields.Datetime(readonly=True)
    enabled_by_id = fields.Many2one('res.users', readonly=True, ondelete='restrict')
    run_ids = fields.One2many('smb.pack.run', 'schedule_id', readonly=True)
    # Text for the schedule screen, computed from the record.
    rule_text = fields.Char(compute='_compute_display')
    subject_text = fields.Char(compute='_compute_display')
    prepare_text = fields.Char(compute='_compute_display')
    next_due_at = fields.Datetime(compute='_compute_display')

    _subject_unique = models.Constraint('UNIQUE(version_id, subject_hash)', 'This workflow already has a schedule for this subject.')

    @api.depends('kind', 'minutes', 'subject', 'prepare', 'enabled', 'enabled_at', 'run_ids.status')
    def _compute_display(self):
        preparations = BUNDLES.preparations(installed_modules(self.env))
        for schedule in self:
            schedule.rule_text = rules.describe_rule(schedule.kind, schedule.minutes) if schedule.kind else False
            names = names_of_subject(self.env, schedule.pack_ref, schedule.store_id, schedule.subject)
            schedule.subject_text = ' · '.join(describe_subject(schedule.subject, names).splitlines())
            schedule.prepare_text = preparations.get(schedule.prepare, schedule.prepare)
            try:
                schedule.next_due_at = schedule._next_due() if schedule.enabled else False
            except rules.ScheduleError:
                schedule.next_due_at = False

    # --- what is due ---------------------------------------------------------------------------------------------------

    def _states(self):
        """``{target: (the run that has not ended, the number of runs)}`` for the targets that still need a run, and the set of
        targets that need none."""
        open_runs, finished = {}, set()
        by_target = {}
        for run in self.run_ids:
            by_target.setdefault(run.schedule_target, self.env['smb.pack.run'])
            by_target[run.schedule_target] |= run
        for target, runs in by_target.items():
            waiting = runs.filtered(lambda run: run.status in UNFINISHED)
            if waiting:
                open_runs[target] = (waiting.sorted('id')[-1], len(runs))
            elif any(run.status in ('verified', 'stopped') for run in runs) or not rules.may_retry(len(runs)):
                finished.add(target)
            else:
                open_runs[target] = (self.env['smb.pack.run'], len(runs))
        return open_runs, finished

    def _targets(self):
        """The due targets of an enabled schedule, oldest first, each with its unfinished run (or none) and its attempt number."""
        schedule = self
        open_runs, finished = schedule._states()
        due = rules.due_targets(schedule.kind, schedule.minutes, now(self.env), schedule.store_id.timezone, schedule.enabled_at, finished)
        result = []
        for target in due:
            run, count = open_runs.get(target, (self.env['smb.pack.run'], 0))
            result.append((target, run, count if run else count + 1))
        return result

    def _next_due(self):
        _open, finished = self._states()
        return rules.next_due_at(self.kind, self.minutes, now(self.env), self.store_id.timezone, self.enabled_at, finished)

    def _runnable(self):
        """The published asset and its pack, or an error when this schedule cannot run now."""
        version = self.version_id.with_env(self.env)._validate_pack_asset()
        if version.publication_kind != 'published_asset':
            raise ControlError('published_asset_required')
        return version, require_pack(self.env, self.pack_ref)

    @api.model
    def _due(self):
        """What a worker should run now, for every enabled schedule of the stores it works for."""
        role(self.env, 'worker')
        items = []
        for schedule in self.search([('enabled', '=', True)], order='id'):
            if not schedule.store_id.active or self.env.user not in schedule.store_id.sudo().member_ids:
                continue
            try:
                version, pack = schedule._runnable()
                check_pack_admission(self.env, schedule.enabled_by_id, schedule.store_id, pack, version)
                targets = checked(schedule._targets)
            except ControlError:
                continue  # a pack that is off, an asset that no longer validates: nothing of it is offered
            for target, run, attempt in targets:
                if run.status == 'waiting_answer' and run.question_id.state == 'open':
                    continue
                items.append({'schedule_ref': schedule.public_id, 'store_ref': schedule.store_id.public_id, 'workflow': schedule.name,
                              'pack_id': pack.pack_id, 'version_ref': version.public_id, 'kind': schedule.kind, 'target': target,
                              'prepare': schedule.prepare or None, 'subject': rules.subject_for(schedule.kind, schedule.subject, target),
                              'timezone': schedule.store_id.timezone, 'attempt': attempt, 'run_ref': run.public_id or None})
        return items

    @atomic
    def _start(self, target, key):
        """The run of one due target: the one that has not ended, or a new one. Never two for the same target at once."""
        role(self.env, 'worker')
        schedule = self._scope(active=True)
        identifier(key)
        schedule._lock()
        if not schedule.enabled:
            raise ControlError('schedule_not_enabled')
        checked(rules.check_target, schedule.kind, target)
        version, _pack = schedule._runnable()
        found = [(run, attempt) for due, run, attempt in checked(schedule._targets) if due == target]
        if not found:
            raise ControlError('schedule_target_not_due')
        run, attempt = found[0]
        if run:
            return run.with_env(self.env)
        run = self.env['smb.pack.run']._new_scheduled(schedule, version, rules.subject_for(schedule.kind, schedule.subject, target), target, attempt)
        schedule._event('pack.schedule.run', {'schedule_ref': schedule.public_id, 'run_ref': run.public_id, 'target': target, 'attempt': attempt})
        return run

    # --- made and switched by a manager --------------------------------------------------------------------------------

    @api.model
    @atomic
    def _new(self, version, subject, kind, minutes, prepare, key):
        role(self.env, 'manager')
        version = version.with_env(self.env)._validate_pack_asset()
        if version.publication_kind != 'published_asset':
            raise ControlError('published_asset_required')
        pack = require_pack(self.env, version.definition['pack_id'])
        prepare = prepare or ''
        checked(rules.check_rule, kind, minutes)
        if prepare and (not isinstance(prepare, str) or prepare not in BUNDLES.preparations(installed_modules(self.env))
                        or kind != rules.BUSINESS_DAY_CLOSE):
            raise ControlError('schedule_rule_invalid', 422)
        fixed = checked(rules.fixed_fields, kind, pack.subject_fields)
        if not isinstance(subject, dict) or set(subject) != set(fixed) or any(not isinstance(value, str) for value in subject.values()):
            raise ControlError('invalid_subject', 422)
        for value in subject.values():
            identifier(value)
        store = version.store_id
        # The pack checks the subject of a run, so it is asked about the run of today.
        probe = checked(rules.subject_for, kind, subject, fields.Date.context_today(self.with_context(tz=store.timezone)).isoformat())
        handler(SUBJECT_CHECKS, pack.pack_id)(self.env, store, probe)
        cached, kh, rh = lookup(self.env, 'schedule.new', key, [version.public_id, subject, kind, minutes, prepare])
        if cached:
            return self.search([('public_id', '=', cached.response_payload['schedule_ref'])], limit=1)._scope()
        existing = self.search([('version_id', '=', version.id), ('subject_hash', '=', digest(subject))], limit=1)
        if existing:
            return existing._scope()
        schedule = self._make(store, {'name': version.name, 'version_id': version.id, 'pack_ref': pack.pack_id, 'subject': subject,
                                      'subject_hash': digest(subject), 'kind': kind, 'minutes': minutes, 'prepare': prepare or False,
                                      'enabled': False})
        remember(self.env, store, 'schedule.new', kh, rh, {'schedule_ref': schedule.public_id})
        schedule._event('pack.schedule.created', {'schedule_ref': schedule.public_id, 'version_ref': version.public_id, 'kind': kind,
                                                 'minutes': minutes, 'prepare': prepare or None})
        return schedule

    def _switch(self, on, key):
        role(self.env, 'manager')
        schedule = self._scope(active=True)
        identifier(key)
        schedule._lock()
        if schedule.enabled == on:
            return schedule
        if on:
            version, pack = schedule._runnable()
            check_pack_admission(self.env, self.env.user, schedule.store_id, pack, version)
            # Days and slots that ended before this moment are never due: switching on does not catch up.
            schedule._set({'enabled': True, 'enabled_at': now(self.env), 'enabled_by_id': self.env.uid})
        else:
            schedule._set({'enabled': False})
        schedule._event('pack.schedule.enabled' if on else 'pack.schedule.disabled', {'schedule_ref': schedule.public_id})
        return schedule

    @atomic
    def _enable(self, key):
        return self._switch(True, key)

    @atomic
    def _disable(self, key):
        return self._switch(False, key)

    def action_enable(self):
        self._enable(f'schedule-on:{self.public_id}:{self.env.uid}')
        return True

    def action_disable(self):
        self._disable(f'schedule-off:{self.public_id}:{self.env.uid}')
        return True

    def _as_payload(self):
        schedule = self._scope()
        return {'schedule_ref': schedule.public_id, 'workflow': schedule.name, 'version_ref': schedule.version_id.public_id,
                'pack_id': schedule.pack_ref, 'subject': schedule.subject, 'kind': schedule.kind, 'minutes': schedule.minutes,
                'prepare': schedule.prepare or None, 'enabled': schedule.enabled}


class ScheduledPackRun(models.Model):
    _inherit = 'smb.pack.run'

    schedule_id = fields.Many2one('smb.pack.schedule', readonly=True, ondelete='restrict', check_company=True, index=True)
    schedule_target = fields.Char(readonly=True)
    schedule_attempt = fields.Integer(readonly=True)

    _schedule_attempt_unique = models.Constraint('UNIQUE(schedule_id, schedule_target, schedule_attempt)',
                                                 'This schedule already has this run of this target.')

    @api.model
    def _new_scheduled(self, schedule, version, subject, target, attempt):
        """The run a schedule starts. The caller is a worker of the store and has checked that the target is due."""
        role(self.env, 'worker')
        pack, store = self._checked_subject(version, subject)
        check_pack_admission(self.env, schedule.enabled_by_id, store, pack, version)
        run = self._open(store, version, pack, subject, {'schedule_id': schedule.id, 'schedule_target': target,
                                                        'schedule_attempt': attempt, 'requested_by_id': schedule.enabled_by_id.id})
        return run


class ScheduledCompilation(models.Model):
    _inherit = 'smb.agent.compilation'

    @atomic
    def _publish(self):
        if not self._is_pack():
            return super()._publish()
        draft = self.revision_id.definition_id
        before = draft.published_version_id
        version = super()._publish()
        schedules = self.env['smb.pack.schedule'].sudo()
        if version != before:
            for schedule in schedules.search([('version_id.compilation_id.revision_id.definition_id', '=', draft.id), ('version_id', '!=', version.id)]):
                schedule._set({'version_id': version.id, 'name': version.name})
                schedule.with_env(self.env)._event('pack.schedule.moved', {'schedule_ref': schedule.public_id, 'version_ref': version.public_id})
        self._schedule_of_template(draft, version)
        return version

    def _schedule_of_template(self, draft, version):
        """A delivered workflow gets the schedule its template names, switched off, for the subject its evidence run had."""
        shipped = delivered.REGISTRY.get(draft.workflow_ref) if draft.workflow_ref else None
        evidence = version.pack_evaluation_run_id
        if shipped is None or not evidence:
            return
        pack = require_pack(self.env, shipped.pack_id)
        kind, minutes, prepare = shipped.schedule.kind, shipped.schedule.minutes, shipped.schedule.prepare
        subject = {name: evidence.subject[name] for name in checked(rules.fixed_fields, kind, pack.subject_fields)}
        self.env['smb.pack.schedule']._new(version, subject, kind, minutes, prepare, f'workflow-schedule:{version.public_id}')
