import json
from datetime import timedelta
from uuid import uuid4

from odoo import fields, models
from odoo.exceptions import AccessError


class SmbSyntheticPosScenario(models.TransientModel):
    _name = 'smb.synthetic.pos.scenario'
    _description = 'Synthetic POS Scenario'

    connection_id = fields.Many2one('smb.connector.connection', required=True, ondelete='cascade')
    scenario = fields.Selection([
        ('duplicate', '동일 결제 3회 수신'),
        ('partial_refund', '결제 후 2,000원 취소·재수신'),
        ('refund_first', '취소·중복 취소가 결제보다 먼저 도착'),
        ('full_refund', '10,000원 전액 취소'),
    ], required=True, default='refund_first', string='확인할 순서')

    def action_run(self):
        self.ensure_one()
        self.check_access('read')
        if not self.env.user.has_group('agentic_smb.group_smb_manager'):
            raise AccessError(self.env._('Only store managers can inject synthetic events.'))
        connection = self.connection_id.with_env(self.env)
        connection.check_access('read')
        prefix = 'demo-' + uuid4().hex
        occurred_at = fields.Datetime.now().replace(microsecond=0)
        captured = {
            'schema_version': 1,
            'event_id': prefix + '-capture',
            'event_type': 'payment.captured',
            'external_store_id': connection.external_store_id,
            'order_id': prefix + '-order',
            'payment_id': prefix + '-payment',
            'currency': 'KRW',
            'amount_minor': '10000',
            'occurred_at': occurred_at.isoformat() + 'Z',
        }
        refunded = dict(
            captured,
            event_id=prefix + '-refund', event_type='refund.confirmed',
            refund_id=prefix + '-refund',
            amount_minor='10000' if self.scenario == 'full_refund' else '2000',
            occurred_at=(occurred_at + timedelta(seconds=60)).isoformat() + 'Z',
        )
        scenarios = {
            'duplicate': [captured, captured, captured],
            'partial_refund': [captured, refunded, refunded],
            'refund_first': [refunded, refunded, captured],
            'full_refund': [captured, refunded],
        }
        for index, event in enumerate(scenarios[self.scenario]):
            connection._ingest(
                json.dumps(event, ensure_ascii=False, separators=(',', ':')),
                f'{prefix}-delivery-{index}', str(uuid4()), f'{prefix}-request-{index}',
            )
        job = connection._reconcile(prefix + '-reconcile', str(uuid4()))
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._('합성 POS 대조 결과'),
            'res_model': 'smb.reconcile.job', 'res_id': job.id,
            'view_mode': 'form', 'target': 'current',
        }
