from datetime import datetime, timedelta

from odoo import Command, api, fields, models
from odoo.fields import Domain

from odoo.addons.agentic_smb.api.records import ControlError, atomic, identifier, lookup, now, remember

from ..accountant_rules import check_period
from .accountant_export import accountant_stores, accountant_today, check_accountant_role
from .accountant_format import accountant_layout

_SCOPES = {'accounting': {'accounting'}, 'work': {'work'}, 'both': {'accounting', 'work'}}


class AccountantGrant(models.Model):
    _name = 'smb.accountant.grant'
    _inherit = 'smb.control.record'
    _description = '세무사 자료 접근 기록'
    _order = 'id desc'

    partner_id = fields.Many2one('res.partner', required=True, readonly=True, check_company=True, ondelete='restrict')
    scope = fields.Selection([('accounting', '회계'), ('work', '근무'), ('both', '회계와 근무')], required=True, readonly=True)
    start = fields.Date(required=True, readonly=True, string='자료 시작일')
    end = fields.Date(required=True, readonly=True, string='자료 종료일')
    expires_at = fields.Datetime(required=True, readonly=True, index=True, string='접근 기한')
    status = fields.Selection([('active', '사용 중'), ('revoked', '철회'), ('expired', '기한 지남')], required=True, readonly=True)
    granted_by_id = fields.Many2one('res.users', required=True, readonly=True, ondelete='restrict')
    revoke_reason = fields.Char(readonly=True, string='철회 이유')
    format_id = fields.Many2one('smb.data.format', readonly=True, check_company=True, ondelete='restrict', string='열 구성')
    layout = fields.Json(readonly=True)

    def _access_domain(self, operation):
        domain = super()._access_domain(operation)
        if operation == 'read' and not self.env.su and not domain.is_false():
            return domain & Domain('store_id', 'in', accountant_stores(self.env, ('R1',)).ids)
        return domain

    @api.model
    @atomic
    def _grant(self, store, partner, scope, start, end, expires_at, key, *, fmt=None):
        store = store.with_env(self.env)
        check_accountant_role(store, ('R1',))
        partner = partner.with_env(self.env)
        partner.ensure_one()
        partner.check_access('read')
        at = now(self.env)
        if (scope not in _SCOPES or not isinstance(expires_at, datetime) or expires_at.tzinfo is not None
                or not at < expires_at <= at + timedelta(days=365)
                or not partner.active or (partner.company_id and partner.company_id != store.company_id)):
            raise ControlError('accountant_grant_invalid', 422)
        if scope != 'accounting' and 'agentic_smb_accountant_work' not in self.env.registry._init_modules:
            raise ControlError('accountant_work_export_unavailable', 422)
        fmt = fmt.with_env(self.env) if fmt else self.env['smb.data.format']
        layout = accountant_layout(fmt, store)
        try:
            check_period(start, end, accountant_today(store))
        except ValueError as error:
            raise ControlError(str(error), 422) from error
        route = 'accountant.grant:' + store.public_id
        request = [partner.id, scope, start.isoformat(), end.isoformat(), expires_at.isoformat()]
        if fmt:
            request.append(fmt.id)
        cached, kh, rh = lookup(self.env, route, key, request)
        if cached:
            return self.search([('public_id', '=', cached.response_payload['grant_ref'])], limit=1)._scope()
        self._portal_user(store, partner)
        record = self._make(store, {'partner_id': partner.id, 'scope': scope, 'start': start, 'end': end,
            'expires_at': expires_at, 'status': 'active', 'granted_by_id': self.env.uid, 'format_id': fmt.id, 'layout': layout})
        record._event('accountant.granted', {'grant_ref': record.public_id, 'scope': scope, 'from': start.isoformat(), 'to': end.isoformat()})
        remember(self.env, store, route, kh, rh, {'grant_ref': record.public_id})
        return record

    def _portal_user(self, store, partner):
        partner = partner.sudo()
        partner.lock_for_update(allow_referencing=True)
        users = partner.with_context(active_test=False).user_ids
        if users.filtered(lambda user: not user.share):
            raise ControlError('accountant_portal_account_required', 422)
        user = users.filtered(lambda user: user.active and user.has_group('base.group_portal'))[:1]
        if user:
            return user
        if not partner.email:
            raise ControlError('accountant_portal_email_required', 422)
        entry = self._portal_entry(store, partner)
        entry._assert_user_email_uniqueness()
        user = entry.user_id.sudo() or entry._create_user()
        user.write({'active': True, 'group_ids': [Command.link(self.env.ref('base.group_portal').id),
                                                  Command.unlink(self.env.ref('base.group_public').id)]})
        return user

    def _portal_entry(self, store, partner):
        return self.env['portal.wizard'].sudo().with_company(store.company_id).create(
            {'partner_ids': [Command.set(partner.ids)]}).user_ids

    def action_portal_invite(self):
        grant = self._scope(active=True)
        check_accountant_role(grant.store_id, ('R1',))
        grant._lock()
        if grant.status != 'active' or grant.expires_at <= now(self.env):
            raise ControlError('accountant_grant_expired', 403)
        grant._portal_user(grant.store_id, grant.partner_id)
        grant._portal_entry(grant.store_id, grant.partner_id).action_invite_again()
        return {'type': 'ir.actions.client', 'tag': 'display_notification',
                'params': {'message': self.env._('세무사에게 포털 초대를 보냈습니다.'), 'type': 'success'}}

    @atomic
    def _revoke(self, reason):
        record = self._scope(active=True)
        check_accountant_role(record.store_id, ('R1',))
        record._lock()
        if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 300:
            raise ControlError('accountant_revoke_reason_required', 422)
        if record.status == 'active':
            record._set({'status': 'revoked', 'revoke_reason': reason.strip()})
            record._event('accountant.revoked', {'grant_ref': record.public_id, 'reason': reason.strip()})
        return record

    @api.model
    def _expire_lapsed(self):
        if not self.env.su:
            raise ControlError('role_forbidden', 403)
        candidates = self.search([('status', '=', 'active'), ('expires_at', '<=', now(self.env))], limit=100)
        for record in candidates:
            record._lock()
            if record.status == 'active':
                record._set({'status': 'expired'})
                record._event('accountant.expired', {'grant_ref': record.public_id})

    @api.model
    def _portal_grants(self):
        user = self.env.user
        if not user.share or not user.has_group('base.group_portal'):
            return self.browse()
        return self.sudo().search([('partner_id', '=', user.partner_id.id), ('status', '=', 'active'),
                                   ('expires_at', '>', now(self.env)), ('store_id.active', '=', True)], limit=100)

    @api.model
    @atomic
    def _download(self, reference, start=None, end=None, scope='accounting'):
        user = self.env.user
        if not user.share or not user.has_group('base.group_portal'):
            raise ControlError('accountant_grant_not_found', 404)
        grant = self.sudo().search([('public_id', '=', identifier(reference)), ('partner_id', '=', user.partner_id.id),
                                    ('store_id.active', '=', True)], limit=1)
        if not grant or grant.status == 'revoked':
            raise ControlError('accountant_grant_not_found', 404)
        grant._lock()
        if grant.status == 'revoked':
            raise ControlError('accountant_grant_not_found', 404)
        if grant.status != 'active' or grant.expires_at <= now(self.env):
            raise ControlError('accountant_grant_expired', 403)
        start = start or grant.start
        end = end or grant.end
        if scope not in _SCOPES or not _SCOPES[scope] <= _SCOPES[grant.scope] or not grant.start <= start <= end <= grant.end:
            raise ControlError('accountant_grant_outside_scope', 403)
        data = self.env['smb.accountant.export']._build_archive(grant.store_id, start, end, scope, grant.layout or None)
        grant._event('accountant.downloaded', {'grant_ref': grant.public_id, 'checksum': data['checksum'],
                                               'company_id': grant.company_id.id, 'scope': scope})
        return data
