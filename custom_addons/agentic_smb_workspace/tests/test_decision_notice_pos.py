from unittest import SkipTest

from odoo.addons.agentic_smb.api.registries import get_decision_source
from odoo.addons.agentic_smb_pos_sales.tests.common import PosSalesCommon, order, orders_envelope, retail_orders
from odoo.orm.registry import Registry
from odoo.tests import tagged
from odoo.tests.common import get_db_name


@tagged('-at_install', 'post_install')
class TestDecisionNoticePos(PosSalesCommon):
    @classmethod
    def setUpClass(cls):
        if 'smb.pos.sales.order' not in Registry(get_db_name()):
            raise SkipTest('POS 모듈을 함께 설치했을 때 실행합니다.')
        super().setUpClass()

    def test_mapping_a_real_order_code_clears_that_store_managers_activity(self):
        before = self.env['mail.mail'].sudo().search_count([])
        self.ingest_orders(orders_envelope(retail_orders() + [order('005', [(0, 1)])]))
        notices = self.env['smb.decision.notice'].sudo()
        notices._reconcile()
        ref = self.connection.public_id + ':SKU-WATER-500'
        cards = notices.search([('source_kind', '=', 'pos.unmapped_product'), ('store_id', '=', self.store.id),
                                ('user_id', '=', self.owner.id)])
        self.assertEqual(len(cards), 3)
        notice = cards.filtered(lambda record: record.source_ref == ref)
        self.assertEqual((notice.user_id, len(notice.activity_ids)), (self.owner, 1))
        scoped = get_decision_source(self.connection.with_user(self.outsider).env, 'pos.unmapped_product')
        self.assertEqual(list(scoped._decision_cards([('connection_id', '=', self.connection.id)])), [])
        self.map_code('SKU-WATER-500')
        notices._reconcile()
        self.assertFalse(notice.activity_ids)
        self.assertEqual(notice.with_user(self.owner).action_open_source()['res_model'], 'smb.pos.sales.order')
        self.assertEqual(self.env['mail.mail'].sudo().search_count([]), before)
