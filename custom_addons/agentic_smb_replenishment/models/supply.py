from uuid import uuid4

from odoo import fields, models

from odoo.addons.agentic_smb.api.records import ControlError, atomic, identifier, iso, lookup, money, now, remember, role
from .. import portfolio_contract as contract
from .budget import rule
from .replenishment import BOUNDARY, MAX_UNIT_PRICE, VIRTUAL

MANAGER = 'agentic_smb_replenishment.group_replenishment_manager'
OPTION = 'smb.replenishment.supplier.option'
NOTICE = 'smb.replenishment.supply.notice'
KINDS = [('out_of_stock', '품절'), ('delayed', '납기 지연'), ('restored', '공급 재개')]


class SupplyEnvironment(models.Model):
    _inherit = 'smb.replenishment.environment'

    supplier_option_ids = fields.One2many(OPTION, 'environment_id', readonly=True, string='대안 공급자 후보')
    supply_notice_ids = fields.One2many(NOTICE, 'environment_id', readonly=True, string='가상 공급 통지')

    def _supplier_candidates(self):
        """Existing supplier first, then registered alternatives, each with its latest supply status."""
        environment = self._scope()
        options = self.env[OPTION].search([('environment_id', '=', environment.id)], order='id')
        notices = self.env[NOTICE].search([('environment_id', '=', environment.id)], order='id')
        rows = [(environment.supplier_id.sudo(), environment.unit_price_minor, None, True)]
        rows += [(option.supplier_id.sudo(), option.unit_price_minor, option.lead_days, False) for option in options]
        candidates = []
        for supplier, price, lead_days, primary in rows:
            status, delay_days = rule(contract.supplier_status,
                [(notice.kind, notice.delay_days or None) for notice in notices if notice.supplier_id == supplier])
            candidates.append({'supplier_id': supplier.id, 'supplier_name': supplier.display_name, 'primary': primary,
                'unit_price_minor': price, 'lead_days': lead_days, 'status': status, 'delay_days': delay_days,
                'selectable': rule(contract.selectable, status, delay_days)})
        return candidates

    def _owned_by_caller(self):
        role(self.env, MANAGER)
        environment = self._validate(mode=VIRTUAL)
        if environment.owner_id != self.env.user:
            raise ControlError('replenishment_owner_required', 403)
        return environment


class SupplierOption(models.Model):
    _name = OPTION
    _inherit = 'smb.control.record'
    _description = 'Virtual alternative supplier candidate bound to one protected environment'
    _order = 'id'
    _rec_name = 'supplier_id'

    environment_id = fields.Many2one('smb.replenishment.environment', required=True, readonly=True, check_company=True,
                                     ondelete='restrict', string='가상 환경')
    supplier_id = fields.Many2one('res.partner', required=True, readonly=True, check_company=True,
                                  ondelete='restrict', string='대안 공급자')
    unit_price_minor = fields.Char(required=True, readonly=True, string='단가(KRW)')
    lead_days = fields.Integer(required=True, readonly=True, string='예상 납기(일)')

    _supplier_unique = models.Constraint('UNIQUE(environment_id,supplier_id)', 'This supplier is already a candidate.')

    def _set(self, values):
        raise ControlError('supply_record_is_immutable')

    @atomic
    def _add_candidate(self, environment, supplier, unit_price_minor, lead_days, key):
        environment = environment.with_env(self.env)._owned_by_caller()
        if getattr(supplier, '_name', None) != 'res.partner' or len(supplier) != 1:
            raise ControlError('invalid_supplier_option', 422)
        price = money(unit_price_minor)
        rule(contract.check_option, price, lead_days, MAX_UNIT_PRICE)
        supplier = supplier.sudo()
        # A virtual supplier must have no email, so no message can ever reach a real company.
        if supplier.company_id != environment.company_id or supplier.email:
            raise ControlError('supplier_option_scope', 403)
        cached, kh, rh = lookup(self.env, 'replenishment.supplier_option', key,
            [environment.public_id, supplier.id, unit_price_minor, lead_days])
        if cached:
            return self.search([('public_id', '=', cached.response_payload['option_ref'])], limit=1)._scope()
        environment._lock()
        if supplier == environment.supplier_id.sudo() or self.search_count([
                ('environment_id', '=', environment.id), ('supplier_id', '=', supplier.id)]):
            raise ControlError('supplier_option_exists')
        option = self._make(environment.store_id, {'environment_id': environment.id, 'supplier_id': supplier.id,
            'unit_price_minor': unit_price_minor, 'lead_days': lead_days})
        remember(self.env, option.store_id, 'replenishment.supplier_option', kh, rh, {'option_ref': option.public_id})
        option._event('replenishment.supplier_option_registered', {'environment_ref': environment.public_id,
            'option_ref': option.public_id, 'supplier_id': supplier.id, 'unit_price_minor': unit_price_minor,
            'lead_days': lead_days, 'boundary': dict(BOUNDARY)})
        return option


class VirtualSupplyNotice(models.Model):
    _name = NOTICE
    _inherit = 'smb.control.record'
    _description = 'Independent virtual supply notice; never a real supplier event'
    _order = 'id'

    environment_id = fields.Many2one('smb.replenishment.environment', required=True, readonly=True, check_company=True,
                                     ondelete='restrict', string='가상 환경')
    supplier_id = fields.Many2one('res.partner', required=True, readonly=True, check_company=True,
                                  ondelete='restrict', string='공급자')
    kind = fields.Selection(KINDS, required=True, readonly=True, string='통지 종류')
    delay_days = fields.Integer(readonly=True, string='지연 일수')
    external_ref = fields.Char(required=True, readonly=True, string='통지 참조')
    observed_at = fields.Datetime(required=True, readonly=True, string='기록 시각')
    source = fields.Selection([('virtual_input', '가상 입력')], required=True, readonly=True, default='virtual_input',
                              string='출처')

    _notice_unique = models.Constraint('UNIQUE(environment_id,external_ref)', 'This virtual supply notice already exists.')

    def _set(self, values):
        raise ControlError('supply_record_is_immutable')

    def _as_payload(self):
        notice = self._scope()
        return {'notice_ref': notice.public_id, 'environment_ref': notice.environment_id.public_id,
            'supplier_id': notice.supplier_id.id, 'kind': notice.kind, 'delay_days': notice.delay_days or None,
            'external_ref': notice.external_ref, 'observed_at': iso(notice.observed_at), 'source': notice.source,
            'real_supplier_event': False, 'boundary': dict(BOUNDARY)}

    @atomic
    def _record(self, environment, supplier, kind, delay_days, external_ref, key):
        environment = environment.with_env(self.env)._owned_by_caller()
        identifier(external_ref)
        rule(contract.validate_notice, kind, delay_days)
        known = [candidate['supplier_id'] for candidate in environment._supplier_candidates()]
        if getattr(supplier, '_name', None) != 'res.partner' or len(supplier) != 1 or supplier.id not in known:
            raise ControlError('supply_notice_supplier_scope', 403)
        cached, kh, rh = lookup(self.env, 'replenishment.supply_notice', key,
            [environment.public_id, supplier.id, kind, delay_days, external_ref])
        existing = self.search([('environment_id', '=', environment.id), ('external_ref', '=', external_ref)], limit=1)
        if existing:
            if (existing.supplier_id.id, existing.kind, existing.delay_days or None) != (supplier.id, kind, delay_days):
                raise ControlError('supply_notice_conflict')
            return existing
        environment._lock()
        notice = self._make(environment.store_id, {'environment_id': environment.id, 'supplier_id': supplier.id,
            'kind': kind, 'delay_days': delay_days or 0, 'external_ref': external_ref, 'observed_at': now(self.env)})
        if not cached:
            remember(self.env, notice.store_id, 'replenishment.supply_notice', kh, rh, {'notice_ref': notice.public_id})
        notice._event('replenishment.virtual_supply_notice', notice._as_payload())
        return notice


class SupplierOptionIntake(models.TransientModel):
    _name = 'smb.replenishment.supplier.option.intake'
    _description = 'Register one virtual alternative supplier candidate'

    environment_id = fields.Many2one('smb.replenishment.environment', required=True, string='가상 환경')
    supplier_id = fields.Many2one('res.partner', required=True, string='대안 공급자')
    unit_price_minor = fields.Char(required=True, default='1000', string='단가(KRW)')
    lead_days = fields.Integer(required=True, default=3, string='예상 납기(일)')
    request_key = fields.Char(required=True, default=lambda self: str(uuid4()))

    def action_register(self):
        self.ensure_one()
        self.env[OPTION]._add_candidate(self.environment_id, self.supplier_id, self.unit_price_minor,
                                   self.lead_days, self.request_key)
        return {'type': 'ir.actions.act_window_close'}


class VirtualSupplyNoticeIntake(models.TransientModel):
    _name = 'smb.replenishment.supply.notice.intake'
    _description = 'Record one virtual supply notice, without contacting any supplier'

    environment_id = fields.Many2one('smb.replenishment.environment', required=True, string='가상 환경')
    supplier_id = fields.Many2one('res.partner', required=True, string='공급자')
    kind = fields.Selection(KINDS, required=True, default='out_of_stock', string='통지 종류')
    delay_days = fields.Integer(string='지연 일수(납기 지연일 때만)')
    external_ref = fields.Char(required=True, default=lambda self: 'virtual-supply-' + uuid4().hex, string='통지 참조')
    request_key = fields.Char(required=True, default=lambda self: str(uuid4()))

    def action_register(self):
        self.ensure_one()
        self.env[NOTICE]._record(self.environment_id, self.supplier_id, self.kind,
                                 self.delay_days or None, self.external_ref, self.request_key)
        return {'type': 'ir.actions.act_window_close'}
