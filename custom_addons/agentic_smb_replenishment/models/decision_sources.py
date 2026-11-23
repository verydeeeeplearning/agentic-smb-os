from odoo.addons.agentic_smb.api.registries import ALERT_ACTIONS, APPROVAL_ACTIONS, LATE_DECISION, REOPEN_MONITOR, DecisionLine
from odoo.addons.agentic_smb.api.registries import DecisionSource, decision_source
from odoo.addons.agentic_smb.api.records import ControlError, now, role
from odoo.addons.agentic_smb.api.schedule import format_amount
from odoo.fields import Domain


@decision_source('replenishment.purchase')
class PurchaseApprovalSource(DecisionSource):
    model = 'smb.replenishment.approval'
    delegable = True
    required_function = 'purchasing'

    def _notice_cards(self, since):
        recent_expiry = Domain('status', '=', 'expired') & Domain('write_date', '>=', since)
        return self._decision_cards(Domain('status', '=', 'pending') | recent_expiry)

    def _card(self, approval):
        task = approval.task_id
        amount = format_amount(approval.amount_minor)
        line = DecisionLine(approval.product_name, approval.quantity, approval.unit_price_minor, approval.amount_minor)
        user = self.env.user
        owner = task.owner_id
        actions = ('open',)
        if approval.status == 'pending':
            if self.env.su or (user == owner and self._can_purchase(approval, user)):
                actions = APPROVAL_ACTIONS
            elif self._eligible(approval, user, now(self.env)):
                actions = ('open', 'approve', 'decline')
        elif approval.status == 'expired' and (self.env.su or self._may_reopen(task)):
            actions = ('open', 'reopen')
        actor = approval.decided_by_id or (user if 'approve' in actions and not self.env.su else owner)
        return self._make_card(
            approval, question=f'{approval.product_name} {approval.quantity}개를 {amount}에 발주하시겠습니까?',
            reason=f'재고 보충 목표 {task.name}에 필요한 발주입니다.',
            impact=f'{approval.supplier_id.name}에 대한 발주를 확정합니다.', amount_minor=approval.amount_minor,
            lines=(line,), evidence=(task.public_id, approval.run_id.public_id) if approval.run_id else (task.public_id,),
            expires_at=approval.expires_at, expiry_text='기한이 지나면 발주 초안을 취소합니다.',
            actions=actions, status=approval.status, decider_name=actor.name, document_author_name=owner.name,
            decided_by_id=approval.decided_by_id.id, decided_at=approval.decided_at)

    def _decision_recipients(self, approval):
        task = self._read(approval).task_id
        creator = task.monitor_line_id.monitor_id.owner_id or task.owner_id
        candidates = {creator.id: 'creator', task.owner_id.id: 'decider'}
        members = self._people(task.store_id)
        if approval.status == 'pending':
            stamp = now(self.env)
            for member in members - (creator | task.owner_id):
                if self._eligible(approval, member, stamp):
                    candidates[member.id] = 'delegate'
        return {uid: reason for uid, reason in candidates.items() if uid in members.ids}

    def _eligible(self, approval, member, stamp):
        grant = approval._find_delegation(member.id, stamp)
        if not grant:
            return False
        total = self.env['smb.decision.day.total']._amount_at(approval.store_id, 'purchase', stamp)
        try:
            grant._allows(member, self.kind, int(approval.amount_minor), total, stamp)
        except ControlError:
            return False
        return True

    def _can_purchase(self, approval, user):
        try:
            self.env['smb.job.function']._require(user, approval.store_id, ('purchasing',), 'decide')
        except ControlError:
            return False
        return True

    def _may_reopen(self, task):
        if not self.env.user.has_group('agentic_smb_replenishment.group_replenishment_manager'):
            return False
        monitor = task.monitor_line_id.monitor_id
        return self.env.user == (monitor.owner_id if monitor else task.owner_id)

    def _act_record(self, approval, action, values, key):
        if action == 'approve':
            try:
                approval._approve()
            except ControlError as error:
                if error.code == 'approval_expired':
                    return self._decision_message(LATE_DECISION)
                raise
            return True
        if action in ('decline', 'withdraw'):
            (approval._decline if action == 'decline' else approval._withdraw)(values.get('reason'))
            return True
        if action == 'reopen':
            task = approval.task_id
            role(self.env, 'agentic_smb_replenishment.group_replenishment_manager')
            if not self._may_reopen(task):
                raise ControlError('decision_action_unavailable', 403)
            if task.monitor_line_id:
                task.monitor_line_id._reopen()
                return self._decision_message(REOPEN_MONITOR, kind='info')
            action = self.env['ir.actions.actions']._for_xml_id('agentic_smb_replenishment.replenishment_intake_action')
            action['context'] = {
                'default_environment_id': task.environment_id.id,
                'default_target_qty': task.target_qty, 'default_budget_minor': task.budget_minor,
            }
            return action
        return super()._act_record(approval, action, values, key)

    def _decision_expire(self):
        return self._expire('_expire_due')


@decision_source('replenishment.goal_failed')
class FailedGoalSource(DecisionSource):
    model = 'smb.replenishment.task'
    domain = (('status', '=', 'failed'), ('reason', '!=', 'approval_expired'))

    def _notice_cards(self, since):
        return self._decision_cards([('write_date', '>=', since)])

    def _card(self, task):
        reasons = dict(task._fields['reason']._description_selection(task.env))
        return self._make_card(
            task, question=f'{task.name}의 처리 결과를 확인해 주세요.', reason=reasons.get(task.reason, '목표를 완료하지 못했습니다.'),
            evidence=(task.public_id,), opened_at=task.completed_at, actions=ALERT_ACTIONS, status='open')

    def _decision_recipients(self, task):
        task = self._read(task)
        return {task.owner_id.id: 'owner'} if task.owner_id.id in self._people(task.store_id).ids else {}
