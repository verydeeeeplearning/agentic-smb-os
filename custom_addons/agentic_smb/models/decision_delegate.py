from datetime import datetime, timezone
from uuid import uuid4

from odoo import api, fields, models
from odoo.exceptions import UserError

from .. import decision_limits
from ..decision_card_contract import local_date
from ..decision_messages import MESSAGES
from .control_record import BigEpoch, ControlError, atomic, iso, lookup, money, now, remember
from .decision_source import decision_sources, get_decision_source


class DecisionDelegate(models.Model):
    _name = 'smb.decision.delegate'
    _inherit = 'smb.control.record'
    _description = '결정 위임'
    _rec_name = 'grantee_id'
    _order = 'create_date desc, id desc'

    grantor_id = fields.Many2one('res.users', required=True, readonly=True, ondelete='restrict', string='위임한 사람')
    grantee_id = fields.Many2one('res.users', required=True, readonly=True, ondelete='restrict', string='대신 결정할 사람')
    source_kind = fields.Selection(selection='_delegable_sources', required=True, readonly=True, string='결정 종류')
    scope = fields.Selection(decision_limits.SCOPES, required=True, readonly=True, string='금액 기준')
    amount_limit_minor = BigEpoch(required=True, readonly=True, string='한도(원)')
    valid_from = fields.Datetime(required=True, readonly=True, string='시작')
    valid_until = fields.Datetime(required=True, readonly=True, string='끝')
    status = fields.Selection([('active', '유효'), ('revoked', '종료')], required=True, readonly=True, string='상태')
    revision = fields.Integer(required=True, readonly=True)
    revoked_at = fields.Datetime(readonly=True, string='종료 일시')

    _period_valid = models.Constraint('CHECK(valid_from < valid_until)', 'The delegation period must be valid.')
    _amount_nonnegative = models.Constraint('CHECK(amount_limit_minor >= 0)', 'The decision limit must be nonnegative.')

    @api.model
    def _delegable_sources(self):
        labels = {'replenishment.purchase': '발주 승인'}
        return [(source.kind, labels.get(source.kind, source.kind))
                for source in decision_sources(self.env) if source.delegable]

    @api.model
    def _owner_at(self, user, store):
        try:
            self.env['smb.job.function']._require(user, store, ('owner',), 'decide')
        except ControlError:
            return False
        return True

    @api.model
    def _eligible_grantee(self, user, store, source):
        user = user.sudo()
        service_groups = self.env.ref('agentic_smb.privilege_smb_service').sudo().group_ids
        if not (user.active and not user.share and not user.login.startswith('svc_')
                and store.company_id in user.company_ids and user in store.sudo().member_ids
                and not (user.all_group_ids & service_groups)):
            return False
        function = getattr(source, 'required_function', None)
        if not function:
            return user.has_group('agentic_smb.group_smb_manager')
        try:
            self.env['smb.job.function']._require(user, store, (function,), 'decide')
        except ControlError:
            return False
        return True

    @api.model
    @atomic
    def _grant(self, store, grantee, source_kind, scope, limit_minor, start, end, key):
        store = store.with_env(self.env)
        store.ensure_one()
        grantee = grantee.sudo().exists()
        grantee.ensure_one()
        if (store.company_id not in self.env.companies or not store.active
                or not self._owner_at(self.env.user, store)):
            raise ControlError('role_forbidden', 403)
        store.check_access('read')
        try:
            registered = get_decision_source(self.env, source_kind)
        except (KeyError, TypeError) as error:
            raise ControlError('decision_source_not_delegable', 422) from error
        if not registered.delegable:
            raise ControlError('decision_source_not_delegable', 422)
        if not self._eligible_grantee(grantee, store, registered):
            raise ControlError('decision_delegate_grantee', 403)
        try:
            decision_limits.within(scope, limit_minor, 0, 0)
            start, end = fields.Datetime.to_datetime(start), fields.Datetime.to_datetime(end)
        except (ValueError, TypeError) as error:
            code = str(error)
            raise ControlError(code if code in ('decision_scope_required', 'invalid_amount') else 'decision_delegate_period', 422) from error
        if not decision_limits.valid_period(start, end):
            raise ControlError('decision_delegate_period', 422)
        route = 'decision_delegate.grant'
        cached, kh, rh = lookup(self.env, route, key,
                                [store.public_id, grantee.id, source_kind, scope, limit_minor, iso(start), iso(end)])
        if cached:
            return self.search([('public_id', '=', cached.response_payload['delegate_ref'])], limit=1)._scope()
        record = self._make(store, {
            'grantor_id': self.env.uid, 'grantee_id': grantee.id, 'source_kind': source_kind,
            'scope': scope, 'amount_limit_minor': limit_minor, 'valid_from': start, 'valid_until': end,
            'status': 'active', 'revision': 1,
        })
        remember(self.env, store, route, kh, rh, {'delegate_ref': record.public_id})
        record._event('decision_delegate.granted', {'delegate_ref': record.public_id, 'grantee_id': grantee.id,
                                                   'source_kind': source_kind, 'scope': scope, 'amount_limit_minor': str(limit_minor)})
        return record

    @atomic
    def _revoke(self, expected_revision):
        self.ensure_one()
        store = self.sudo().store_id
        if store.company_id not in self.env.companies or not self._owner_at(self.env.user, store):
            raise ControlError('role_forbidden', 403)
        record = self._scope()
        record._lock()
        if record.status == 'revoked':
            return record
        if type(expected_revision) is not int or expected_revision != record.revision:
            raise ControlError('revision_conflict')
        record._set({'status': 'revoked', 'revision': record.revision + 1, 'revoked_at': now(self.env)})
        record._event('decision_delegate.revoked', {'delegate_ref': record.public_id})
        return record

    def _allows(self, user, source_kind, amount_minor, day_total_minor, at):
        grant = self.sudo()
        if not grant or grant.status != 'active' or grant.grantee_id != user or grant.source_kind != source_kind:
            raise ControlError('decision_delegate_required', 403)
        if not decision_limits.active_at(grant.valid_from, grant.valid_until, at):
            raise ControlError('decision_delegate_period', 403)
        if not self._eligible_grantee(user, grant.store_id, get_decision_source(self.env, source_kind)):
            raise ControlError('decision_delegate_grantee', 403)
        if not self._owner_at(grant.grantor_id, grant.store_id):
            raise ControlError('decision_delegate_grantor_revoked', 403)
        if not decision_limits.within(grant.scope, grant.amount_limit_minor, amount_minor, day_total_minor):
            raise ControlError('decision_delegate_limit', 403)
        return grant

    def action_revoke(self):
        self.ensure_one()
        self.check_access('read')
        try:
            self._revoke(self.revision)
        except ControlError as error:
            raise UserError(MESSAGES.get(error.code, self.env._('위임을 끝낼 수 없습니다.'))) from error
        return True


class DecisionDayTotal(models.Model):
    _name = 'smb.decision.day.total'
    _inherit = 'smb.control.record'
    _description = '사업장 결정 금액의 하루 합계'

    kind = fields.Selection([('purchase', '발주')], required=True, readonly=True)
    business_date = fields.Date(required=True, readonly=True)
    amount_minor = BigEpoch(required=True, readonly=True)
    revision = fields.Integer(required=True, readonly=True)

    _store_kind_unique = models.Constraint('UNIQUE(store_id, kind)', 'There is one total per store and kind.')
    _amount_nonnegative = models.Constraint('CHECK(amount_minor >= 0)', 'The daily total must be nonnegative.')

    @api.model
    def _amount_at(self, store, kind, at):
        utc_at = at.replace(tzinfo=timezone.utc) if at.tzinfo is None else at
        day = local_date(utc_at, store.timezone)
        total = self.sudo().search([('store_id', '=', store.id), ('kind', '=', kind), ('business_date', '=', day)], limit=1)
        return total.amount_minor or 0

    @api.model
    def _lock_day(self, store, kind, at):
        if kind != 'purchase' or not isinstance(at, datetime):
            raise ControlError('decision_day_invalid', 422)
        utc_at = at.replace(tzinfo=timezone.utc) if at.tzinfo is None else at
        day = local_date(utc_at, store.timezone)
        model = self.sudo()
        total = model.search([('store_id', '=', store.id), ('kind', '=', kind)], limit=1)
        if not total:
            return model._make(store, {'kind': kind, 'business_date': day, 'amount_minor': 0, 'revision': 1})
        total._lock()
        if day < total.business_date:
            raise ControlError('decision_day_conflict')
        if day > total.business_date:
            total._set({'business_date': day, 'amount_minor': 0, 'revision': total.revision + 1})
        return total

    @api.model
    @atomic
    def _add(self, store, kind, amount_minor, at):
        total = self._lock_day(store, kind, at)
        total._increment(amount_minor)
        return total

    def _increment(self, amount_minor):
        if type(amount_minor) is not int or amount_minor < 0:
            raise ControlError('invalid_amount', 422)
        updated = money(str(self.amount_minor + amount_minor), zero=True)
        self._set({'amount_minor': updated, 'revision': self.revision + 1})


class DecisionDelegateWizard(models.TransientModel):
    _name = 'smb.decision.delegate.wizard'
    _description = '결정 위임 만들기'

    store_id = fields.Many2one('smb.store', required=True, string='사업장')
    grantee_id = fields.Many2one('res.users', required=True, string='대신 결정할 사람')
    eligible_grantee_ids = fields.Many2many('res.users', compute='_compute_eligible_grantees')
    source_kind = fields.Selection(selection='_delegable_sources', required=True, string='결정 종류')
    scope = fields.Selection(decision_limits.SCOPES, required=True, string='금액 기준')
    amount_limit_minor = BigEpoch(required=True, string='한도(원)')
    valid_from = fields.Datetime(required=True, default=fields.Datetime.now, string='시작')
    valid_until = fields.Datetime(required=True, string='끝')
    scope_note = fields.Char(compute='_compute_scope_note')
    request_key = fields.Char(default=lambda self: str(uuid4()), required=True, readonly=True)

    @api.model
    def _delegable_sources(self):
        return self.env['smb.decision.delegate']._delegable_sources()

    @api.depends('store_id', 'source_kind')
    def _compute_eligible_grantees(self):
        delegates = self.env['smb.decision.delegate']
        for wizard in self:
            store = wizard.store_id
            eligible = self.env['res.users']
            if wizard.source_kind and store and store.company_id in self.env.companies and delegates._owner_at(self.env.user, store):
                source = get_decision_source(self.env, wizard.source_kind)
                eligible = store.sudo().member_ids.filtered(lambda user: delegates._eligible_grantee(user, store, source))
            wizard.eligible_grantee_ids = eligible

    @api.depends('scope')
    def _compute_scope_note(self):
        for wizard in self:
            wizard.scope_note = decision_limits.scope_hint(wizard.scope)

    def action_grant(self):
        self.ensure_one()
        self.check_access('read')
        try:
            self.env['smb.decision.delegate']._grant(self.store_id, self.grantee_id, self.source_kind, self.scope,
                                                    self.amount_limit_minor, self.valid_from, self.valid_until, self.request_key)
        except ControlError as error:
            raise UserError(MESSAGES.get(error.code, self.env._('위임을 만들 수 없습니다.'))) from error
        return {'type': 'ir.actions.act_window_close'}
