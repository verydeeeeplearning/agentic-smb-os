from uuid import uuid4

from odoo import Command, api, fields, models
from odoo.exceptions import UserError

from odoo.addons.agentic_smb.api.records import ControlError, now, role
from odoo.addons.agentic_smb.api.profiles import PROFILE, cost_micro

from .flow_builder import COMPILER


def trial_cost(steps):
    maximum = 0
    for step in steps:
        if step['kind'] == 'agent':
            config = step['config']
            maximum += config['calls'] * cost_micro(config['input_bytes'], PROFILE['max_output_tokens'])
    return maximum


class FlowTrialWizard(models.TransientModel):
    _name = 'smb.flow.trial.wizard'
    _description = '업무 흐름 시험 실행'

    compilation_id = fields.Many2one('smb.agent.compilation', required=True, readonly=True, ondelete='cascade')
    previous_id = fields.Many2one('smb.flow.run', readonly=True, ondelete='cascade')
    question = fields.Text(readonly=True, string='시험에 필요한 답')
    answer = fields.Text(string='시험 답변')
    max_micro_usd = fields.Integer(readonly=True, string='시험 최대 비용 (마이크로달러)')
    remaining_micro_usd = fields.Integer(readonly=True, string='남은 제작 한도 (마이크로달러)')
    allowance_known = fields.Boolean(readonly=True)

    @api.model
    def _open(self, report):
        role(self.env, 'manager')
        report._validate(fresh=True)
        candidate = report._candidate()
        stopped = self.env['smb.flow.run'].search([('version_id', '=', candidate.id), ('mode', '=', 'trial'),
            ('status', '=', 'stopped'), ('requested_by_id', '=', self.env.uid)], order='id desc', limit=1)
        if (stopped.evidence or {}).get('code') != 'answer_needed':
            stopped = self.env['smb.flow.run']
        allowance = self.env['smb.build.allowance']._remaining(report.company_id, now(self.env))
        return self.create({'compilation_id': report.id, 'previous_id': stopped.id,
            'question': (stopped.evidence or {}).get('question'), 'remaining_micro_usd': allowance or 0,
            'allowance_known': allowance is not None, 'max_micro_usd': trial_cost(candidate.definition['definition']['steps'])})

    def _form(self):
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id,
                'views': [(False, 'form')], 'target': 'new'}

    def action_run(self):
        self.ensure_one()
        self.check_access('read')
        role(self.env, 'manager')
        report = self.compilation_id
        candidate = report._candidate()
        if report.compiler_version != COMPILER:
            raise ControlError('flow_definition_required')
        previous = self.previous_id
        answers = {}
        if self.answer:
            if (previous.version_id != candidate or previous.mode != 'trial' or previous.requested_by_id != self.env.user
                    or (previous.evidence or {}).get('code') != 'answer_needed'):
                raise ControlError('flow_trial_answer_unavailable', 403)
            answers = {**previous.trigger.get('answers', {}), previous.evidence['step']: self.answer}
        try:
            run = self.env['smb.flow.run']._new(candidate, 'trial', {'kind': 'button', 'answers': answers}, str(uuid4()))._advance()
        except ControlError as error:
            if error.code == 'build_allowance_exhausted':
                raise UserError(self.env._('남은 제작 한도가 이번 시험의 최대 비용보다 작습니다.')) from error
            raise
        return run._form()


class FlowStartWizard(models.TransientModel):
    _name = 'smb.flow.start.wizard'
    _description = '업무 흐름 사용 시작'

    compilation_id = fields.Many2one('smb.agent.compilation', required=True, readonly=True, ondelete='cascade')
    trigger_text = fields.Char(readonly=True, string='처음 실행')
    money_text = fields.Text(readonly=True, string='돈이 나가는 조건')
    question_text = fields.Text(readonly=True, string='답하지 않은 질문')
    stop_text = fields.Text(readonly=True, string='기한과 중지')
    published_ids = fields.Many2many('smb.agent.version', readonly=True)
    restore_id = fields.Many2one('smb.agent.version', string='되돌릴 이전 버전')

    @api.model
    def _open(self, report):
        role(self.env, 'manager')
        report._validate(fresh=True)
        if report.compiler_version != COMPILER:
            raise ControlError('flow_definition_required')
        graph = report.manifest['definition']
        source = graph['trigger']
        start = {'button': '실행 버튼을 누른 때', 'upload': '연결된 자료를 올린 뒤', 'data': '등록한 자료가 바뀐 뒤'}
        if source['kind'] == 'time':
            if source['mode'] == 'weekly':
                trigger = f"사업장 시각 {source['at']}에 정한 요일마다"
            else:
                mode = '영업일 마감 뒤' if source['mode'] == 'business_day_close' else '사용을 시작한 뒤'
                trigger = f"{mode} {source['minutes']}분 기준"
        else:
            trigger = start[source['kind']]
        money = ['{:,.0f}원 이하 · {}'.format(step['config']['limit_minor'],
                 '발주 한 건' if step['config']['scope'] == 'per_order' else '하루 합계')
                 for step in graph['steps'] if step['kind'] == 'decision']
        questions = [step['config']['text'] for step in graph['steps'] if step['kind'] == 'question']
        versions = self.env['smb.agent.version'].search([('compilation_id.revision_id.definition_id', '=', report.revision_id.definition_id.id),
            ('publication_kind', '=', 'published_asset')])
        return self.create({'compilation_id': report.id, 'trigger_text': trigger, 'money_text': '\n'.join(money) or '없음',
            'question_text': '\n'.join(questions) or '없음', 'published_ids': [Command.set(versions.ids)],
            'stop_text': '결정이나 답변 기한이 지나면 실행을 멈춥니다. 시작 조건에서 언제든 새 실행을 끌 수 있습니다.'})

    def _form(self):
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id,
                'views': [(False, 'form')], 'target': 'new'}

    def action_start(self):
        self.ensure_one()
        self.check_access('read')
        role(self.env, 'manager')
        report = self.compilation_id
        if report.compiler_version != COMPILER:
            raise ControlError('flow_definition_required')
        definition = report.revision_id.definition_id._scope(active=True)
        active = definition.published_version_id
        version = (active._validate_asset() if active and active.definition.get('definition') == report.manifest['definition']
                   else report._publish())
        trigger = self.env['smb.flow.trigger']._install(version)._enable(True)
        return trigger._form()

    def action_restore(self):
        self.ensure_one()
        self.check_access('read')
        if not self.restore_id or self.restore_id not in self.published_ids:
            raise ControlError('published_flow_required')
        version = self.compilation_id._restore(self.restore_id)
        return self.env['smb.flow.trigger']._install(version)._form()
