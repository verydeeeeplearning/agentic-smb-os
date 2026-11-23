from odoo import api, models
from odoo.exceptions import AccessError

from odoo.addons.agentic_smb.api.records import atomic


class BoundSupplierInfo(models.Model):
    _inherit = 'product.supplierinfo'

    def _check_replenishment_terms_write(self):
        if not self.env.su and self.env['smb.replenishment.environment'].sudo().search_count([
            ('supplierinfo_id', 'in', self.ids), ('active', '=', True)], limit=1):
            raise AccessError(self.env._('재고 보충에 연결된 거래 조건은 보충 설정에서 고치세요.'))

    def write(self, values):
        if set(values).intersection({'partner_id', 'company_id', 'product_id', 'product_tmpl_id', 'currency_id',
                                     'uom_id', 'min_qty', 'price', 'date_start', 'date_end', 'discount'}):
            self._check_replenishment_terms_write()
        return super().write(values)

    @api.ondelete(at_uninstall=False)
    def _protect_replenishment_supplier_terms(self):
        self._check_replenishment_terms_write()


class BoundOrderpoint(models.Model):
    _inherit = 'stock.warehouse.orderpoint'

    def _check_replenishment_orderpoint(self):
        bindings = self.env['smb.replenishment.environment'].sudo()
        for point in self.filtered(lambda row: row.active and row.trigger == 'auto'):
            if bindings.search_count([('product_id', '=', point.product_id.id), ('warehouse_id', '=', point.warehouse_id.id),
                                      ('mode', '=', 'customer_erp'), ('active', '=', True)], limit=1):
                raise AccessError(self.env._('재고 보충 Agent를 사용하는 상품은 같은 창고에서 자동 재주문점을 만들 수 없습니다.'))

    @api.model_create_multi
    @atomic
    def create(self, values_list):
        rows = super().create(values_list)
        rows._check_replenishment_orderpoint()
        return rows

    @atomic
    def write(self, values):
        outcome = super().write(values)
        if set(values).intersection({'trigger', 'warehouse_id', 'location_id', 'product_id', 'active'}):
            self._check_replenishment_orderpoint()
        return outcome
