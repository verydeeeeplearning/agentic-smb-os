from datetime import timedelta

from odoo.addons.agentic_smb.api.records import ControlError, now
from odoo.addons.agentic_smb.api.registries import register_proposal
from odoo.addons.agentic_smb.api.registries import proposal_deadline as deadline


def _values(env, store, payload):
    env['smb.job.function']._require(env.user, store, ('purchasing', 'stock'), 'admit')
    environment = env['smb.replenishment.environment'].search([
        ('public_id', '=', payload['environment_ref']), ('store_id', '=', store.id), ('owner_id', '=', env.uid),
        ('active', '=', True)], limit=1)
    if not environment:
        raise ControlError('agent_proposal_target_unavailable', 404)
    environment = environment._validate()
    until = deadline(payload['deadline'])
    if until <= now(env) + timedelta(hours=environment._spec()['min_deadline_hours']):
        raise ControlError('invalid_replenishment_goal', 422)
    line = env['smb.replenishment.monitor.line'].search([('environment_id', '=', environment.id)], limit=1)
    if not line:
        raise ControlError('agent_proposal_target_unavailable', 404)
    return environment, str(payload['target_qty']), line.budget_minor, until


def label(env, store, payload):
    environment, quantity, budget, until = _values(env, store, payload)
    return env._('%(environment)s 재고를 %(quantity)s까지 보충할까요? 발주 한도 %(budget)s원.', environment=environment.name,
                 quantity=quantity, budget=budget)


def apply(env, store, payload, key):
    return env['smb.replenishment.task']._new(*_values(env, store, payload), key)


register_proposal('replenishment.goal', 'smb.replenishment.task', label, apply)
