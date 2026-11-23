"""Map existing records to decision cards in the caller's Odoo environment."""

from datetime import timezone

from odoo import SUPERUSER_ID
from odoo.exceptions import AccessError
from odoo.fields import Domain

from ..decision_card_contract import ALERT_ACTIONS, APPROVAL_ACTIONS, DecisionCard, LATE_DECISION, SOURCE_ACTIONS
from .control_record import ControlError, now, role

_SOURCES = {}


def decision_source(kind):
    def register(source):
        if kind not in SOURCE_ACTIONS or kind in _SOURCES:
            raise ValueError(f'Invalid or duplicate decision source: {kind}')
        source.kind = kind
        _SOURCES[kind] = source
        return source
    return register


def get_decision_source(env, kind):
    source = _SOURCES[kind]
    if source.model not in env:
        raise KeyError(kind)
    return source(env)


def decision_sources(env):
    return tuple(source(env) for source in _SOURCES.values() if source.model in env)


def decision_source_names(module):
    prefix = f'odoo.addons.{module}.'
    return {kind for kind, source in _SOURCES.items() if source.__module__.startswith(prefix)}


def utc(value):
    return value.replace(tzinfo=timezone.utc) if value else None


class DecisionSource:
    model = ''
    domain = ()
    delegable = False

    def __init__(self, env):
        self.env = env

    def _decision_cards(self, domain=()):
        for record in self.env[self.model].search(Domain(self.domain) & Domain(domain)):
            yield self._card(record)

    def _decision_card(self, source_ref):
        return next(self._decision_cards([('public_id', '=', source_ref)]), None)

    def _notice_cards(self, since):
        return self._decision_cards()

    def _make_card(self, record, *, question, status, actions, source_ref=None, reason='', impact='', evidence=(),
                   amount_minor=None, lines=(), opened_at=None, expires_at=None, expiry_text='', decided_by_id=None, decided_at=None,
                   decider_name='', document_author_name=''):
        return DecisionCard(kind=self.kind, source_ref=source_ref or record.public_id, record_id=record.id,
                            store_id=record.store_id.id, timezone=record.store_id.timezone, question=question, reason=reason,
                            impact=impact, amount_minor=amount_minor, lines=lines, evidence=evidence,
                            opened_at=utc(opened_at or record.create_date), expires_at=utc(expires_at), expiry_text=expiry_text,
                            actions=actions, status=status, decided_by_id=decided_by_id or None, decided_at=utc(decided_at),
                            decider_name=decider_name, document_author_name=document_author_name)

    def _decision_act(self, action, values, key):
        if action == 'open':
            record = self.env[self.model].browse(values['record_id']).exists()
            if not record or not record.has_access('read') or record.store_id.id != values['store_id']:
                raise ControlError('decision_action_unavailable', 403)
            return {'type': 'ir.actions.act_window', 'res_model': self.model, 'res_id': record.id,
                    'view_mode': 'form', 'views': [(False, 'form')], 'target': 'current'}
        card = self._decision_card(values['source_ref'])
        if not card or card.store_id != values['store_id']:
            raise ControlError('decision_action_unavailable', 403)
        if action == 'approve' and card.status == 'expired':
            return self._decision_message(LATE_DECISION)
        if action not in card.actions:
            raise ControlError('decision_action_unavailable', 403)
        record = self._read(self.env[self.model].browse(card.record_id))
        return self._act_record(record, action, values, key)

    def _act_record(self, record, action, values, key):
        if action == 'acknowledge':
            return True
        raise ControlError('decision_action_unavailable', 403)

    def _decision_message(self, message, *, kind='warning'):
        return {'type': 'ir.actions.client', 'tag': 'display_notification',
                'params': {'message': message, 'type': kind, 'sticky': False}}

    def _read(self, record):
        record = record.with_env(self.env)
        record.check_access('read')
        return record

    def _people(self, store):
        service_groups = set(self.env.ref('agentic_smb.privilege_smb_service').sudo().group_ids.ids)
        return store.sudo().member_ids.filtered(
            lambda user: user.id != SUPERUSER_ID and user.active and not user.share and store.company_id in user.company_ids
            and service_groups.isdisjoint(user._get_group_ids()))

    def _decision_recipients(self, record):
        members = self._people(self._read(record).store_id)
        manager = self.env.ref('agentic_smb.group_smb_manager').id
        return {user.id: 'manager' for user in members if manager in user._get_group_ids()}

    def _decision_expire(self):
        return 0

    def _expire(self, method):
        if not self.env.su:
            raise AccessError('예약 작업 계정에서만 기한이 지난 요청을 처리할 수 있습니다.')
        return getattr(self.env[self.model], method)()


@decision_source('core.pack_effect')
class PackEffectSource(DecisionSource):
    model = 'smb.pack.effect'

    def _notice_cards(self, since):
        return self._decision_cards([('status', '=', 'pending')])

    def _card(self, effect):
        return self._make_card(
            effect, question='이 내용을 외부로 보내시겠습니까?', reason=effect.headline or '',
            impact=effect.message_text, amount_minor=effect.amount_minor, evidence=(effect.run_id.public_id,),
            opened_at=effect.proposed_at, expires_at=effect.expires_at, expiry_text='기한이 지나면 전송하지 않습니다.',
            actions=APPROVAL_ACTIONS if effect.status == 'pending' else ('open',), status=effect.status,
            decided_by_id=effect.decided_by_id.id, decided_at=effect.decided_at)

    def _decision_expire(self):
        return self._expire('_expire_lapsed')

    def _act_record(self, effect, action, values, key):
        if action == 'approve':
            role(self.env, 'manager')
            delegations = self.env['smb.delegation']
            if effect.expires_at <= now(self.env):
                effect._approve(delegations, key)
                return self._decision_message(LATE_DECISION)
            amount = int(effect.amount_minor)
            matching = delegations
            for grant in delegations.search([('store_id', '=', effect.store_id.id), ('status', '=', 'active')]):
                try:
                    grant._usable_for(effect.send_tool_key, effect.counterparty_ref, amount)
                    budget = grant.budget_id
                    if int(budget.committed_minor) + int(budget.reserved_minor) + amount <= int(budget.limit_minor):
                        matching |= grant
                except ControlError:
                    continue
            if len(matching) != 1:
                return effect.action_open_approve()
            return (self._decision_message(LATE_DECISION) if effect._approve(matching, key).status == 'expired' else True)
        if action == 'decline':
            effect._decline(values.get('reason'), key)
            return True
        if action == 'withdraw':
            effect._withdraw(values.get('reason'), key)
            return True
        return super()._act_record(effect, action, values, key)


@decision_source('operations.incident')
class OperationsIncidentSource(DecisionSource):
    model = 'smb.operations.incident'

    def _notice_cards(self, since):
        return self._decision_cards([('status', '=', 'open')])

    def _card(self, incident):
        return self._make_card(
            incident, question=f'{incident.connection_id.name}의 운영 경보를 확인해 주세요.',
            reason=incident.detail, evidence=(incident.public_id,), opened_at=incident.delivered_at,
            actions=ALERT_ACTIONS, status='open' if incident.status == 'open' else 'closed',
            decided_by_id=incident.acknowledged_by_id.id, decided_at=incident.acknowledged_at)

    def _act_record(self, incident, action, values, key):
        if action == 'acknowledge':
            return incident.action_acknowledge()
        return super()._act_record(incident, action, values, key)
