"""Deliver local activities from the current state of registered decision sources."""

import logging
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from odoo import api, fields, models
from odoo.addons.agentic_smb.api.display import term
from odoo.addons.agentic_smb.api.records import ControlError, atomic, digest, lookup, now, remember
from odoo.addons.agentic_smb.api.registries import local_date, next_notice_times, notice_change
from odoo.addons.agentic_smb.api.registries import decision_sources, get_decision_source
from odoo.addons.agentic_smb.api.schedule import format_amount
from odoo.exceptions import AccessError

_logger = logging.getLogger(__name__)
_CRON = 'agentic_smb_workspace.decision_notice_cron'
_SOURCE_NAMES = {
    'agent.proposal': 'Agent 업무 제안',
    'agent.question': 'Agent 질문',
    'core.pack_effect': '외부 전송 승인',
    'operations.incident': '운영 경보',
    'replenishment.purchase': '발주 승인',
    'replenishment.goal_failed': '재고 보충 결과',
    'pos.unmapped_product': 'POS 상품 연결',
}
_SILENT = {'mail_activity_quick_update': True, 'mail_create_nosubscribe': True, 'mail_create_nolog': True}


class DecisionNotice(models.Model):
    _name = 'smb.decision.notice'
    _description = '결정 알림'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'id desc'
    _systray_view = 'kanban'

    name = fields.Char(compute='_compute_card')
    card_reason = fields.Text(compute='_compute_card')
    card_impact = fields.Text(compute='_compute_card')
    card_lines = fields.Text(compute='_compute_card')
    card_expires_at = fields.Datetime(compute='_compute_card')
    card_expiry_text = fields.Char(compute='_compute_card')
    card_amount = fields.Char(compute='_compute_card')
    card_store = fields.Char(compute='_compute_card')
    card_decider = fields.Char(compute='_compute_card')
    card_author = fields.Char(compute='_compute_card')
    can_approve = fields.Boolean(compute='_compute_card')
    can_answer = fields.Boolean(compute='_compute_card')
    can_decline = fields.Boolean(compute='_compute_card')
    can_snooze = fields.Boolean(compute='_compute_card')
    can_acknowledge = fields.Boolean(compute='_compute_card')
    can_reopen = fields.Boolean(compute='_compute_card')
    can_skip = fields.Boolean(compute='_compute_card')
    user_id = fields.Many2one('res.users', required=True, readonly=True, index=True, ondelete='cascade', string='받는 사람')
    source_kind = fields.Selection(list(_SOURCE_NAMES.items()), required=True, readonly=True, string='종류')
    source_ref = fields.Char(required=True, readonly=True)
    source_res_id = fields.Integer(required=True, readonly=True)
    store_id = fields.Many2one('smb.store', required=True, readonly=True, index=True, ondelete='cascade', string='사업장')
    recipient_reason = fields.Selection([('decider', '결정할 사람'), ('creator', '만든 사람'), ('owner', '목표를 맡긴 사람'),
                                        ('manager', '사업장 관리자'), ('delegate', '대신 결정'),
                                        ('requester', '제안을 요청한 사람'), ('answerer', '답변할 사람')],
                                       required=True, readonly=True, string='받는 이유')
    reminded_at = fields.Datetime(readonly=True, string='기한 임박 알림 시각')
    expiry_notified_at = fields.Datetime(readonly=True, string='기한 만료 알림 시각')
    snoozed_until = fields.Datetime(readonly=True)
    acknowledged_at = fields.Datetime(readonly=True)

    _notice_unique = models.Constraint('UNIQUE(user_id, source_kind, source_ref)', '받는 사람과 원본이 같은 알림은 한 건만 있을 수 있습니다.')

    def _source_card(self):
        self.ensure_one()
        try:
            source = get_decision_source(self.env, self.source_kind)
            return source._decision_card(self.source_ref)
        except (AccessError, KeyError):
            return None

    @api.depends('source_kind', 'source_ref', 'store_id', 'snoozed_until', 'acknowledged_at')
    @api.depends_context('uid', 'company')
    def _compute_card(self):
        for notice in self:
            card = notice._source_card()
            actions = card.actions if card and not notice.acknowledged_at else ()
            notice.name = card.question if card else _SOURCE_NAMES.get(notice.source_kind, '결정 알림')
            notice.card_reason = card.reason if card else False
            notice.card_impact = card.impact if card else False
            notice.card_lines = '\n'.join(
                f'{line.item} · {line.quantity}개 × {format_amount(line.unit_price_minor)} = {format_amount(line.amount_minor)}'
                for line in card.lines) if card else False
            notice.card_expires_at = card.expires_at.replace(tzinfo=None) if card and card.expires_at else False
            notice.card_expiry_text = card.expiry_text if card else False
            notice.card_amount = format_amount(card.amount_minor) if card and card.amount_minor is not None else False
            notice.card_store = (
                f'{term(notice.with_company(notice.store_id.company_id).env, "site")} · {notice.store_id.name}'
                if notice.store_id else False)
            notice.card_decider = card.decider_name if card else False
            notice.card_author = card.document_author_name if card else False
            notice.can_approve = 'approve' in actions
            notice.can_answer = 'answer' in actions
            notice.can_decline = 'decline' in actions
            notice.can_snooze = bool(card and card.status == 'pending' and 'approve' in actions)
            notice.can_acknowledge = 'acknowledge' in actions
            notice.can_reopen = 'reopen' in actions
            notice.can_skip = bool(card and card.status == 'expired' and not notice.acknowledged_at)

    @atomic
    def _act(self, action, values=None):
        self.ensure_one()
        self.check_access('read')
        values = values or {}
        try:
            source = get_decision_source(self.env, self.source_kind)
        except KeyError as error:
            raise ControlError('decision_action_unavailable', 403) from error
        if action in ('snooze', 'skip'):
            card = self._source_card()
            stamp = now(self.env)
            if action == 'snooze' and card and card.status == 'pending' and 'approve' in card.actions:
                if not self.snoozed_until or stamp >= self.snoozed_until:
                    self.sudo().snoozed_until = min(stamp + timedelta(minutes=30), card.expires_at.replace(tzinfo=None))
                return True
            if action == 'skip' and card and card.status == 'expired':
                self._acknowledge()
                return True
            raise ControlError('decision_action_unavailable', 403)
        record_args = {**values, 'source_ref': self.source_ref, 'store_id': self.store_id.id, 'record_id': self.source_res_id}
        key = digest([self.id, action])
        if action == 'open':
            return source._decision_act(action, record_args, key)
        route = 'decision_notice.act'
        cached, kh, rh = lookup(self.env, route, key, [action, record_args])
        if cached:
            return cached.response_payload['result']
        result = source._decision_act(action, record_args, key)
        if result is True or (action == 'reopen' and isinstance(result, dict) and result.get('tag') == 'display_notification'):
            self._acknowledge()
            remember(self.env, self.store_id, route, kh, rh, {'result': result})
        return result

    def _acknowledge(self):
        record = self.sudo()
        if not record.acknowledged_at:
            record.acknowledged_at = now(self.env)
        record.activity_ids.unlink()

    def action_approve(self):
        return self._act('approve')

    def action_answer(self):
        return self._act('answer')

    def action_decline(self):
        self.ensure_one()
        self.check_access('read')
        if not self.can_decline:
            raise ControlError('decision_action_unavailable', 403)
        return {'type': 'ir.actions.act_window', 'name': '거절 이유', 'res_model': 'smb.decision.reason',
                'views': [(False, 'form')], 'target': 'new', 'context': {'default_notice_id': self.id}}

    def action_snooze(self):
        return self._act('snooze')

    def action_skip(self):
        return self._act('skip')

    def action_reopen(self):
        return self._act('reopen')

    def action_acknowledge(self):
        return self._act('acknowledge')

    def action_open_source(self):
        try:
            return self._act('open')
        except ControlError as error:
            raise AccessError('원본을 열 수 없습니다.') from error

    @api.model
    def _reconcile(self, *, at=None):
        if not self.env.su:
            raise AccessError('예약 작업 계정에서만 알림을 갱신할 수 있습니다.')
        stamp = at or datetime.now(timezone.utc)
        recent = stamp.replace(tzinfo=None) - timedelta(days=1)
        notice_model = self.with_context(**_SILENT)
        cards = []
        for source in decision_sources(notice_model.env):
            cards.extend(notice_model._reconcile_source(source, stamp, recent))
        notice_model._schedule_trigger(next_notice_times(cards, stamp))

    def _reconcile_source(self, source, stamp, recent):
        try:
            with self.env.cr.savepoint():
                source._decision_expire()
                cards = {card.source_ref: card for card in source._notice_cards(recent)}
        except Exception:
            _logger.exception('Could not read decision source %s', source.kind)
            return ()
        active = self.search([('source_kind', '=', source.kind), ('activity_ids', '!=', False)])
        for ref in sorted(set(cards) | set(active.mapped('source_ref'))):
            try:
                with self.env.cr.savepoint():
                    self.env.cr.execute('SELECT pg_try_advisory_xact_lock(hashtextextended(%s, 0))', [f'smb.decision.notice/{source.kind}/{ref}'])
                    if self.env.cr.fetchone()[0]:
                        card = cards[ref] if ref in cards else source._decision_card(ref)
                        self._reconcile_request(source, ref, card, stamp)
            except Exception:
                _logger.exception('Could not update decision notice %s/%s', source.kind, ref)
        return cards.values()

    def _reconcile_request(self, source, ref, card, stamp):
        notices = {notice.user_id.id: notice for notice in self.search([('source_kind', '=', source.kind), ('source_ref', '=', ref)])}
        recipients = {}
        if card and card.status in ('open', 'pending', 'expired'):
            record = self.env[source.model].browse(card.record_id)
            recipients = {uid: reason for uid, reason in source._decision_recipients(record).items()
                          if reason != 'creator' or card.status == 'expired'}
        for uid in notices.keys() | recipients.keys():
            notice = notices.get(uid, self.browse())
            if uid not in recipients:
                notice.activity_ids.unlink()
                continue
            change = notice_change(card, stamp, exists=bool(notice), reminded=bool(notice.reminded_at),
                                   expiry_notified=bool(notice.expiry_notified_at))
            if change == 'close':
                notice.activity_ids.unlink()
            elif change and not notice.acknowledged_at:
                if not notice:
                    notice = self.create({'user_id': uid, 'source_kind': card.kind, 'source_ref': ref, 'source_res_id': card.record_id,
                                          'store_id': card.store_id, 'recipient_reason': recipients[uid]})
                notice._deliver(card, change, stamp)

    def _deliver(self, card, change, stamp):
        self.ensure_one()
        when = card.opened_at
        summary = card.question
        if card.expires_at:
            due = card.expires_at.astimezone(ZoneInfo(card.timezone))
            summary = f'{summary} {due:%m/%d %H:%M}까지 결정해 주세요.'
        if change == 'remind':
            summary = f'기한 1시간 이내 · {summary}'
            self.reminded_at = stamp.replace(tzinfo=None)
            if self.activity_ids:
                self.activity_ids.write({'summary': summary})
                return
        elif change == 'expire':
            item = f'{card.lines[0].item} ' if card.lines else ''
            summary = f'승인 기한이 지나 {item}발주 초안을 취소했습니다.'
            when = stamp
            self.expiry_notified_at = stamp.replace(tzinfo=None)
            self.activity_ids.unlink()
        self.activity_schedule('mail.mail_activity_data_todo', date_deadline=local_date(when, card.timezone),
                               summary=summary, user_id=self.user_id.id)

    def _schedule_trigger(self, times):
        if times:
            cron = self.env.ref(_CRON)
            wanted = {time.replace(tzinfo=None, microsecond=0) + timedelta(seconds=bool(time.microsecond)) for time in times}
            existing = self.env['ir.cron.trigger'].search([('cron_id', '=', cron.id), ('call_at', 'in', sorted(wanted))])
            pending = sorted(wanted - set(existing.mapped('call_at')))
            if pending:
                cron._trigger(at=pending)
