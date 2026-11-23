"""Provider orders and catalog items of one connection, the product mapping a store manager decides, and the projection
of a ready order into one confirmed sales order with its delivery, and the comparison of one business day of provider
orders with the sales orders they became.

The records say what the provider reported, which Odoo product a provider code means, why each order is or is not ready,
and which sales order an order became. A projection creates a sales order and moves stock once; it never creates an
invoice or an accounting entry, and nothing is reversed automatically when the provider later cancels or changes the order.
"""

from datetime import datetime, time, timedelta
from uuid import uuid4
from odoo.addons.agentic_smb.api.registries import emit_flow_event

import pytz
from odoo import Command, api, fields, models
from odoo.addons.agentic_smb.api.schedule import INTERVAL, describe_rule
from odoo.addons.agentic_smb.api.records import (ControlError, atomic, canonical, digest, identifier, iso, lookup, now,
                                                            remember, role)
from odoo.addons.agentic_smb.api.providers import REPORTED_FAILURES, timestamp
from odoo.addons.agentic_smb_rules.api import rule_observer
from odoo.exceptions import AccessError, UserError
from odoo.tools import float_compare

from .. import pos_sales_rules as rules

ITEM, ORDER, MAPPING, SYNC = 'smb.pos.sales.item', 'smb.pos.sales.order', 'smb.pos.sales.mapping', 'smb.pos.sales.sync'
RECEIPT, RECONCILE = 'smb.pos.sales.receipt', 'smb.pos.sales.reconcile'
MAPPING_SOURCE = 'pos_item_code'
FULFILMENT = [('immediate', '즉시 출고'), ('deferred', '출고 대기')]
READINESS = [('ready', '반영 가능'), ('mapping_required', '상품 대응 필요'), ('code_missing', '상품 코드 없음'),
             ('amount_review', '금액 확인 필요'), ('payment_review', '결제 확인 필요'), ('unsupported_price', '지원하지 않는 가격 종류'),
             ('no_lines', '품목 없음'), ('open', '진행 중인 주문'), ('cancelled', '취소된 주문')]
MESSAGES = {
    'product_not_mappable': '이 상품은 대응할 수 없습니다. 판매 가능한 물품이고, 이 사업장이 속한 회사에서 사용할 수 있는 상품이어야 합니다.',
    'invalid_item_code': '상품 코드는 앞뒤 공백 없이 1자에서 64자 사이여야 합니다.',
    'mapping_not_found': '현재 적용 중인 대응이 없습니다.',
    'role_forbidden': '이 작업은 사업장 관리자만 할 수 있습니다.',
    'store_unavailable': '이 사업장의 구성원이 아니거나 사업장을 사용할 수 없습니다.',
    'order_not_ready': '이 주문은 지금 판매 주문으로 반영할 수 없습니다. 반영 준비 상태와 상품 대응을 확인해야 합니다.',
    'currency_not_supported': '이 사업장이 속한 회사 통화가 원화(KRW)가 아니어서 반영할 수 없습니다.',
    'warehouse_required': '이 사업장이 속한 회사에 창고가 없어서 반영할 수 없습니다. 재고 앱에서 창고를 먼저 만들어야 합니다.',
    'projection_amount_mismatch': '만들어진 판매 주문의 합계가 공급자의 최종금액과 달라서 반영을 취소했습니다.',
    'projection_delivery_failed': '출고를 완료할 수 없어서 반영을 취소했습니다.',
    'projection_refused': 'Odoo가 판매 주문 또는 출고 처리를 거절해서 반영을 취소했습니다.',
    'invalid_business_date': '영업일이 올바르지 않습니다. 아직 시작하지 않은 날짜는 대조할 수 없습니다.',
    'order_sync_required': '이 연결에는 완료된 주문 수집이 없습니다. 주문을 먼저 수집해야 대조할 수 있습니다.',
    'invalid_fulfilment': '반영 정책은 즉시 출고 또는 출고 대기 중 하나여야 합니다.',
    'invalid_collect_interval': '당일 주기 수집의 간격은 5분에서 1,440분 사이여야 합니다.',
}


@rule_observer('agentic_smb_pos_sales', MAPPING_SOURCE)
def refresh_orders_after_mapping(rule):
    checked(rules.clean_code, rule.raw_term)
    product = rule.product_id
    if rule.status == 'confirmed' and (rule.match_kind != 'code' or not product.active or not product.sale_ok or product.type != 'consu'):
        raise ControlError('product_not_mappable', 422)
    domain = [('store_id', '=', rule.store_id.id)]
    if rule.source_ref:
        domain.append(('public_id', '=', rule.source_ref))
    connections = rule.env['smb.provider.connection'].sudo().search(domain, order='id')
    if rule.source_ref and not connections:
        raise ControlError('mapping_connection_invalid', 422)
    for connection in connections:
        try:
            connection._capability('orders')
        except ControlError:
            if rule.source_ref:
                raise
            continue
        connection._lock()
        connection._refresh_pos_readiness()
DIFFERENCES = {
    'not_projected': '완료된 주문이 판매 주문으로 반영되지 않았습니다',
    'amount_mismatch': '판매 주문 합계가 공급자의 최종금액과 다릅니다',
    'sale_order_not_confirmed': '판매 주문이 확정 상태가 아닙니다',
    'delivery_not_done': '출고된 수량이 주문 수량과 다릅니다',
    'review_pending': '반영 뒤에 생긴 변경을 아직 확인하지 않았습니다',
    'cancelled_after_projection': '공급자 주문은 취소되었으나 판매 주문은 확정 상태입니다',
    'source_incomplete': '이 영업일 전체를 포함하는 완료된 주문 수집이 없거나, 해결되지 않은 수집 문제가 있습니다',
}
SALE_CONTEXT = {'tracking_disable': True, 'mail_create_nosubscribe': True, 'mail_notrack': True, 'skip_backorder': True, 'skip_sms': True}


def explained(error):
    return UserError('%s (%s)' % (MESSAGES.get(error.code, '요청을 처리할 수 없습니다.'), error.code))


def carried_out(call, *args):
    """Call a server method for a screen. A refusal is raised again as a sentence a person can read."""
    try:
        return call(*args)
    except ControlError as error:
        raise explained(error) from error


def projector(env):
    """A projection is started by the store's service account or by a store manager, nobody else."""
    if not (env.user.has_group('agentic_smb.group_smb_operations_worker') or env.user.has_group('agentic_smb.group_smb_manager')):
        raise ControlError('role_forbidden', 403)


def checked(function, *args):
    try:
        return function(*args)
    except rules.RuleError as error:
        raise ControlError(error.code, 422) from error


class ProviderConnection(models.Model):
    _inherit = 'smb.provider.connection'

    pos_order_ids = fields.One2many(ORDER, 'connection_id', readonly=True)
    pos_item_ids = fields.One2many(ITEM, 'connection_id', readonly=True)
    pos_mapping_ids = fields.Many2many('smb.rule.alias', compute='_compute_pos_mappings', readonly=True)
    pos_partner_id = fields.Many2one('res.partner', readonly=True, ondelete='restrict', check_company=True, string='POS 사업장 고객')
    pos_fulfilment = fields.Selection(FULFILMENT, required=True, readonly=True, default='immediate', string='반영 정책')
    pos_collect_minutes = fields.Integer(readonly=True, string='당일 주기 수집 간격(분)')  # 0: the running day is not collected
    pos_collect_enabled_at = fields.Datetime(readonly=True, string='당일 주기 수집을 시작한 시각')
    pos_collect_slot = fields.Char(readonly=True)  # the slot of the last attempt
    pos_collect_text = fields.Char(compute='_compute_pos_collect_text', string='당일 주기 수집')

    @api.depends('pos_collect_minutes')
    def _compute_pos_collect_text(self):
        for record in self:
            minutes = record.pos_collect_minutes
            record.pos_collect_text = describe_rule(INTERVAL, minutes) if minutes else '꺼짐'

    @atomic
    def _set_pos_fulfilment(self, policy, key):
        """A manager says when the goods of the orders of this connection leave the stock. Orders that were projected
        before keep the policy they were projected with."""
        role(self.env, 'manager')
        record = self._scope(active=True)
        identifier(key)
        record._lock()
        if not isinstance(policy, str) or policy not in rules.FULFILMENT:
            raise ControlError('invalid_fulfilment', 422)
        if record.pos_fulfilment != policy:
            record._set({'pos_fulfilment': policy})
            record._event('pos_sales.fulfilment_changed', {'connection_ref': record.public_id, 'fulfilment': policy})
        return record

    def action_pos_defer(self):
        carried_out(self._set_pos_fulfilment, 'deferred', str(uuid4()))
        return True

    def action_pos_deliver_at_once(self):
        carried_out(self._set_pos_fulfilment, 'immediate', str(uuid4()))
        return True

    # --- the collection of the running business day ----------------------------------------------------------------------

    @atomic
    def _set_pos_collection(self, minutes, key):
        """A manager starts the collection of the running business day every ``minutes``, or stops it with 0."""
        role(self.env, 'manager')
        record = self._scope(active=True)
        identifier(key)
        record._lock()
        if type(minutes) is not int or minutes != 0:
            checked(rules.check_collect_minutes, minutes)
        if record.pos_collect_minutes != minutes:
            record._set({'pos_collect_minutes': minutes, 'pos_collect_enabled_at': now(self.env) if minutes else False,
                         'pos_collect_slot': False})
            record._event('pos_sales.collection_scheduled', {'connection_ref': record.public_id, 'every_minutes': minutes})
        return record

    def action_pos_collect_stop(self):
        carried_out(self._set_pos_collection, 0, str(uuid4()))
        return True

    def _pos_collect_slot_due(self, current):
        return rules.collection_due(current, self.pos_collect_minutes, self.pos_collect_enabled_at, self.pos_collect_slot or None)

    @api.model
    def _pos_collections_due(self):
        """The connections whose running business day a worker should collect now, for the stores it works for."""
        role(self.env, 'operations_worker')
        current, items = now(self.env), []
        for connection in self.search([('pos_collect_minutes', '>', 0)], order='id'):
            store = connection.store_id
            if not store.active or self.env.user not in store.sudo().member_ids:
                continue
            try:
                connection._enabled()
            except (ControlError, AccessError):
                continue  # an owner who left, a provider that is no longer registered: nothing of it is offered
            slot = connection._pos_collect_slot_due(current)
            if slot:
                items.append({'connection_ref': connection.public_id, 'store_ref': store.public_id, 'provider': connection.provider,
                              'slot': slot, 'every_minutes': connection.pos_collect_minutes, 'timezone': store.sudo().timezone})
        return items

    def _pos_complete_windows(self, start, end):
        """The windows of the complete order collections that touch a period. A collection says nothing about the time
        after it finished, even when its window ends later."""
        syncs = self.env[SYNC].sudo().search([('connection_id', '=', self.id), ('kind', '=', 'orders'), ('status', '=', 'complete'),
                                              ('window_from', '<', end), ('window_to', '>', start)])
        return [(sync.window_from, min(sync.window_to, sync.completed_at)) for sync in syncs]

    @atomic
    def _begin_pos_collection(self, slot, key):
        """Claim the collection of the slot that is due and say what to read. A slot is attempted once, whatever comes
        of it. The window starts where the complete collections of the business day end, so a slot that failed or was
        incomplete is read again by the next one."""
        role(self.env, 'operations_worker')
        record = self._enabled()
        record._lock()
        record._capability('orders')
        route = 'pos_sales.collect:' + record.public_id
        cached, key_hash, request_hash = lookup(self.env, route, key, [slot])
        if cached:
            return cached.response_payload
        current = now(self.env)
        due = record._pos_collect_slot_due(current)
        if due is None or slot != due:
            raise ControlError('collection_not_due', 409)
        zone = pytz.timezone(record.store_id.sudo().timezone)
        start = record._pos_day_bounds(pytz.utc.localize(current).astimezone(zone).date())[0]
        window = rules.collection_window(current, start, record._pos_complete_windows(start, current))
        catalog = self.env[SYNC].sudo().search_count([('connection_id', '=', record.id), ('kind', '=', 'catalog'), ('status', '=', 'complete'),
                                                      ('completed_at', '>=', start)], limit=1)
        record._set({'pos_collect_slot': slot})
        payload = {'connection_ref': record.public_id, 'slot': slot,
                   'window': {'from': iso(window[0]), 'to': iso(window[1])} if window else None, 'collect_catalog': not catalog}
        remember(self.env, record.store_id, route, key_hash, request_hash, payload)
        return payload

    def _pos_envelope(self, check, envelope):
        """Accept an envelope of the common contract that belongs to this connection: its provider, its store reference
        and its mode. Returns (completed time, whether the collection is complete)."""
        if not isinstance(envelope, dict) or len(canonical(envelope).encode()) > 4_000_000:
            raise ControlError('provider_envelope_mismatch', 422)
        complete = checked(check, envelope, {'provider': self.provider, 'merchant_ref': self.merchant_ref, 'mode': self.mode})
        return timestamp(envelope['completed_at']), complete

    def _pos_known_sync(self, kind, reference, envelope, key):
        """The sync this request or this reference already produced, plus the idempotency hashes for a new one."""
        route = 'pos_sales.' + kind + ':' + self.public_id
        cached, key_hash, request_hash = lookup(self.env, route, key, envelope)
        if cached:
            return self.env[SYNC].search([('public_id', '=', cached.response_payload['sync_ref'])], limit=1), route, key_hash, request_hash
        existing = self.env[SYNC].search([('connection_id', '=', self.id), ('kind', '=', kind), ('sync_ref', '=', reference)], limit=1)
        if existing and existing.envelope_hash != digest(envelope):
            raise ControlError('provider_sync_conflict')
        return existing, route, key_hash, request_hash

    def _pos_record_sync(self, kind, reference, envelope, completed, problems, counts, window=(False, False)):
        received, applied, ignored = counts
        return self.env[SYNC]._make(self.store_id, {
            'connection_id': self.id, 'kind': kind, 'sync_ref': reference, 'envelope_hash': digest(envelope),
            'status': 'quarantined' if problems else 'complete', 'window_from': window[0], 'window_to': window[1],
            'completed_at': completed, 'page_receipts': envelope['pages'], 'problem_codes': sorted(set(problems)),
            'received_count': received, 'applied_count': 0 if problems else applied, 'ignored_count': ignored})

    def _pos_resolve(self, kind):
        """Close the open incidents of one kind. The caller has decided that their cause is gone."""
        for incident in self.incident_ids.filtered(lambda i: i.status == 'open' and i.kind == kind):
            incident._set({'status': 'resolved', 'active_key': False, 'resolved_at': now(self.env)})

    def _pos_recovered(self):
        """A complete order collection shows that the provider accepts the keys of this connection and answers again, so
        a failure a worker reported for it is over: its alerts are closed and the connection leaves the failed state.
        An alert the payment collection raised about its own data is not touched; that collection closes it."""
        reaching = ('auth_failure', 'data_gap')
        reported = self.incident_ids.filtered(lambda i: i.status == 'open' and i.kind in reaching and i.detail in REPORTED_FAILURES)
        if not reported:
            return
        for incident in reported:
            incident._set({'status': 'resolved', 'active_key': False, 'resolved_at': now(self.env)})
        if (self.status in ('auth_failed', 'recovering')
                and not self.incident_ids.filtered(lambda i: i.status == 'open' and i.kind in (*reaching, 'data_stale'))):
            self._set({'status': 'ready' if self.latest_sync_id else 'pending'})

    @atomic
    def _ingest_orders(self, envelope, key):
        role(self.env, 'operations_worker')
        record = self._enabled()
        record._lock()
        record._capability('orders')
        completed, complete = record._pos_envelope(rules.check_orders_envelope, envelope)
        orders = envelope['orders']
        start, end = timestamp(envelope['window']['from']), timestamp(envelope['window']['to'])
        sync, route, key_hash, request_hash = record._pos_known_sync('orders', envelope['sync_ref'], envelope, key)
        if sync:
            return sync
        problems, updates, ignored = [] if complete else ['incomplete_or_quarantined_source'], [], 0
        for order in orders:
            previous = self.env[ORDER].search([('connection_id', '=', record.id), ('order_ref', '=', order['order_id'])], limit=1)
            # Compare the provider's own timestamps: a stored Datetime has lost its microseconds.
            known = timestamp(previous.snapshot['updated_at']) if previous else None
            stamp = timestamp(order['updated_at'])
            if previous and stamp == known and previous.source_hash != order['raw_hash']:
                problems.append('same_version_conflict')
            elif previous and stamp <= known:
                ignored += 1
            else:
                updates.append((previous, order, stamp))
        sync = record._pos_record_sync('orders', envelope['sync_ref'], envelope, completed, problems,
                                       (len(orders), len(updates), ignored), (start, end))
        if problems:
            record._incident('order_gap', ','.join(sorted(set(problems))))
        else:
            for previous, order, stamp in updates:
                values = {'state': order['state'], 'snapshot': order, 'source_hash': order['raw_hash'], 'source_updated_at': stamp,
                          'sync_id': sync.id, 'total_minor': order['charge']['total_minor'], 'line_count': len(order['lines'])}
                if previous:
                    previous._set(values)
                    previous._after_snapshot_change()
                else:
                    # The creation time is kept from the first snapshot, so an order never moves to another business day.
                    self.env[ORDER]._make(record.store_id, dict(values, connection_id=record.id, order_ref=order['order_id'],
                                                                source_created_at=timestamp(order['created_at']),
                                                                readiness='open', projection_state='pending'))
            record._refresh_pos_readiness()
            record._pos_resolve('order_gap')
            record._pos_recovered()
            record._event('pos_sales.orders_ingested', {'connection_ref': record.public_id, 'sync_ref': sync.public_id,
                                                        'applied': len(updates), 'ignored': ignored})
        remember(self.env, record.store_id, route, key_hash, request_hash, {'sync_ref': sync.public_id})
        return sync

    @atomic
    def _ingest_catalog(self, envelope, key):
        role(self.env, 'operations_worker')
        record = self._enabled()
        record._lock()
        record._capability('catalog')
        completed, complete = record._pos_envelope(rules.check_catalog_envelope, envelope)
        items = envelope['items']
        seen = {item['item_id'] for item in items}
        sync, route, key_hash, request_hash = record._pos_known_sync('catalog', envelope['catalog_ref'], envelope, key)
        if sync:
            return sync
        problems = [] if complete else ['incomplete_or_quarantined_source']
        known = {item.item_ref: item for item in self.env[ITEM].search([('connection_id', '=', record.id)])}
        changed = [item for item in items if item['item_id'] not in known or known[item['item_id']].source_hash != item['raw_hash']
                   or not known[item['item_id']].listed]
        removed = [item for reference, item in known.items() if reference not in seen and item.listed]
        sync = record._pos_record_sync('catalog', envelope['catalog_ref'], envelope, completed, problems,
                                       (len(items), len(changed) + len(removed), len(items) - len(changed)))
        if not problems:
            for item in changed:
                values = {'code': item['code'] or False, 'title': item['title'], 'category_title': item['category_title'],
                          'state': item['state'], 'enabled': item['enabled'], 'price_type': item['price_type'],
                          'price_minor': item['price_minor'], 'barcode': item['barcode'] or False,
                          'source_updated_at': timestamp(item['updated_at']), 'source_hash': item['raw_hash'], 'listed': True,
                          'sync_id': sync.id}
                if item['item_id'] in known:
                    known[item['item_id']]._set(values)
                else:
                    self.env[ITEM]._make(record.store_id, dict(values, connection_id=record.id, item_ref=item['item_id']))
            for item in removed:
                item._set({'listed': False, 'sync_id': sync.id})
            record._event('pos_sales.catalog_ingested', {'connection_ref': record.public_id, 'sync_ref': sync.public_id,
                                                         'changed': len(changed), 'removed': len(removed)})
        remember(self.env, record.store_id, route, key_hash, request_hash, {'sync_ref': sync.public_id})
        return sync

    def _pos_active_mapping(self, code):
        return self._pos_mappings().get(code, self.env['smb.rule.alias'])

    def _pos_mappings(self):
        mappings = self.env['smb.rule.service']._confirmed_aliases(self.store_id, MAPPING_SOURCE, self.public_id, match_kind='code')
        return {code: rule for code, rule in mappings.items() if rule.product_id.active}

    def _compute_pos_mappings(self):
        for connection in self:
            connection.pos_mapping_ids = self.env['smb.rule.alias'].browse([rule.id for rule in connection._pos_mappings().values()])

    @atomic
    def _map_product(self, code, product, key):
        """Say that a provider code means this product from now on. The earlier mapping of the code is kept as history."""
        role(self.env, 'manager')
        record = self._scope(active=True)
        record.store_id.sudo().lock_for_update(allow_referencing=True)
        record._lock()
        checked(rules.clean_code, code)
        if len(product) != 1:
            raise ControlError('product_not_mappable', 422)
        product = product.with_user(self.env.user)
        product.check_access('read')
        target = product.sudo()
        if (not target.active or not target.sale_ok or target.type != 'consu'
                or (target.company_id and target.company_id != record.company_id)):
            raise ControlError('product_not_mappable', 422)
        route = 'pos_sales.map:' + record.public_id
        cached, key_hash, request_hash = lookup(self.env, route, key, [code, target.id])
        aliases = self.env['smb.rule.alias']
        if cached:
            return aliases.search([('public_id', '=', cached.response_payload['mapping_ref'])], limit=1)
        mapping = record._pos_active_mapping(code)
        if mapping.product_id != target or mapping.source_ref != record.public_id:
            mapping = aliases._propose(record.store_id, {
                'source_kind': MAPPING_SOURCE, 'source_ref': record.public_id, 'match_kind': 'code',
                'raw_term': code, 'product_id': target.id,
            }, digest([route, key]))
            mapping._confirm()
            record._event('pos_sales.code_mapped', {'connection_ref': record.public_id, 'mapping_ref': mapping.public_id,
                                                    'code': code, 'revision': mapping.revision})
        remember(self.env, record.store_id, route, key_hash, request_hash, {'mapping_ref': mapping.public_id})
        return mapping

    @atomic
    def _unmap_product(self, code, key):
        role(self.env, 'manager')
        record = self._scope(active=True)
        record.store_id.sudo().lock_for_update(allow_referencing=True)
        record._lock()
        checked(rules.clean_code, code)
        route = 'pos_sales.unmap:' + record.public_id
        cached, key_hash, request_hash = lookup(self.env, route, key, [code])
        if cached:
            return self.env['smb.rule.alias'].search([('public_id', '=', cached.response_payload['mapping_ref'])], limit=1)
        mapping = record._pos_active_mapping(code)
        if not mapping or mapping.source_ref != record.public_id:
            raise ControlError('mapping_not_found', 404)
        mapping._retire()
        record._event('pos_sales.code_unmapped', {'connection_ref': record.public_id, 'mapping_ref': mapping.public_id, 'code': code})
        remember(self.env, record.store_id, route, key_hash, request_hash, {'mapping_ref': mapping.public_id})
        return mapping

    def _pos_mapped_codes(self):
        return set(self.sudo()._pos_mappings())

    def _refresh_pos_readiness(self):
        """Recompute why each stored order waits. Called after orders or mappings change, inside the same transaction."""
        mapped = self._pos_mapped_codes()
        for order in self.env[ORDER].sudo().search([('connection_id', '=', self.id)]):
            value = rules.readiness(order.snapshot, mapped)
            blocking = rules.blocking_lines(order.snapshot, mapped) if value in ('mapping_required', 'code_missing') else []
            # A code-less line is what blocks a 'code_missing' order; an unmapped code is what blocks a 'mapping_required' one.
            note = ', '.join('%s (%s)' % (code, title) if code else title for code, title in blocking
                             if (code is None) == (value == 'code_missing')) or False
            if order.readiness != value or (order.waiting_note or False) != note:
                order._set({'readiness': value, 'waiting_note': note})

    def _pos_partner(self):
        """The one customer every projected POS sale of this connection is booked on. A POS order names no customer."""
        record = self.sudo()
        if not record.pos_partner_id:
            partner = self.env['res.partner'].sudo().with_company(record.company_id).create({
                'name': 'POS 사업장 고객 (%s)' % record.name, 'company_id': record.company_id.id, 'ref': 'smb-pos-sales:' + record.public_id})
            record._set({'pos_partner_id': partner.id})
        return record.pos_partner_id

    @api.model
    def _pos_projection_warehouse(self, company):
        return self.env['stock.warehouse'].sudo().search([('company_id', '=', company.id)], limit=1)

    @atomic
    def _project_ready(self, key, limit=50):
        """Project the ready orders that have no sales order yet, oldest first. One refused order does not stop the others."""
        projector(self.env)
        record = self._enabled()
        if type(limit) is not int or not 1 <= limit <= 200:
            raise ControlError('invalid_limit', 422)
        route = 'pos_sales.project_ready:' + record.public_id
        cached, key_hash, request_hash = lookup(self.env, route, key, [limit])
        if cached:
            return cached.response_payload
        waiting = [('connection_id', '=', record.id), ('readiness', '=', 'ready'), ('projection_state', '=', 'pending')]
        projected, failed = [], []
        for order in self.env[ORDER].search(waiting, order='source_updated_at, id', limit=limit):
            try:
                order._project(str(uuid4()))
                projected.append(order.order_ref)
            except UserError as error:        # the savepoint of this order is already rolled back
                code = getattr(error, 'code', 'projection_refused')
                order._set({'projection_error': code})
                failed.append({'order_id': order.order_ref, 'code': code})
        payload = {'connection_ref': record.public_id, 'projected': projected, 'failed': failed,
                   'remaining_ready': self.env[ORDER].search_count(waiting)}
        remember(self.env, record.store_id, route, key_hash, request_hash, payload)
        return payload

    def _pos_day_bounds(self, day):
        """The UTC start and end of one business day in the timezone of the store."""
        zone = pytz.timezone(self.store_id.sudo().timezone)

        def midnight(value):
            return zone.localize(datetime.combine(value, time.min)).astimezone(pytz.utc).replace(tzinfo=None)
        return midnight(day), midnight(day + timedelta(days=1))

    def _pos_reconcile_scope(self, day):
        """What a reconciliation of one business day compares, read from the real documents: one entry per provider order
        created on that day, whether complete collections cover the day, and the hash of both."""
        record = self.sudo()
        start, end = record._pos_day_bounds(day)
        entries = []
        for order in self.env[ORDER].sudo().search([('connection_id', '=', record.id), ('source_created_at', '>=', start),
                                                    ('source_created_at', '<', end)], order='order_ref'):
            receipt, info = order.receipt_id, None
            if receipt:
                sale = receipt.sale_order_id
                goods = sale.order_line.filtered(lambda line: line.product_id.type == 'consu')
                total = sale.amount_total
                whole = sale.currency_id.name == 'KRW' and total >= 0 and total == int(total)
                info = {'receipt_ref': receipt.public_id, 'status': receipt.status, 'sale_state': sale.state, 'fulfilment': receipt.fulfilment,
                        'sale_total_minor': str(int(total)) if whole else None,
                        'delivery_done': bool(goods) and all(
                            float_compare(line.qty_delivered, line.product_uom_qty, precision_digits=6) == 0 for line in goods)}
            entries.append({'order_id': order.order_ref, 'state': order.state, 'total_minor': order.total_minor,
                            'readiness': order.readiness, 'source_hash': order.source_hash, 'receipt': info})
        complete = (rules.covered(record._pos_complete_windows(start, end), start, end)
                    and not any(incident.status == 'open' and incident.kind == 'order_gap' for incident in record.incident_ids))
        manifest = {'connection_ref': record.public_id, 'business_date': day.isoformat(), 'timezone': record.store_id.timezone,
                    'window': [iso(start), iso(end)], 'source_complete': complete, 'entries': entries}
        return entries, complete, digest(manifest)

    @atomic
    def _reconcile_pos_sales(self, business_date, key):
        """Compare the provider orders of one business day with the sales orders they became and keep the result.
        Nothing else is changed: no order, sales order, stock or accounting entry."""
        projector(self.env)
        record = self._scope(active=True)
        record.store_id.sudo().lock_for_update(allow_referencing=True)
        record._lock()
        day = checked(rules.parse_day, business_date)
        if record._pos_day_bounds(day)[0] > now(self.env):
            raise ControlError('invalid_business_date', 422)
        route = 'pos_sales.reconcile:' + record.public_id
        cached, key_hash, request_hash = lookup(self.env, route, key, [business_date])
        if cached:
            return self.env[RECONCILE].search([('public_id', '=', cached.response_payload['reconcile_ref'])], limit=1)
        if not self.env[SYNC].sudo().search_count([('connection_id', '=', record.id), ('kind', '=', 'orders'),
                                                   ('status', '=', 'complete')], limit=1):
            raise ControlError('order_sync_required', 409)
        # Orders stored before this field existed get their creation time from the snapshot they already hold.
        for order in self.env[ORDER].sudo().search([('connection_id', '=', record.id), ('source_created_at', '=', False)]):
            order._set({'source_created_at': timestamp(order.snapshot['created_at'])})
        entries, complete, scope_hash = record._pos_reconcile_scope(day)
        result = rules.reconcile(entries, complete)
        job = self.env[RECONCILE]._make(record.store_id, {
            'connection_id': record.id, 'business_date': day, 'timezone': record.store_id.sudo().timezone, 'result': result,
            'verdict': 'matched' if result['is_match'] else 'needs_review', 'source_complete': complete,
            'difference_count': result['difference_count'], 'order_count': len(entries),
            'completed_minor': result['provider']['completed_minor'], 'sale_minor': result['odoo']['sale_minor'],
            'unprojected_minor': result['unprojected_minor'], 'scope_manifest_hash': scope_hash, 'as_of': now(self.env),
            'requested_by_id': self.env.uid})
        record._event('pos_sales.reconciled', {'connection_ref': record.public_id, 'reconcile_ref': job.public_id,
                                               'business_date': business_date, 'is_match': result['is_match'],
                                               'difference_count': result['difference_count']})
        remember(self.env, record.store_id, route, key_hash, request_hash, {'reconcile_ref': job.public_id})
        if complete:
            emit_flow_event(self.env, record.store_id, 'pos_sales.day_reconciled', job.public_id)
        return job

    def _pos_sales_payload(self):
        record = self._scope()
        orders = self.env[ORDER].sudo().search([('connection_id', '=', record.id)])
        mapped, counts, unmapped = record._pos_mapped_codes(), {}, set()
        for order in orders:
            counts[order.readiness] = counts.get(order.readiness, 0) + 1
            if order.readiness == 'mapping_required':
                unmapped.update(line['item_code'] for line in order.snapshot['lines'] if line['item_code'] not in mapped)
        latest = self.env[SYNC].sudo().search([('connection_id', '=', record.id), ('kind', '=', 'orders')], limit=1)
        return {'connection_ref': record.public_id, 'provider': record.provider, 'merchant_ref': record.merchant_ref,
                'credential_ref': record.credential_ref, 'source_mode': record.mode, 'fulfilment': record.pos_fulfilment,
                'timezone': record.store_id.sudo().timezone, 'orders': counts, 'unmapped_codes': sorted(unmapped), 'active_mappings': len(mapped),
                'projected_orders': sum(1 for order in orders if order.projection_state != 'pending'),
                'review_orders': sum(1 for order in orders if order.projection_state == 'review'),
                'listed_items': self.env[ITEM].sudo().search_count([('connection_id', '=', record.id), ('listed', '=', True)]),
                'latest_order_sync': latest._as_payload() if latest else None}


class OperationsIncident(models.Model):
    _inherit = 'smb.operations.incident'

    kind = fields.Selection(selection_add=[('order_gap', 'order_gap'), ('projection_review', 'projection_review')],
                            ondelete={'order_gap': 'cascade', 'projection_review': 'cascade'})


class PosSalesSync(models.Model):
    _name = SYNC
    _inherit = 'smb.control.record'
    _description = 'Immutable record of one order or catalog collection received from a provider connection'
    _order = 'id desc'

    connection_id = fields.Many2one('smb.provider.connection', required=True, readonly=True, check_company=True, ondelete='restrict', string='연결')
    kind = fields.Selection([('orders', '주문'), ('catalog', '상품 목록')], required=True, readonly=True, string='종류')
    sync_ref = fields.Char(required=True, readonly=True)
    envelope_hash = fields.Char(required=True, readonly=True)
    status = fields.Selection([('complete', '수집 확인'), ('quarantined', '일부 자료·충돌 확인 필요')], required=True, readonly=True, string='상태')
    window_from = fields.Datetime(readonly=True, string='조회 시작')
    window_to = fields.Datetime(readonly=True, string='조회 끝')
    completed_at = fields.Datetime(required=True, readonly=True, string='수집 완료 시각')
    page_receipts = fields.Json(required=True, readonly=True)
    problem_codes = fields.Json(readonly=True)
    received_count = fields.Integer(readonly=True, string='받은 건수')
    applied_count = fields.Integer(readonly=True, string='반영한 변경')
    ignored_count = fields.Integer(readonly=True, string='변경 없음')
    _sync_unique = models.Constraint('UNIQUE(connection_id,kind,sync_ref)', 'This collection is already recorded.')

    @api.depends('kind', 'completed_at')
    def _compute_display_name(self):
        labels = dict(self._fields['kind'].selection)
        for sync in self:
            moment = fields.Datetime.context_timestamp(sync, sync.completed_at).strftime('%Y-%m-%d %H:%M') if sync.completed_at else ''
            sync.display_name = '%s 수집 %s' % (labels.get(sync.kind, ''), moment)

    def _set(self, values):
        raise ControlError('provider_window_is_immutable')

    def _as_payload(self):
        record = self._scope()
        return {'sync_ref': record.public_id, 'kind': record.kind, 'connection_ref': record.connection_id.public_id,
                'complete': record.status == 'complete', 'problem_codes': record.problem_codes or [],
                'window_from': iso(record.window_from), 'window_to': iso(record.window_to), 'as_of': iso(record.completed_at),
                'received': record.received_count, 'applied': record.applied_count, 'ignored': record.ignored_count,
                'source_mode': record.connection_id.mode}


class PosSalesItem(models.Model):
    _name = ITEM
    _inherit = 'smb.control.record'
    _description = 'Catalog item as the provider lists it; read-only and never an Odoo product by itself'
    _rec_name = 'title'
    _order = 'connection_id, item_ref'

    connection_id = fields.Many2one('smb.provider.connection', required=True, readonly=True, check_company=True, ondelete='restrict', string='연결')
    item_ref = fields.Char(required=True, readonly=True, string='공급자 상품 ID')
    code = fields.Char(readonly=True, index=True, string='상품 코드')
    title = fields.Char(required=True, readonly=True, string='상품명')
    category_title = fields.Char(readonly=True, string='분류')
    state = fields.Selection([('ON_SALE', '판매 중'), ('SOLD_OUT', '품절')], required=True, readonly=True, string='판매 상태')
    enabled = fields.Boolean(readonly=True, string='노출')
    price_type = fields.Selection([(value, value) for value in rules.PRICE_TYPES], required=True, readonly=True, string='가격 종류')
    price_minor = fields.Char(required=True, readonly=True, string='가격(원)')
    barcode = fields.Char(readonly=True, string='바코드')
    listed = fields.Boolean(readonly=True, string='현재 목록에 있음')
    source_updated_at = fields.Datetime(required=True, readonly=True, string='공급자 수정 시각')
    source_hash = fields.Char(required=True, readonly=True)
    sync_id = fields.Many2one(SYNC, required=True, readonly=True, check_company=True, ondelete='restrict', string='마지막 수집')
    product_id = fields.Many2one('product.product', compute='_compute_product_id', string='대응한 Odoo 상품')
    mapping_state = fields.Selection([('mapped', '대응 완료'), ('unmapped', '대응 필요'), ('no_code', '상품 코드 없음')],
                                     compute='_compute_product_id', string='대응 상태')
    _item_unique = models.Constraint('UNIQUE(connection_id,item_ref)', 'This provider item is already recorded.')

    @api.depends('code', 'connection_id')
    def _compute_product_id(self):
        for item in self:
            mapping = item.connection_id.sudo()._pos_active_mapping(item.code) if item.code else self.env['smb.rule.alias']
            item.product_id = mapping.product_id
            item.mapping_state = 'no_code' if not item.code else 'mapped' if mapping else 'unmapped'

    def action_map(self):
        record = self._scope()
        if not record.code:
            raise UserError('이 상품에는 상품 코드가 없습니다. 토스 POS에서 상품 코드를 입력한 뒤 상품 목록을 다시 수집해야 대응할 수 있습니다.')
        return {'type': 'ir.actions.act_window', 'name': '상품 대응', 'res_model': 'smb.pos.sales.mapping.intake', 'view_mode': 'form',
                'target': 'new', 'context': {'default_connection_id': record.connection_id.id, 'default_item_code': record.code,
                                             'default_item_title': record.title}}


class PosSalesMapping(models.Model):
    _name = MAPPING
    _inherit = 'smb.control.record'
    _description = 'Which Odoo product a provider product code means for one connection, with its history'
    _rec_name = 'code'
    _order = 'connection_id, code, revision desc'

    connection_id = fields.Many2one('smb.provider.connection', required=True, readonly=True, check_company=True, ondelete='restrict', string='연결')
    code = fields.Char(required=True, readonly=True, index=True, string='상품 코드')
    product_id = fields.Many2one('product.product', required=True, readonly=True, ondelete='restrict', check_company=True, string='Odoo 상품')
    status = fields.Selection([('active', '적용 중'), ('retired', '이전 대응')], required=True, readonly=True, string='상태')
    revision = fields.Integer(required=True, readonly=True, string='차수')
    created_by_id = fields.Many2one('res.users', required=True, readonly=True, ondelete='restrict', string='정한 사람')
    retired_at = fields.Datetime(readonly=True, string='대체된 시각')
    _revision_unique = models.Constraint('UNIQUE(connection_id,code,revision)', 'This mapping revision already exists.')
    _active_unique = models.UniqueIndex("(connection_id, code) WHERE status = 'active'", 'A product code has one current mapping.')

    def action_retire(self):
        record = self._scope()
        carried_out(record.connection_id._unmap_product, record.code, str(uuid4()))
        return True


class PosSalesOrder(models.Model):
    _name = ORDER
    _inherit = 'smb.control.record'
    _description = 'Current provider order snapshot and why it is or is not ready to become a sales order'
    _rec_name = 'order_ref'
    _order = 'source_updated_at desc, id desc'

    connection_id = fields.Many2one('smb.provider.connection', required=True, readonly=True, check_company=True, ondelete='restrict', string='연결')
    order_ref = fields.Char(required=True, readonly=True, index=True, string='공급자 주문 ID')
    state = fields.Selection([('REQUESTED', '요청됨'), ('OPENED', '수락됨'), ('COMPLETED', '완료'), ('CANCELLED', '취소')],
                             required=True, readonly=True, string='공급자 주문 상태')
    waiting_note = fields.Char(readonly=True, string='확인이 필요한 상품')
    lines_text = fields.Text(compute='_compute_lines_text', string='주문 품목')
    readiness = fields.Selection(READINESS, required=True, readonly=True, index=True, string='반영 준비 상태')
    total_minor = fields.Char(required=True, readonly=True, string='최종금액(원)')
    line_count = fields.Integer(readonly=True, string='품목 수')
    source_created_at = fields.Datetime(readonly=True, index=True, string='공급자 주문 시각')
    source_updated_at = fields.Datetime(required=True, readonly=True, string='공급자 수정 시각')
    source_hash = fields.Char(required=True, readonly=True)
    snapshot = fields.Json(required=True, readonly=True)
    sync_id = fields.Many2one(SYNC, required=True, readonly=True, check_company=True, ondelete='restrict', string='마지막 수집')
    projection_state = fields.Selection([('pending', '반영 전'), ('projected', '반영 완료'), ('review', '반영 후 변경 확인 필요'),
                                         ('reviewed', '변경 확인 완료')], readonly=True, index=True, string='판매 주문 반영')
    receipt_id = fields.Many2one(RECEIPT, readonly=True, check_company=True, ondelete='restrict', string='반영 기록')
    sale_order_name = fields.Char(related='receipt_id.sale_order_name', string='판매 주문')
    projection_error = fields.Char(readonly=True, string='마지막 반영 실패 사유')
    _order_unique = models.Constraint('UNIQUE(connection_id,order_ref)', 'This provider order is already recorded.')

    def _after_snapshot_change(self):
        """A projected order whose provider snapshot changed is shown to a person. The sales order and the stock stay."""
        receipt = self.sudo().receipt_id
        reason = rules.review_reason(receipt.source_hash, self.snapshot) if receipt else None
        if reason:
            receipt._set({'status': 'review', 'review_reason': reason, 'reviewed_at': False, 'reviewed_by_id': False})
            self._set({'projection_state': 'review'})
            self.connection_id._incident('projection_review', self.order_ref + ':' + reason)

    @atomic
    def _project(self, key):
        """Turn this order into one confirmed sales order with a finished delivery, or change nothing at all."""
        projector(self.env)
        record = self._scope(active=True)
        connection = record.connection_id._enabled()
        record.store_id.sudo().lock_for_update(allow_referencing=True)
        connection._lock()
        record._lock()
        if record.receipt_id:
            return record.receipt_id
        route = 'pos_sales.project:' + record.public_id
        cached, key_hash, request_hash = lookup(self.env, route, key, [record.order_ref])
        if cached:
            return self.env[RECEIPT].search([('public_id', '=', cached.response_payload['receipt_ref'])], limit=1)
        company = record.company_id.sudo()
        if company.currency_id.name != 'KRW':
            raise ControlError('currency_not_supported', 409)
        warehouse = connection._pos_projection_warehouse(company)
        if not warehouse:
            raise ControlError('warehouse_required', 409)
        # The stored readiness is a display value. The mappings are read again here, under the connection lock.
        mappings = connection.sudo()._pos_mappings()
        snapshot = record.snapshot
        try:
            plan = rules.sale_plan(snapshot, {code: mapping.product_id.id for code, mapping in mappings.items()}, connection.pos_fulfilment)
        except rules.RuleError as error:
            raise ControlError(error.code, 409) from error
        lines = [Command.create({'product_id': line['product'], 'product_uom_qty': line['quantity'], 'price_unit': line['unit_minor'],
                                 'tax_ids': [Command.clear()]}) for line in plan['lines']]
        if plan['discount_minor']:
            lines.append(Command.create({'product_id': self.env.ref('agentic_smb_pos_sales.product_pos_discount').id,
                                         'name': 'POS 주문 할인', 'product_uom_qty': 1, 'price_unit': -plan['discount_minor'],
                                         'tax_ids': [Command.clear()]}))
        sale = self.env['sale.order'].sudo().with_company(company).with_context(**SALE_CONTEXT).create({
            'partner_id': connection._pos_partner().id, 'company_id': company.id, 'pricelist_id': False, 'user_id': False,
            'warehouse_id': warehouse.id,
            'client_order_ref': record.order_ref, 'origin': 'POS ' + record.order_ref,
            'date_order': timestamp(snapshot['completed_at'] or snapshot['updated_at']), 'order_line': lines})
        sale.action_confirm()
        if (sale.state != 'sale' or sale.currency_id.name != 'KRW' or sale.amount_tax
                or sale.currency_id.compare_amounts(sale.amount_total, plan['total_minor']) != 0):
            raise ControlError('projection_amount_mismatch', 500)
        if plan['deliver_now']:
            for picking in sale.picking_ids.filtered(lambda p: p.state not in ('done', 'cancel')):
                for move in picking.move_ids:
                    move.quantity = move.product_uom_qty
                picking.move_ids.picked = True
                picking.button_validate()
            if not sale.picking_ids or any(picking.state != 'done' for picking in sale.picking_ids):
                raise ControlError('projection_delivery_failed', 500)
        elif not sale.picking_ids or any(picking.state in ('done', 'cancel') for picking in sale.picking_ids):
            # A deferred order must leave a delivery that waits; one that is already finished or cancelled is not that.
            raise ControlError('projection_delivery_failed', 500)
        used = sorted({line['code'] for line in plan['lines']})
        receipt = self.env[RECEIPT]._make(record.store_id, {
            'connection_id': connection.id, 'order_id': record.id, 'sale_order_id': sale.id, 'sale_order_name': sale.name,
            'picking_names': ', '.join(sale.picking_ids.mapped('name')), 'status': 'projected', 'fulfilment': connection.pos_fulfilment,
            'total_minor': str(plan['total_minor']), 'tax_minor': str(plan['tax_minor']), 'supply_minor': str(plan['supply_minor']),
            'discount_minor': str(plan['discount_minor']), 'source_hash': record.source_hash,
            'mapping_refs': {code: {'mapping_ref': mappings[code].public_id, 'revision': mappings[code].revision} for code in used},
            'projected_at': now(self.env), 'projected_by_id': self.env.uid})
        for code in used:
            self.env['smb.rule.service']._record_use(mappings[code])
        record._set({'projection_state': 'projected', 'receipt_id': receipt.id, 'projection_error': False})
        record._event('pos_sales.order_projected', {'connection_ref': connection.public_id, 'order_ref': record.public_id,
                                                    'receipt_ref': receipt.public_id, 'total_minor': str(plan['total_minor'])})
        remember(self.env, record.store_id, route, key_hash, request_hash, {'receipt_ref': receipt.public_id})
        return receipt

    def action_project(self):
        try:
            self._project(str(uuid4()))
        except ControlError as error:
            raise explained(error) from error
        except UserError as error:        # a refusal of the sales or stock app itself; its own text says why
            raise UserError('%s (projection_refused)\n%s' % (MESSAGES['projection_refused'], error)) from error
        return True

    @api.depends('snapshot')
    def _compute_lines_text(self):
        def won(value):
            return format(int(value), ',') + '원'
        for order in self:
            snapshot = order.snapshot or {'lines': [], 'charge': {'discount_minor': '0'}}
            rows = []
            for line in snapshot['lines']:
                unit = rules.unit_minor(line)
                rows.append('%s [%s] %s x %s = %s' % (line['item_title'], line['item_code'] or '코드 없음', won(unit),
                                                     line['quantity'], won(unit * int(line['quantity']))))
            if int(snapshot['charge']['discount_minor']):
                rows.append('주문 할인 -' + won(snapshot['charge']['discount_minor']))
            order.lines_text = '\n'.join(rows)

    def _as_payload(self):
        record = self._scope()
        return {'order_id': record.order_ref, 'order_ref': record.public_id, 'connection_ref': record.connection_id.public_id,
                'state': record.state, 'readiness': record.readiness, 'total_minor': record.total_minor,
                'line_count': record.line_count, 'updated_at': record.snapshot['updated_at'], 'source_hash': record.source_hash,
                'source_mode': record.connection_id.mode}


class PosSalesReceipt(models.Model):
    _name = RECEIPT
    _inherit = 'smb.control.record'
    _description = 'Which sales order one provider order became, with the amounts and mappings used; one per order'
    _rec_name = 'sale_order_name'
    _order = 'id desc'

    connection_id = fields.Many2one('smb.provider.connection', required=True, readonly=True, check_company=True, ondelete='restrict', string='연결')
    order_id = fields.Many2one(ORDER, required=True, readonly=True, check_company=True, ondelete='restrict', string='POS 주문')
    sale_order_id = fields.Many2one('sale.order', required=True, readonly=True, check_company=True, ondelete='restrict', string='판매 주문 문서')
    sale_order_name = fields.Char(required=True, readonly=True, string='판매 주문')
    picking_names = fields.Char(readonly=True, string='출고')
    fulfilment = fields.Selection(FULFILMENT, required=True, readonly=True, default='immediate', string='반영할 때의 정책')
    status = fields.Selection([('projected', '반영 완료'), ('review', '변경 확인 필요'), ('reviewed', '변경 확인 완료')],
                              required=True, readonly=True, index=True, string='상태')
    review_reason = fields.Selection([('cancelled_after_projection', '반영 뒤에 공급자 주문이 취소됨'),
                                      ('changed_after_projection', '반영 뒤에 공급자 주문 내용이 변경됨')], readonly=True, string='확인 사유')
    total_minor = fields.Char(required=True, readonly=True, string='최종금액(원)')
    tax_minor = fields.Char(required=True, readonly=True, string='공급자가 보고한 세액(원)')
    supply_minor = fields.Char(required=True, readonly=True, string='공급자가 보고한 공급가액(원)')
    discount_minor = fields.Char(required=True, readonly=True, string='주문 할인(원)')
    source_hash = fields.Char(required=True, readonly=True)
    mapping_refs = fields.Json(required=True, readonly=True)
    mapping_text = fields.Text(compute='_compute_mapping_text', string='반영에 사용한 상품 대응')
    projected_at = fields.Datetime(required=True, readonly=True, string='반영 시각')
    projected_by_id = fields.Many2one('res.users', required=True, readonly=True, ondelete='restrict', string='반영한 계정')
    reviewed_at = fields.Datetime(readonly=True, string='변경 확인 시각')
    reviewed_by_id = fields.Many2one('res.users', readonly=True, ondelete='restrict', string='변경을 확인한 사람')
    _order_unique = models.Constraint('UNIQUE(order_id)', 'A provider order becomes one sales order.')

    @api.depends('mapping_refs')
    def _compute_mapping_text(self):
        for receipt in self:
            rows = []
            for code, used in sorted((receipt.mapping_refs or {}).items()):
                mapping = self.env['smb.rule.alias'].sudo().search([
                    ('public_id', '=', used['mapping_ref']), ('store_id', '=', receipt.store_id.id)], limit=1)
                rows.append('%s → %s (%s차 대응)' % (code, mapping.product_id.display_name or '?', used['revision']))
            receipt.mapping_text = '\n'.join(rows)

    @atomic
    def _resolve_review(self, key):
        """A manager says the change was looked at. It records who and when; it does not cancel, refund or restock."""
        role(self.env, 'manager')
        identifier(key)
        record = self._scope(active=True)
        record._lock()
        if record.status != 'review':
            return record
        record._set({'status': 'reviewed', 'reviewed_at': now(self.env), 'reviewed_by_id': self.env.uid})
        record.order_id._set({'projection_state': 'reviewed'})
        connection = record.connection_id.sudo()
        if not self.env[RECEIPT].sudo().search_count([('connection_id', '=', connection.id), ('status', '=', 'review')]):
            connection._pos_resolve('projection_review')
        record._event('pos_sales.review_resolved', {'receipt_ref': record.public_id, 'reason': record.review_reason})
        return record

    def action_resolve_review(self):
        carried_out(self._resolve_review, str(uuid4()))
        return True

    def _as_payload(self):
        record = self._scope()
        return {'receipt_ref': record.public_id, 'order_id': record.order_id.order_ref, 'sale_order': record.sale_order_name,
                'status': record.status, 'review_reason': record.review_reason or None, 'total_minor': record.total_minor,
                'projected_at': iso(record.projected_at), 'source_mode': record.connection_id.mode}


class PosSalesReconcile(models.Model):
    _name = RECONCILE
    _inherit = 'smb.control.record'
    _description = 'Immutable result of comparing one business day of provider orders with the sales orders they became'
    _order = 'id desc'

    connection_id = fields.Many2one('smb.provider.connection', required=True, readonly=True, check_company=True, ondelete='restrict', string='연결')
    business_date = fields.Date(required=True, readonly=True, index=True, string='영업일')
    timezone = fields.Char(required=True, readonly=True, string='영업일 기준 시간대')
    verdict = fields.Selection([('matched', '일치'), ('needs_review', '확인 필요')], required=True, readonly=True, index=True, string='판정')
    source_complete = fields.Boolean(readonly=True, string='영업일 전체 주문 수집 확인')
    difference_count = fields.Integer(readonly=True, string='차이 건수')
    order_count = fields.Integer(readonly=True, string='대조한 주문 수')
    completed_minor = fields.Char(required=True, readonly=True, string='완료 주문 합계(원)')
    sale_minor = fields.Char(required=True, readonly=True, string='확정 판매 주문 합계(원)')
    unprojected_minor = fields.Char(required=True, readonly=True, string='반영되지 않은 완료 주문 합계(원)')
    result = fields.Json(required=True, readonly=True)
    difference_text = fields.Text(compute='_compute_difference_text', string='차이 내용')
    scope_manifest_hash = fields.Char(required=True, readonly=True)
    as_of = fields.Datetime(required=True, readonly=True, string='대조 시각')
    requested_by_id = fields.Many2one('res.users', required=True, readonly=True, ondelete='restrict', string='대조를 실행한 계정')

    @api.depends('business_date')
    def _compute_display_name(self):
        for job in self:
            job.display_name = '일 매출 대조 %s' % (job.business_date or '')

    @api.depends('result')
    def _compute_difference_text(self):
        labels = dict(READINESS)
        for job in self:
            rows = []
            for difference in (job.result or {}).get('differences', []):
                reason = DIFFERENCES.get(difference['code'], difference['code'])
                if difference.get('readiness'):
                    reason += ' (반영 준비 상태: %s)' % labels.get(difference['readiness'], difference['readiness'])
                rows.append('%s: %s' % (difference['order_id'] or '주문 수집', reason))
            job.difference_text = '\n'.join(rows)

    def _set(self, values):
        raise ControlError('reconciliation_is_immutable')

    def _as_payload(self):
        record = self._scope()
        result = record.result
        return {'reconcile_ref': record.public_id, 'connection_ref': record.connection_id.public_id,
                'business_date': record.business_date.isoformat(), 'timezone': record.timezone,
                'is_match': record.verdict == 'matched', 'source_complete': record.source_complete,
                'provider': result['provider'], 'odoo': result['odoo'], 'unprojected_minor': record.unprojected_minor,
                'difference_codes': result['difference_codes'], 'difference_count': record.difference_count,
                'order_count': record.order_count, 'scope_manifest_hash': record.scope_manifest_hash, 'as_of': iso(record.as_of),
                'source_mode': record.connection_id.mode}


class PosSalesReconcileIntake(models.TransientModel):
    _name = 'smb.pos.sales.reconcile.intake'
    _description = 'Choose the connection and the business day to reconcile'

    def _default_connection(self):
        found = self.env['smb.provider.connection'].search([], limit=2)
        return found if len(found) == 1 else False

    connection_id = fields.Many2one('smb.provider.connection', required=True, default=_default_connection, string='연결')
    business_date = fields.Date(required=True, default=lambda self: fields.Date.context_today(self) - timedelta(days=1), string='영업일')
    request_key = fields.Char(required=True, default=lambda self: str(uuid4()), readonly=True)

    def action_apply(self):
        self.ensure_one()
        job = carried_out(self.connection_id._reconcile_pos_sales, self.business_date.isoformat(), self.request_key)
        return {'type': 'ir.actions.act_window', 'name': '일 매출 대조', 'res_model': RECONCILE, 'res_id': job.id,
                'view_mode': 'form', 'target': 'current'}


class PosSalesCollectionIntake(models.TransientModel):
    _name = 'smb.pos.sales.collection.intake'
    _description = 'Choose how often the running business day of a connection is collected'

    connection_id = fields.Many2one('smb.provider.connection', required=True, readonly=True, string='연결')
    minutes = fields.Integer(required=True, default=10, string='수집 간격(분)')
    request_key = fields.Char(required=True, default=lambda self: str(uuid4()), readonly=True)

    def action_apply(self):
        self.ensure_one()
        carried_out(self.connection_id._set_pos_collection, self.minutes, self.request_key)
        return {'type': 'ir.actions.act_window_close'}


class PosSalesMappingIntake(models.TransientModel):
    _name = 'smb.pos.sales.mapping.intake'
    _description = 'Choose the Odoo product that one provider product code means'

    connection_id = fields.Many2one('smb.provider.connection', required=True, readonly=True, string='연결')
    item_code = fields.Char(required=True, readonly=True, string='상품 코드')
    item_title = fields.Char(readonly=True, string='공급자 상품명')
    product_id = fields.Many2one('product.product', required=True, string='Odoo 상품',
                                 domain="[('sale_ok', '=', True), ('type', '=', 'consu')]")
    request_key = fields.Char(required=True, default=lambda self: str(uuid4()), readonly=True)

    def action_apply(self):
        self.ensure_one()
        carried_out(self.connection_id._map_product, self.item_code, self.product_id, self.request_key)
        return {'type': 'ir.actions.act_window_close'}
