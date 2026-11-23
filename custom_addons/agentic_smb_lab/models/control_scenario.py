from datetime import timedelta
from uuid import uuid4

from odoo import fields, models

from odoo.addons.agentic_smb.models.control_record import ControlError, atomic, now, role
from odoo.addons.agentic_smb.models.agent_profile import PROFILE_KEY


class SmbControlScenario(models.TransientModel):
    _name = 'smb.control.scenario'
    _description = 'Create a synthetic I2 goal and delegation'

    store_id = fields.Many2one('smb.store', required=True, string='사업장')
    name = fields.Char(required=True, default='I2 합성 실행', string='실행 환경 이름')
    amount_minor = fields.Char(required=True, default='10000', string='요청 금액(원)')
    limit_minor = fields.Char(required=True, default='50000', string='합성 예산(원)')
    due_at = fields.Datetime(required=True, default=lambda self: now(self.env) + timedelta(hours=1), string='기한')
    intent_ref = fields.Char(required=True, default=lambda self: 'intent-' + uuid4().hex, string='업무 번호')
    existing_deployment_id = fields.Many2one('smb.agent.deployment', string='기존 시험 배치')
    existing_delegation_id = fields.Many2one('smb.delegation', string='기존 위임')
    use_agent_sdk = fields.Boolean(string='SDK·모델 시험 사용')
    agent_instruction = fields.Text(string='Agent 업무 요청', default='현재 목표와 위임·예산을 조회하고, 허용 범위 안에서 요청 금액의 합성 업무를 한 번 실행한 뒤 결과를 확인해 주세요.')
    agent_max_calls = fields.Integer(default=4, string='최대 모델 호출 수')
    agent_token_limit = fields.Integer(default=44000, string='모델 토큰 한도')
    agent_cost_usd = fields.Char(default='0.006', string='모델 비용 한도(USD)')

    @atomic
    def action_start(self):
        self.ensure_one()
        self.check_access('read')
        role(self.env, 'manager')
        if bool(self.existing_deployment_id) != bool(self.existing_delegation_id):
            raise ControlError('select_deployment_and_delegation', 422)
        if self.existing_deployment_id:
            deployment, delegation = self.existing_deployment_id, self.existing_delegation_id
            if deployment.store_id != self.store_id or delegation.store_id != self.store_id:
                raise ControlError('store_mismatch', 403)
        else:
            setup = self.env['smb.agent.deployment']._setup(self.store_id, self.name, self.limit_minor, 'setup-' + str(self.id))
            deployment = self.env['smb.agent.deployment'].search([('public_id', '=', setup['deployment_ref'])], limit=1)
            delegation = self.env['smb.delegation'].search([('public_id', '=', setup['delegation_ref'])], limit=1)
        if self.use_agent_sdk:
            deployment._activate({'profile': PROFILE_KEY}, deployment.revision)
        goal = self.env['smb.goal']._start(deployment, delegation, self.intent_ref, self.amount_minor, self.due_at, 'start-' + str(self.id))
        if self.use_agent_sdk:
            goal._configure_agent(self.agent_instruction, self.agent_max_calls, self.agent_token_limit, self.agent_cost_usd)
        return {'type': 'ir.actions.act_window', 'name': '합성 Goal', 'res_model': 'smb.goal',
                'res_id': goal.id, 'view_mode': 'form', 'target': 'current'}
