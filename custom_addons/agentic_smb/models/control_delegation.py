from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError

from .. import pack_effect_view as display
from .control_record import BOUNDARY, ControlError, atomic, identifier, lookup, money, now, remember, role

MAX_NAMES, MAX_HOURS = 20, 720


def names(values):
    """A short list of identifiers: action keys or counterparty references."""
    if not isinstance(values, list) or not 1 <= len(values) <= MAX_NAMES:
        raise ControlError('invalid_delegation', 422)
    return [identifier(value) for value in values]


class SmbDelegation(models.Model):
    _name = 'smb.delegation'
    _inherit = 'smb.control.record'
    _description = 'I2 scoped synthetic delegation'

    grantor_id = fields.Many2one('res.users', required=True, readonly=True, ondelete='restrict')
    budget_id = fields.Many2one('smb.budget.account', required=True, readonly=True, ondelete='restrict', check_company=True)
    permitted_action_keys = fields.Json(required=True, readonly=True)
    allowed_counterparty_refs = fields.Json(required=True, readonly=True)
    amount_limit_minor = fields.Char(required=True, readonly=True)
    valid_from = fields.Datetime(required=True, readonly=True)
    valid_until = fields.Datetime(required=True, readonly=True)
    status = fields.Selection([('active', '유효'), ('revoked', '철회'), ('expired', '만료')], required=True, readonly=True)
    revision = fields.Integer(required=True, readonly=True)
    revoked_at = fields.Datetime(readonly=True)
    reason = fields.Char(readonly=True)

    _time_valid = models.Constraint('CHECK(valid_until > valid_from)', 'The delegation period must be valid.')

    @api.depends('budget_id.name', 'amount_limit_minor', 'valid_until')
    @api.depends_context('tz')
    def _compute_display_name(self):
        """A screen names a delegation by what it allows, not by its number. The budget name is read for display only."""
        for delegation in self:
            until = fields.Datetime.context_timestamp(delegation, delegation.valid_until) if delegation.valid_until else None
            delegation.display_name = display.describe_delegation(delegation.budget_id.sudo().name, delegation.amount_limit_minor, until)

    def _usable_for(self, tool_key, counterparty_ref, amount):
        """Raise unless the grantor's delegation lets ``tool_key`` send ``amount`` to ``counterparty_ref`` now.

        The spend goal and the approved effects of a tool pack both ask this one question, so they cannot judge a
        delegation differently: it must be active and inside its period, its grantor must still be a manager who can read
        the store, and the tool, the counterparty and the amount must be inside what the grantor allowed.
        """
        delegation = self
        if delegation.status != 'active' or not delegation.valid_from <= now(self.env) < delegation.valid_until:
            raise ControlError('delegation_required', 403)
        grantor = delegation.grantor_id.sudo()
        if (not grantor.active or grantor not in delegation.store_id.sudo().member_ids
                or delegation.company_id not in grantor.company_ids
                or not grantor.with_user(grantor).has_group('agentic_smb.group_smb_manager')):
            raise ControlError('grantor_permission_revoked', 403)
        try:
            delegation.store_id.with_user(grantor).with_context(allowed_company_ids=[delegation.company_id.id]).check_access('read')
        except AccessError as exc:
            raise ControlError('grantor_permission_revoked', 403) from exc
        if tool_key not in delegation.permitted_action_keys or counterparty_ref not in delegation.allowed_counterparty_refs:
            raise ControlError('delegation_scope', 403)
        if amount > int(delegation.amount_limit_minor):
            raise ControlError('delegation_limit', 403)

    @atomic
    def _grant(self, store, budget, action_keys, counterparties, amount_limit_minor, hours, key):
        """A manager lets the tools in ``action_keys`` act towards ``counterparties`` up to a limit, for a number of hours."""
        role(self.env, 'manager')
        store = store.with_user(self.env.user)
        store.ensure_one()
        store.check_access('read')
        budget = budget.with_env(self.env)._scope(active=True)
        if not store.active or store.company_id not in self.env.companies or budget.store_id != store:
            raise ControlError('store_unavailable', 403)
        action_keys, counterparties = names(action_keys), names(counterparties)
        limit = money(amount_limit_minor, zero=True)
        if type(hours) is not int or not 1 <= hours <= MAX_HOURS:
            raise ControlError('invalid_delegation', 422)
        cached, kh, rh = lookup(self.env, 'delegation.grant', key, [store.public_id, budget.public_id, action_keys, counterparties, amount_limit_minor, hours])
        if cached:
            return self.search([('public_id', '=', cached.response_payload['delegation_ref'])], limit=1)._scope()
        stamp = now(self.env)
        delegation = self._make(store, {
            'grantor_id': self.env.uid, 'budget_id': budget.id, 'permitted_action_keys': action_keys,
            'allowed_counterparty_refs': counterparties, 'amount_limit_minor': str(limit),
            'valid_from': stamp, 'valid_until': stamp + timedelta(hours=hours), 'status': 'active', 'revision': 1,
        })
        remember(self.env, store, 'delegation.grant', kh, rh, {'delegation_ref': delegation.public_id})
        delegation._event('delegation.granted', {'delegation_ref': delegation.public_id, 'budget_ref': budget.public_id,
                                                 'action_keys': action_keys, 'counterparty_refs': counterparties,
                                                 'amount_limit_minor': str(limit), 'hours': hours})
        return delegation

    def _revoke(self, expected_revision, reason):
        role(self.env, 'manager')
        delegation = self._scope()
        delegation._lock()
        if delegation.status == 'revoked':
            return delegation
        if type(expected_revision) is not int or expected_revision != delegation.revision or not isinstance(reason, str):
            raise ControlError('revision_conflict')
        delegation._set({'status': 'revoked', 'revision': delegation.revision + 1, 'revoked_at': now(self.env), 'reason': reason[:256]})
        delegation._event('delegation.revoked', {'delegation_ref': delegation.public_id})
        return delegation

    def action_revoke(self):
        self.ensure_one()
        self._revoke(self.revision, '사용자 철회')
        return True

    def _as_payload(self):
        record = self._scope()
        return {'delegation_ref': record.public_id, 'status': record.status, 'revision': record.revision,
                'budget_ref': record.budget_id.public_id, 'boundary': dict(BOUNDARY)}
