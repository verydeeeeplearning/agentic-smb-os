import logging
from uuid import uuid4

from odoo import api, fields, models
from odoo.exceptions import AccessError

from odoo.addons.agentic_smb.api.records import ControlError, atomic, identifier, now, role
from odoo.addons.agentic_smb.api.registries import register_flow_events
from odoo.addons.agentic_smb.api.schedule import due_targets

from ..flow_contract import check_trigger
from ..flow_trigger_rules import due_weekly
from .flow_builder import MODE

_LOG = logging.getLogger(__name__)


def incoming(env, store, name, subject):
    identifier(subject)
    triggers = env['smb.flow.trigger'].sudo().search([('store_id', '=', store.id), ('enabled', '=', True)])
    for trigger in triggers.filtered(lambda item: item.config['kind'] in ('data', 'upload') and item.config.get('event') == name):
        try:
            with env.cr.savepoint():
                trigger._run_target(subject)
        except (AccessError, ControlError) as error:
            _LOG.warning('workflow trigger %s stopped (%s)', trigger.public_id, type(error).__name__)


register_flow_events('agentic_smb_flow', incoming)


class FlowTrigger(models.Model):
    _name = 'smb.flow.trigger'
    _inherit = 'smb.control.record'
    _description = '업무 흐름 시작 조건'

    version_id = fields.Many2one('smb.agent.version', required=True, readonly=True, ondelete='restrict', check_company=True)
    requested_by_id = fields.Many2one('res.users', required=True, readonly=True, ondelete='restrict')
    config = fields.Json(required=True, readonly=True)
    enabled = fields.Boolean(readonly=True, default=False, index=True)
    activated_at = fields.Datetime(readonly=True)

    _one_for_version = models.Constraint('UNIQUE(version_id)', 'One trigger per published version.')

    @api.model
    @atomic
    def _install(self, version):
        role(self.env, 'manager')
        version = version.with_env(self.env)._validate_asset()
        if version.execution_mode != MODE or version.publication_kind != 'published_asset':
            raise ControlError('published_flow_required')
        draft = version.compilation_id.revision_id.definition_id
        existing = self.search([('version_id', '=', version.id)], limit=1)
        if existing:
            return existing
        old = self.search([('version_id.compilation_id.revision_id.definition_id', '=', draft.id), ('enabled', '=', True)])
        old._set({'enabled': False})
        config = check_trigger(version.definition['definition']['trigger'])
        return self._make(version.store_id, {'version_id': version.id, 'requested_by_id': self.env.uid, 'config': config, 'enabled': False})

    @atomic
    def _enable(self, enabled):
        role(self.env, 'manager')
        trigger = self._scope(active=True)
        trigger._lock()
        if type(enabled) is not bool:
            raise ControlError('flow_trigger_invalid', 422)
        if enabled and trigger.version_id.compilation_id.revision_id.definition_id.published_version_id != trigger.version_id:
            raise ControlError('published_flow_required')
        if enabled:
            self.env['smb.job.function']._require(self.env.user, trigger.store_id,
                [trigger.version_id.definition['definition']['owner_function']], 'admit')
        if trigger.enabled != enabled:
            updates = {'enabled': enabled, 'requested_by_id': self.env.uid}
            if enabled:
                updates['activated_at'] = now(self.env)
            trigger._set(updates)
            trigger._event('flow.trigger_changed', {'enabled': enabled, 'trigger_ref': trigger.public_id})
        return trigger

    @atomic
    def _run_target(self, target):
        identifier(target)
        trigger = self.with_user(self.requested_by_id).with_context(allowed_company_ids=[self.company_id.id])._scope(active=True)
        trigger._lock()
        version = trigger.version_id
        if not trigger.enabled or version.compilation_id.revision_id.definition_id.published_version_id != version:
            raise ControlError('flow_trigger_unavailable')
        return trigger.env['smb.flow.run']._new(version, 'live', {'kind': trigger.config['kind'], 'target': target,
            'trigger_ref': trigger.public_id}, trigger.public_id + ':' + target)

    def action_start(self):
        role(self.env, 'manager')
        trigger = self._scope(active=True)
        if trigger.config['kind'] not in ('button', 'time'):
            raise ControlError('flow_button_trigger_required')
        if not trigger.enabled or trigger.version_id.compilation_id.revision_id.definition_id.published_version_id != trigger.version_id:
            raise ControlError('flow_trigger_unavailable')
        target = str(uuid4())
        run = self.env['smb.flow.run']._new(trigger.version_id, 'live', {'kind': trigger.config['kind'], 'target': target,
            'trigger_ref': trigger.public_id}, trigger.public_id + ':' + target)._advance()
        return run._form()

    def _form(self):
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id,
                'views': [(False, 'form')], 'target': 'current', 'name': '업무 시작 조건'}

    def action_disable(self):
        return self._enable(False)._form()

    def action_enable(self):
        return self._enable(True)._form()

    @api.model
    def _cron_tick(self):
        at = now(self.env)
        runs = self.env['smb.flow.run'].sudo()
        for trigger in self.sudo().search([('enabled', '=', True), ('store_id.active', '=', True)]):
            config = trigger.config
            if config['kind'] != 'time':
                continue
            completed = set(runs.search([('trigger_id', '=', trigger.id)]).mapped('target_key'))
            if config['mode'] == 'weekly':
                targets = due_weekly(config, at, trigger.store_id.timezone, trigger.activated_at, completed)
            else:
                targets = due_targets(config['mode'], config['minutes'], at, trigger.store_id.timezone, trigger.activated_at, completed)
            for target in targets:
                try:
                    with self.env.cr.savepoint():
                        trigger._run_target(target)
                except (AccessError, ControlError) as error:
                    _LOG.warning('workflow trigger %s stopped (%s)', trigger.public_id, type(error).__name__)
        due = runs.search(['|', '|', ('status', '=', 'pending'), '&', ('status', '=', 'waiting'), '&', ('wait_for', '=', 'time'),
                           ('wait_until', '<=', at), '&', ('status', '=', 'waiting_answer'),
                           '|', ('question_id.state', '=', 'answered'), ('wait_for', '=', 'rule')],
                          limit=50, order='id')
        for run in due:
            try:
                with self.env.cr.savepoint():
                    run.with_user(run.requested_by_id).with_context(allowed_company_ids=[run.company_id.id])._advance()
            except (AccessError, ControlError) as error:
                _LOG.warning('workflow run %s stopped (%s)', run.public_id, type(error).__name__)
