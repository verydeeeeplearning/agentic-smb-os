"""Live effects of a tool pack: a verified draft, the owner's approval and the one authorization to send it.

A tool pack may declare one send tool for its draft. The Agent cannot call it. When a run is verified and live effects are
on, the server opens one effect request for the draft. The store owner approves it with a delegation, which says how much
may go to which counterparty and until when. Only then can the executor ask to send it, and the server checks everything
again under row locks: the approval, the expiry, the draft, the pack, the live switch, the delegation and the budget. The
authorization is given once. A response that is lost is never answered with a second send: the executor looks the request up
at the provider first, and sends again only the same request with the same idempotency key.

Every change of ``status`` goes through ``pack_effect_states``. This file has no other rule about which state may follow which.
"""

import hashlib
import hmac
import logging
from datetime import timedelta
from uuid import uuid4

from odoo import api, fields, models

from .. import pack_effect_states as states
from .. import pack_effect_view as display
from .. import tool_pack_contract as contract
from ..platform_limits import LIMITS
from .control_record import ControlError, atomic, digest, identifier, iso, money, now, role, signature, token
from .pack_handlers import SEND_HANDLERS, handler
from .tool_pack import require_pack

_logger = logging.getLogger(__name__)

LIVE_SETTING = 'agentic_smb.live_effects'
EXPIRY = timedelta(hours=LIMITS['approval.window_hours'])
WAITING = (states.PENDING, states.APPROVED)  # the states from which the time limit ends a request
REASON_LIMIT = 256
DECISION_TITLE = {'approve': '요청 승인', 'decline': '요청 거절', 'withdraw': '요청 철회'}
RECEIPT_KEYS = frozenset({'effect_ref', 'dispatch_ref', 'payload_hash', 'outcome', 'actual_amount_minor', 'provider_request_id'})


def live_effects_on(env):
    """Live effects are on only when the database setting is exactly ``1``. Anything else, or no setting, is off."""
    return env['ir.config_parameter'].sudo().get_str(LIVE_SETTING).strip() == '1'


def require_live(env):
    if not live_effects_on(env):
        raise ControlError('live_effects_off', 403)


def reason_text(reason):
    if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= REASON_LIMIT:
        raise ControlError('invalid_reason', 422)
    return reason.strip()


class PackEffect(models.Model):
    _name = 'smb.pack.effect'
    _inherit = 'smb.control.record'
    _description = 'One draft of a tool pack that the owner may let go outside the database'
    _order = 'id desc'

    draft_id = fields.Many2one('smb.tool.draft', required=True, readonly=True, ondelete='restrict', check_company=True, index=True)
    run_id = fields.Many2one('smb.pack.run', required=True, readonly=True, ondelete='restrict', check_company=True)
    pack_ref = fields.Char(required=True, readonly=True)
    send_tool_key = fields.Char(required=True, readonly=True)
    counterparty_ref = fields.Char(required=True, readonly=True)
    amount_minor = fields.Char(required=True, readonly=True)
    currency = fields.Char(required=True, readonly=True)
    payload = fields.Json(required=True, readonly=True)
    payload_hash = fields.Char(required=True, readonly=True)
    draft_hash = fields.Char(required=True, readonly=True)
    status = fields.Selection(states.SELECTION, required=True, readonly=True)
    revision = fields.Integer(required=True, readonly=True)
    proposed_at = fields.Datetime(required=True, readonly=True)
    expires_at = fields.Datetime(required=True, readonly=True)
    delegation_id = fields.Many2one('smb.delegation', readonly=True, ondelete='restrict', check_company=True)
    budget_id = fields.Many2one('smb.budget.account', readonly=True, ondelete='restrict', check_company=True)
    decided_by_id = fields.Many2one('res.users', readonly=True, ondelete='restrict')
    decided_at = fields.Datetime(readonly=True)
    decision_reason = fields.Char(readonly=True)
    reservation_state = fields.Selection([('none', '없음'), ('held', '예약 유지'), ('committed', '확정 정산'), ('released', '해제')],
                                         required=True, readonly=True)
    reserved_minor = fields.Char(required=True, readonly=True)
    settled_minor = fields.Char(readonly=True)
    dispatch_ref = fields.Char(readonly=True)
    dispatch_token_hash = fields.Char(readonly=True)
    dispatch_authorized_at = fields.Datetime(readonly=True)
    ticket_issued_at = fields.Datetime(readonly=True)
    policy_violation = fields.Char(readonly=True)
    receipt_ids = fields.One2many('smb.pack.effect.receipt', 'effect_id', readonly=True)
    # Text for the owner's screen. It is computed from the stored request, so it can never differ from what the server will send.
    amount_display = fields.Char(compute='_compute_display')
    message_text = fields.Text(compute='_compute_display')
    headline = fields.Char(compute='_compute_display')

    _draft_unique = models.Constraint('UNIQUE(draft_id)', 'A draft has at most one effect request.')

    @api.depends('amount_minor', 'currency', 'payload')
    def _compute_display(self):
        for effect in self:
            effect.amount_display = display.format_amount(effect.amount_minor, effect.currency)
            effect.message_text = display.describe_message(effect.payload)
            effect.headline = display.headline(effect.payload)

    # --- the buttons of the owner's screen -------------------------------------------------------------------------

    def _open_decision(self, kind, **defaults):
        """The wizard that approves, declines or withdraws this request. ``defaults`` fill its fields, for example a new delegation."""
        self.ensure_one()
        role(self.env, 'manager')
        effect = self._scope()
        context = {'default_effect_id': effect.id, 'default_kind': kind, **{f'default_{name}': value for name, value in defaults.items()}}
        return {'type': 'ir.actions.act_window', 'name': DECISION_TITLE[kind], 'res_model': 'smb.pack.effect.decision', 'view_mode': 'form',
                'target': 'new', 'context': context}

    def action_open_grant(self):
        """The wizard that makes the budget and the delegation for this request. The amount of the request is the first limit."""
        self.ensure_one()
        role(self.env, 'manager')
        effect = self._scope()
        return {'type': 'ir.actions.act_window', 'name': '위임 만들기', 'res_model': 'smb.pack.effect.grant', 'view_mode': 'form',
                'target': 'new', 'context': {'default_effect_id': effect.id, 'default_amount_limit_minor': effect.amount_minor}}

    def action_open_approve(self):
        return self._open_decision('approve')

    def action_open_decline(self):
        return self._open_decision('decline')

    def action_open_withdraw(self):
        return self._open_decision('withdraw')

    # --- the only way status changes ------------------------------------------------------------------------------

    def _move(self, event, **values):
        try:
            status = states.next_state(self.status, event)
        except states.EffectStateError as error:
            raise ControlError(error.code) from error
        self._set(dict(values, status=status, revision=self.revision + 1))
        return self

    def _record(self, kind, **extra):
        self._event('pack.effect.' + kind, dict(extra, effect_ref=self.public_id, run_ref=self.run_id.public_id,
                                                status=self.status, revision=self.revision))

    def _lapsed(self):
        """Move an effect that waited past its time to ``expired``. The caller must stop when this is true."""
        if self.status in WAITING and self.expires_at <= now(self.env):
            self._move('expire')
            self._record('expired')
            return True
        return False

    @atomic
    def _expire_one(self):
        """Lock one request, look at it again, and expire it if it is still waiting past its time."""
        self._lock()  # an authorization that committed first has changed the status by now
        return 1 if self._lapsed() else 0

    @api.model
    def _expire_lapsed(self):
        """Expire every request that waited past its time. The scheduled job calls this; the caller is not a store member.

        A request that cannot be expired is logged and left for the next run, so one bad request never blocks the others.
        Returns how many requests it expired."""
        waiting = self.sudo().search([('status', 'in', WAITING), ('expires_at', '<=', now(self.env))])
        expired = 0
        for effect in waiting:
            try:
                expired += effect._expire_one()
            except Exception as error:  # noqa: BLE001 - the job must go on with the other requests
                _logger.warning('could not expire effect request %s: %s', effect.public_id, error)
        return expired

    # --- opening ----------------------------------------------------------------------------------------------------

    def _open(self, draft):
        """Open the pending effect for a verified draft, or return the one that exists, or nothing when the pack sends nothing.

        The caller has checked who is asking, the live switch and that the run is verified."""
        existing = self.sudo().search([('draft_id', '=', draft.id)], limit=1)
        if existing:
            return existing.with_env(self.env)
        pack = contract.REGISTRY.get(draft.pack_ref)
        sender = pack.send_tool if pack else None
        if not sender or sender.sends != draft.tool_key:
            return self.browse()
        sends = handler(SEND_HANDLERS, sender.key)(self.env, draft)
        counterparty, amount = identifier(sends['counterparty_ref']), money(sends['amount_minor'], zero=True)
        if sends['currency'] != 'KRW':
            raise ControlError('invalid_send', 500)
        payload = {'tool_key': sender.key, 'draft_ref': draft.public_id, 'draft_hash': draft.payload_hash, **sends}
        stamp = now(self.env)
        effect = self._make(draft.store_id, {
            'draft_id': draft.id, 'run_id': draft.run_id.id, 'pack_ref': draft.pack_ref, 'send_tool_key': sender.key,
            'counterparty_ref': counterparty, 'amount_minor': str(amount), 'currency': sends['currency'], 'payload': payload,
            'payload_hash': digest(payload), 'draft_hash': draft.payload_hash, 'status': states.INITIAL, 'revision': 1,
            'proposed_at': stamp, 'expires_at': stamp + EXPIRY, 'reservation_state': 'none', 'reserved_minor': '0'})
        effect._record('proposed', counterparty_ref=counterparty, amount_minor=str(amount), payload_hash=effect.payload_hash)
        return effect

    @atomic
    def _propose(self, draft, key):
        """A manager asks for an effect request of a verified draft, for example when live effects were turned on later."""
        role(self.env, 'manager')
        draft = draft.with_env(self.env)._scope(active=True)
        identifier(key)
        require_live(self.env)
        if draft.run_id.status != 'verified':
            raise ControlError('run_not_verified')
        if draft.run_id.version_id.publication_kind != 'published_asset':
            raise ControlError('published_asset_required')
        require_pack(self.env, draft.pack_ref)
        effect = self._open(draft)
        if not effect:
            raise ControlError('pack_has_no_send_tool')
        return effect._scope()

    # --- the owner ------------------------------------------------------------------------------------------------------

    @atomic
    def _approve(self, delegation, key):
        role(self.env, 'manager')
        effect = self._scope(active=True)
        identifier(key)
        effect._lock()
        if effect._lapsed():
            return effect
        if effect.status == states.APPROVED and effect.delegation_id.id == delegation.id:
            return effect
        if not states.can(effect.status, 'approve'):
            raise ControlError('effect_transition_invalid')
        effect.run_id._require_tool(effect.send_tool_key, 'decide', self.env.user)
        effect.run_id._require_tool(effect.draft_id.tool_key, 'call')
        delegation = delegation.with_env(self.env)._scope(active=True)
        if delegation.store_id != effect.store_id:
            raise ControlError('delegation_store_mismatch', 403)
        amount = int(effect.amount_minor)
        delegation._usable_for(effect.send_tool_key, effect.counterparty_ref, amount)
        budget = delegation.budget_id
        if int(budget.committed_minor) + int(budget.reserved_minor) + amount > int(budget.limit_minor):
            raise ControlError('budget_exhausted')
        effect._move('approve', delegation_id=delegation.id, budget_id=budget.id, decided_by_id=self.env.uid, decided_at=now(self.env))
        effect._record('approved', delegation_ref=delegation.public_id, budget_ref=budget.public_id)
        return effect

    def _close(self, event, target, reason, key):
        role(self.env, 'manager')
        effect = self._scope(active=True)
        identifier(key)
        reason = reason_text(reason)
        effect._lock()
        if effect.status == target and effect.decision_reason == reason:
            return effect
        effect._move(event, decided_by_id=self.env.uid, decided_at=now(self.env), decision_reason=reason)
        effect._record(target, reason=reason)
        return effect

    @atomic
    def _decline(self, reason, key):
        return self._close('decline', states.DECLINED, reason, key)

    @atomic
    def _withdraw(self, reason, key):
        return self._close('withdraw', states.WITHDRAWN, reason, key)

    # --- the executor ----------------------------------------------------------------------------------------------------

    def _check_unchanged(self):
        """The draft and the request must still be exactly what the owner approved."""
        effect, draft = self, self.draft_id
        if (draft.payload_hash != effect.draft_hash or digest(draft.payload) != draft.payload_hash
                or digest(effect.payload) != effect.payload_hash or effect.run_id.status != 'verified'):
            raise ControlError('effect_payload_changed')
        sends = handler(SEND_HANDLERS, effect.send_tool_key)(self.env, draft)
        expected = {'tool_key': effect.send_tool_key, 'draft_ref': draft.public_id, 'draft_hash': draft.payload_hash, **sends}
        if digest(expected) != effect.payload_hash:
            raise ControlError('effect_payload_changed')

    def _ticket(self, first):
        effect = self
        if effect.status not in (states.DISPATCHED, states.UNKNOWN):
            return {'effect_ref': effect.public_id, 'status': effect.status, 'send_allowed': False}
        return {'effect_ref': effect.public_id, 'status': effect.status, 'dispatch_ref': effect.dispatch_ref,
                'payload': effect.payload, 'payload_hash': effect.payload_hash, 'idempotency_key': effect.public_id,
                'dispatch_token': token(self.env, 'effect-dispatch', effect.public_id, effect.dispatch_ref),
                'send_allowed': first, 'same_request_retry_supported': True}

    @atomic
    def _authorize(self):
        """Give the one authorization to send. A second call returns the same ticket and never allows another send."""
        role(self.env, 'executor')
        effect = self._scope(active=True)
        effect._lock()
        if effect.status in (states.DISPATCHED, states.UNKNOWN, states.EXPIRED):
            return effect._ticket(first=False)
        if effect.status == states.APPROVED and effect._lapsed():
            return effect._ticket(first=False)
        if effect.status != states.APPROVED:
            raise ControlError('effect_not_approved')
        require_live(self.env)
        require_pack(self.env, effect.pack_ref)
        effect.run_id._require_tool(effect.send_tool_key, 'decide', effect.decided_by_id)
        effect.run_id._require_tool(effect.draft_id.tool_key, 'call')
        effect._check_unchanged()
        delegation = effect.delegation_id
        delegation._lock()
        budget = delegation.budget_id
        budget._lock()
        amount = int(effect.amount_minor)
        delegation._usable_for(effect.send_tool_key, effect.counterparty_ref, amount)
        if int(budget.committed_minor) + int(budget.reserved_minor) + amount > int(budget.limit_minor):
            raise ControlError('budget_exhausted')
        budget._set({'reserved_minor': str(int(budget.reserved_minor) + amount), 'revision': budget.revision + 1})
        dispatch_ref, stamp = str(uuid4()), now(self.env)
        dispatch_token = token(self.env, 'effect-dispatch', effect.public_id, dispatch_ref)
        effect._move('authorize', dispatch_ref=dispatch_ref, dispatch_token_hash=hashlib.sha256(dispatch_token.encode()).hexdigest(),
                     dispatch_authorized_at=stamp, ticket_issued_at=stamp, reservation_state='held', reserved_minor=str(amount))
        effect._record('dispatch_authorized', dispatch_ref=dispatch_ref, amount_minor=str(amount))
        return effect._ticket(first=True)

    @atomic
    def _unknown(self):
        """The executor does not know whether the provider acted. It must look the request up before it sends anything."""
        role(self.env, 'executor')
        effect = self._scope(active=True)
        effect._lock()
        if effect.status == states.UNKNOWN:
            return effect
        effect._move('lose')
        effect._record('unknown', dispatch_ref=effect.dispatch_ref)
        return effect

    @atomic
    def _receive(self, payload, receipt_signature):
        role(self.env, 'executor')
        effect = self._scope(active=True)
        if not isinstance(payload, dict) or set(payload) != RECEIPT_KEYS:
            raise ControlError('invalid_evidence', 422)
        actual = money(payload['actual_amount_minor'], zero=True)
        identifier(payload['provider_request_id'])
        outcome = payload['outcome']
        if outcome not in ('confirmed', 'rejected') or (outcome == 'rejected' and actual != 0):
            raise ControlError('invalid_evidence', 422)
        effect._lock()
        if (payload['effect_ref'], payload['dispatch_ref'], payload['payload_hash']) != (effect.public_id, effect.dispatch_ref, effect.payload_hash):
            raise ControlError('evidence_scope', 403)
        if not isinstance(receipt_signature, str) or not hmac.compare_digest(signature(self.env, payload), receipt_signature):
            raise ControlError('evidence_signature', 403)
        receipts, receipt_hash = self.env['smb.pack.effect.receipt'], digest(payload)
        if receipts.sudo().search_count([('effect_id', '=', effect.id), ('receipt_hash', '=', receipt_hash)]):
            return effect
        if effect.status not in (states.DISPATCHED, states.UNKNOWN, states.CONFIRMED, states.REJECTED):
            raise ControlError('evidence_without_authorization')
        receipts._make(effect.store_id, {'effect_id': effect.id, 'receipt_hash': receipt_hash, 'payload': payload,
                                         'receipt_signature': receipt_signature, 'received_at': now(self.env)})
        if effect.status in (states.CONFIRMED, states.REJECTED):
            effect._set({'policy_violation': 'conflicting_evidence'})
            effect._record('conflicting_receipt', receipt_hash=receipt_hash)
            return effect
        budget = effect.budget_id
        budget._lock()
        committed = int(budget.committed_minor) + actual
        budget._set({'reserved_minor': str(int(budget.reserved_minor) - int(effect.reserved_minor)), 'committed_minor': str(committed),
                     'over_limit_minor': str(max(0, committed - int(budget.limit_minor))), 'revision': budget.revision + 1})
        confirmed = outcome == 'confirmed'
        mismatch = confirmed and actual != int(effect.amount_minor)
        effect._move('confirm' if confirmed else 'refuse', reservation_state='committed' if confirmed else 'released',
                     settled_minor=str(actual), policy_violation='actual_amount_mismatch' if mismatch else False)
        effect._record(outcome, actual_minor=str(actual), receipt_hash=receipt_hash)
        return effect

    def _as_payload(self):
        effect = self._scope()
        return {'effect_ref': effect.public_id, 'status': effect.status, 'revision': effect.revision, 'pack_id': effect.pack_ref,
                'tool_key': effect.send_tool_key, 'counterparty_ref': effect.counterparty_ref, 'amount_minor': effect.amount_minor,
                'currency': effect.currency, 'payload': effect.payload, 'payload_hash': effect.payload_hash,
                'draft_ref': effect.draft_id.public_id, 'run_ref': effect.run_id.public_id, 'proposed_at': iso(effect.proposed_at),
                'expires_at': iso(effect.expires_at), 'delegation_ref': effect.delegation_id.public_id or None,
                'budget_ref': effect.budget_id.public_id or None, 'decided_at': iso(effect.decided_at),
                'decision_reason': effect.decision_reason or None, 'dispatch_ref': effect.dispatch_ref or None,
                'reservation_state': effect.reservation_state, 'policy_violation': effect.policy_violation or None,
                'receipt_count': len(effect.receipt_ids)}


class PackEffectReceipt(models.Model):
    _name = 'smb.pack.effect.receipt'
    _inherit = 'smb.control.record'
    _description = 'A signed report of what the provider did with one effect request'
    _order = 'id'

    effect_id = fields.Many2one('smb.pack.effect', required=True, readonly=True, ondelete='restrict', check_company=True, index=True)
    receipt_hash = fields.Char(required=True, readonly=True)
    payload = fields.Json(required=True, readonly=True)
    receipt_signature = fields.Char(required=True, readonly=True)
    received_at = fields.Datetime(required=True, readonly=True)

    _receipt_unique = models.Constraint('UNIQUE(effect_id, receipt_hash)', 'The receipt is already recorded.')

    def _set(self, values):
        raise ValueError('Effect receipts are immutable.')
