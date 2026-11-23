from odoo.addons.agentic_smb.api.registries import ALERT_ACTIONS
from odoo.addons.agentic_smb.api.registries import DecisionSource, decision_source
from odoo.fields import Domain

from ..pos_sales_rules import blocking_lines
from .pos_sales import ORDER


@decision_source('pos.unmapped_product')
class UnmappedProductSource(DecisionSource):
    model = ORDER

    def _decision_cards(self, domain=()):
        orders = self.env[ORDER].search(Domain('readiness', '=', 'mapping_required') & Domain(domain), order='id')
        mapped = {connection.id: connection._pos_mapped_codes() for connection in orders.connection_id}
        seen = set()
        for order in orders:
            connection = order.connection_id
            for code, title in blocking_lines(order.snapshot, mapped[connection.id]):
                ref = f'{connection.public_id}:{code}'
                if not code or ref in seen:
                    continue
                seen.add(ref)
                yield self._make_card(order, source_ref=ref, question=f'{title}의 POS 상품 코드를 연결해 주세요.',
                                      reason=f'{connection.name}에 상품 코드 {code}의 대응이 없습니다.',
                                      impact='상품을 연결하면 보류 중인 주문을 다시 확인할 수 있습니다.',
                                      evidence=(order.public_id,), actions=ALERT_ACTIONS, status='open')

    def _decision_card(self, source_ref):
        connection, _, _ = source_ref.partition(':')
        return next((card for card in self._decision_cards([('connection_id.public_id', '=', connection)])
                     if card.source_ref == source_ref), None)
