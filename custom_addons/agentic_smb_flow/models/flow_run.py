from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError

from odoo.addons.agentic_smb.api.records import ControlError, atomic, canonical, digest, identifier, lookup, now, remember, role

from ..flow_contract import FlowError, catalog, next_step
from .flow_builder import MODE
from .flow_handlers import effect_pair, read
from .flow_reads import compute
from .flow_wizards import trial_cost

_STATUS = [('pending', '대기'), ('running', '실행 중'), ('waiting', '기다리는 중'), ('verified', '검증 완료'),
           ('waiting_answer', '답변 대기'),
           ('failed', '처리하지 못함'), ('stopped', '중지')]


class FlowRun(models.Model):
    _name = 'smb.flow.run'
    _inherit = 'smb.control.record'
    _description = '업무 흐름 실행'
    _order = 'id desc'

    version_id = fields.Many2one('smb.agent.version', required=True, readonly=True, ondelete='restrict', check_company=True)
    requested_by_id = fields.Many2one('res.users', required=True, readonly=True, ondelete='restrict')
    mode = fields.Selection([('trial', '시험'), ('live', '운영')], required=True, readonly=True)
    trigger = fields.Json(required=True, readonly=True)
    trigger_id = fields.Many2one('smb.flow.trigger', readonly=True, ondelete='restrict', check_company=True)
    target_key = fields.Char(readonly=True)
    status = fields.Selection(_STATUS, required=True, readonly=True, index=True)
    current_step = fields.Char(readonly=True)
    wait_for = fields.Char(readonly=True)
    wait_until = fields.Datetime(readonly=True)
    question_id = fields.Many2one('smb.agent.question', readonly=True, ondelete='set null', check_company=True)
    facts = fields.Json(readonly=True)
    facts_hash = fields.Char(readonly=True)
    evidence = fields.Json(readonly=True)
    owner_review_by_id = fields.Many2one('res.users', readonly=True, ondelete='restrict')
    owner_review_at = fields.Datetime(readonly=True)
    step_ids = fields.One2many('smb.flow.run.step', 'run_id', readonly=True)
    result_text = fields.Text(compute='_compute_result_text', string='실행 결과')

    _trigger_once = models.Constraint('UNIQUE(trigger_id, target_key)', 'A trigger target is executed once.')

    @api.model
    @atomic
    def _new(self, version, mode, trigger, key):
        role(self.env, 'manager')
        version = version.with_env(self.env)._validate_asset()
        if version.execution_mode != MODE or mode not in ('trial', 'live') or not isinstance(trigger, dict):
            raise ControlError('invalid_flow_run', 422)
        expected = 'evaluation_candidate' if mode == 'trial' else 'published_asset'
        if version.publication_kind != expected or len(canonical(trigger).encode()) > 2000:
            raise ControlError('flow_version_not_available')
        source = self.env['smb.flow.trigger']
        graph = version.definition['definition']
        steps = graph['steps']
        self.env['smb.job.function']._require(self.env.user, version.store_id, [graph['owner_function']], 'admit')
        if mode == 'live':
            identifier(trigger.get('target'))
            source = self.env['smb.flow.trigger'].search([('public_id', '=', identifier(trigger.get('trigger_ref'))), ('version_id', '=', version.id),
                                                        ('enabled', '=', True)], limit=1)
            if not source or trigger.get('kind') != source.config['kind']:
                raise ControlError('flow_trigger_unavailable', 403)
        else:
            answers = trigger.get('answers', {})
            if (set(trigger) - {'kind', 'answers'} or trigger.get('kind') != 'button' or not isinstance(answers, dict)
                    or not answers.keys() <= {step['id'] for step in steps if step['kind'] in ('question', 'agent', 'compute')}
                    or any(not isinstance(value, str) or not 1 <= len(value.strip()) <= 600 for value in answers.values())):
                raise ControlError('invalid_flow_trial_answers', 422)
        route = 'flow.new:' + version.public_id
        replay, kh, rh = lookup(self.env, route, key, [mode, trigger])
        if replay:
            return self.search([('public_id', '=', replay.response_payload['run_ref'])], limit=1)._scope()
        if mode == 'trial':
            maximum = trial_cost(steps)
            allowance = self.env['smb.build.allowance']._remaining(version.company_id, now(self.env), serialize=True)
            if allowance is not None and maximum > allowance:
                raise ControlError('build_allowance_exhausted')
        run = self._make(version.store_id, {'version_id': version.id, 'requested_by_id': self.env.uid, 'mode': mode,
            'trigger': trigger, 'trigger_id': source.id, 'target_key': trigger.get('target'), 'status': 'pending',
            'current_step': steps[0]['id'], 'facts': {}, 'facts_hash': digest({})})
        remember(self.env, version.store_id, route, kh, rh, {'run_ref': run.public_id})
        run._event('flow.started', {'run_ref': run.public_id, 'mode': mode, 'version_ref': version.public_id})
        return run

    def _frozen_output(self, step, inputs, output, *, kind='data'):
        body = canonical(output)
        if len(body.encode()) > 16_000:
            raise ControlError('flow_step_output_limit', 422)
        results = {**(self.facts or {}), step['id']: output}
        self.env['smb.flow.run.step']._make(self.store_id, {'run_id': self.id, 'step_ref': step['id'], 'step_kind': step['kind'],
            'input_hash': digest(inputs), 'output': output, 'result_kind': kind})
        self._set({'current_step': next_step(step, results), 'facts': results, 'facts_hash': digest(results),
                   'status': 'running', 'wait_for': False, 'wait_until': False})
        self._event('flow.step', {'run_ref': self.public_id, 'step': step['id'], 'result_kind': kind, 'output_hash': digest(output)})

    def _actor_env(self):
        actor = self.requested_by_id
        self.env['smb.job.function']._require(actor, self.store_id, [self.version_id.sudo().definition['definition']['owner_function']], 'call')
        return self.with_user(actor).with_context(allowed_company_ids=[self.company_id.id]).env

    @atomic
    def _advance(self):
        run = self._scope(active=True)
        run._lock()
        if run.status not in ('pending', 'running', 'waiting', 'waiting_answer'):
            return run
        if run.status == 'waiting' and (run.wait_for != 'time' or run.wait_until > now(self.env)):
            return run
        graph = {step['id']: step for step in run.version_id._validate_asset().definition['definition']['steps']}
        try:
            actor = run._actor_env()
            if run.status == 'waiting_answer':
                question = run.question_id
                step = graph[run.current_step]
                if run.wait_for == 'rule':
                    interpreted = compute(actor, run.store_id.with_env(actor), step['config'], run.facts)
                    if interpreted['value'] is None:
                        return run
                    question._lock()
                    if question.state == 'answered':
                        question._consume(run)
                    elif question.state == 'open':
                        question._move('withdrawn')
                    run._frozen_output(step, {'question_ref': question.public_id}, interpreted)
                    run._event('flow.resumed_after_rule', {'run_ref': run.public_id, 'rule_ref': interpreted['rule_ref']})
                elif question.state != 'answered':
                    return run
                else:
                    run._resume_question(question, step)
                    if step['kind'] == 'agent':
                        return run
            for _ in range(len(graph)):
                if not run.current_step:
                    break
                step = graph[run.current_step]
                with self.env.cr.savepoint():
                    if not run._step(actor, step):
                        return run
            if run.current_step:
                raise ControlError('flow_step_bound_reached')
        except (AccessError, ControlError, FlowError) as error:
            run._set({'status': 'failed', 'evidence': {'code': getattr(error, 'code', 'flow_step_refused'), 'step': run.current_step}})
            run._event('flow.failed', {'run_ref': run.public_id, **run.evidence})
            return run
        run._set({'status': 'verified', 'evidence': {'verified': True, 'artifact_hash': run.version_id.artifact_hash,
                                                   'facts_hash': run.facts_hash}})
        run._event('flow.verified', {'run_ref': run.public_id, 'facts_hash': run.facts_hash})
        actor['smb.flow.chat']._post_trial(run.with_env(actor))
        return run

    def _resume_question(self, question, step):
        answer = question._consume(self)
        self._event('flow.resumed_after_answer', {'run_ref': self.public_id, 'question_ref': question.public_id, 'step': step['id']})
        if step['kind'] == 'agent':
            facts = dict(self.facts or {}, **{'answer:' + question.public_id: answer})
            self._set({'status': 'waiting', 'wait_for': 'agent', 'facts': facts, 'facts_hash': digest(facts)})
        else:
            self._frozen_output(step, {'question_ref': question.public_id}, {'answer': answer, 'question_ref': question.public_id})

    def _step(self, actor, step):
        kind, config = step['kind'], step['config']
        if kind == 'decision' and self.mode == 'trial':
            self._frozen_output(step, {'configuration': config}, {'status': 'approved', **config, 'preview': True}, kind='preview')
            return True
        if kind == 'question':
            if self.mode == 'trial':
                answer = self.trigger.get('answers', {}).get(step['id'])
                if not answer:
                    self._set({'status': 'stopped', 'evidence': {'code': 'answer_needed', 'step': step['id'], 'question': config['text']}})
                    self._event('flow.stopped', {'run_ref': self.public_id, 'step': step['id'], 'code': 'answer_needed'})
                    return False
                self._frozen_output(step, {'configuration': config}, {'answer': answer}, kind='preview')
                return True
            return self._ask(config['text'], role_code=config['role'], rule_key=config['rule'] or None, hours=config['hours'])
        if kind in ('agent', 'decision'):
            self._await_step(step)
            if kind == 'decision':
                return self.env['smb.flow.decision']._open(self, step)._try_auto(step)
            return False
        if kind == 'wait' and self.mode == 'trial':
            self._frozen_output(step, {'configuration': config}, {'status': 'simulated'}, kind='preview')
            return True
        if kind == 'wait' and not (self.wait_for == 'time' and self.wait_until):
            self._set({'status': 'waiting', 'wait_for': config['kind'],
                       'wait_until': now(self.env) + timedelta(minutes=config['minutes']) if config['kind'] == 'time' else False})
            return False
        if kind == 'read':
            result, outcome = read(actor, self.store_id.with_env(actor), config), 'data'
        elif kind == 'compute':
            facts = self.facts
            answer = self.trigger.get('answers', {}).get(step['id']) if self.mode == 'trial' and config['operation'] == 'interpret_word' else None
            if answer:
                facts = {**facts, config['source']: {'answer': answer}}
            result, outcome = compute(actor, self.store_id.with_env(actor), config, facts), 'data'
            if config['operation'] == 'interpret_word' and result['value'] is None:
                question = f"‘{result['term']}’의 뜻을 알려 주세요."
                if self.mode == 'trial':
                    self._set({'status': 'stopped', 'evidence': {'code': 'answer_needed', 'question': question, 'step': step['id']}})
                    self._event('flow.stopped', {'run_ref': self.public_id, 'step': step['id'], 'code': 'answer_needed'})
                    return False
                return self._ask(question, rule_key='intake.word', rule_term=result['term'])
        elif kind in ('draft', 'purchase_confirm', 'notice'):
            result, outcome = self._dispatch(actor, step)
        else:
            result, outcome = {}, 'data'
        self._frozen_output(step, {'configuration': config, 'facts_hash': self.facts_hash}, result, kind=outcome)
        return True

    def _await_step(self, step):
        self._set({'status': 'waiting', 'wait_for': step['kind'], 'wait_until': False})
        self._event('flow.waiting', {'run_ref': self.public_id, 'step': step['id'], 'waiting_for': step['kind']})

    def _ask(self, text, *, role_code='R1', rule_key=None, rule_term=None, hours=24, money=False):
        question = self.env['smb.agent.question']._ask(self, self.requested_by_id, text=text, role_code=role_code,
            rule_key=rule_key, rule_term=rule_term, money=money, expires_at=now(self.env) + timedelta(hours=hours))
        self._set({'status': 'waiting_answer', 'wait_for': 'rule' if rule_term else 'question',
                   'wait_until': question.expires_at, 'question_id': question.id})
        self._event('flow.waiting_answer', {'run_ref': self.public_id, 'question_ref': question.public_id, 'step': self.current_step})
        return False

    def _question_waiting(self, question):
        return self.status == 'waiting_answer' and self.question_id == question

    def _on_question_expired(self, question):
        if self._question_waiting(question):
            self._set({'status': 'stopped', 'evidence': {'code': 'question_expired', 'step': self.current_step}})
            self._event('flow.stopped', {'run_ref': self.public_id, **self.evidence})

    def _dispatch(self, actor, step):
        key = step['config']['document'] if step['kind'] == 'draft' else step['kind']
        preview, live = effect_pair(self.env, key)
        if self.mode == 'trial':
            return preview(actor, self, step), 'preview'
        return live(actor, self, step), 'effect'

    def _publication_evidence(self):
        proof = self.evidence or {}
        graph = self.version_id.definition['definition']['steps']
        if any(step['kind'] == 'agent' for step in graph) and not self._has_verified_model_evidence():
            return False
        return (self.mode == 'trial' and self.status == 'verified' and proof.get('verified') is True
                and proof.get('artifact_hash') == self.version_id.artifact_hash and proof.get('facts_hash') == self.facts_hash)

    def _has_verified_model_evidence(self):
        steps = self.step_ids.filtered(lambda step: step.step_kind == 'agent')
        if not steps:
            return False
        runs = self.env['smb.flow.agent.run'].sudo().search([('flow_id', '=', self.id), ('status', '=', 'verified'),
            ('execution_kind', '=', 'real'), ('gateway_confirmed', '=', True)])
        return all(any(run.step_ref == step.step_ref and run.result == step.output and bool(run._trace_ready())
                       for run in runs) for step in steps)

    @atomic
    def _owner_review(self):
        run = self._scope(active=True)
        run._lock()
        if not self.env['smb.role.assignment']._has_function(self.env.user, run.company_id, 'R1', store=run.store_id):
            raise ControlError('flow_owner_review_required', 403)
        if not run._publication_evidence():
            raise ControlError('flow_trial_required')
        if not run.owner_review_by_id:
            run._set({'owner_review_by_id': self.env.uid, 'owner_review_at': now(self.env)})
            run._event('flow.owner_review', {'run_ref': run.public_id})
            if run.version_id.compilation_id._owner_review_required():
                self.env['smb.flow.chat']._post_trial(run)
        return run

    @api.depends('status', 'evidence', 'step_ids.output')
    def _compute_result_text(self):
        labels = dict(_STATUS)
        for run in self:
            proof = run.evidence or {}
            steps = len(run.step_ids)
            run.result_text = f'{labels.get(run.status, "")} · 결과가 있는 단계 {steps}개'
            if proof.get('question'):
                run.result_text += '\n' + proof['question']
            elif proof.get('code'):
                run.result_text += '\n' + ('빌드 worker 결과를 확인해 주세요.' if proof['code'] == 'flow_agent_failed' else '단계의 설정을 확인해 주세요.')

    def _form(self):
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id,
                'views': [(False, 'form')], 'target': 'current', 'name': '업무 흐름 실행 결과'}

    def action_owner_review(self):
        return self._owner_review()._form()


class FlowRunStep(models.Model):
    _name = 'smb.flow.run.step'
    _inherit = 'smb.control.record'
    _description = '업무 흐름의 단계 결과'
    _order = 'id'

    run_id = fields.Many2one('smb.flow.run', required=True, readonly=True, ondelete='restrict', check_company=True)
    step_ref = fields.Char(required=True, readonly=True)
    step_kind = fields.Char(required=True, readonly=True)
    input_hash = fields.Char(required=True, readonly=True)
    output = fields.Json(readonly=True)
    result_kind = fields.Selection([('data', '자료'), ('model', 'Agent 결과'), ('preview', '미리보기'), ('effect', '적용')],
                                   required=True, readonly=True)
    step_label = fields.Char(compute='_compute_step_label', string='단계')
    display_result = fields.Text(compute='_compute_step_label', string='결과')

    @api.depends('step_kind', 'output', 'result_kind')
    def _compute_step_label(self):
        kinds = catalog()
        for step in self:
            step.step_label = kinds[step.step_kind]['title']
            info = step.output or {}
            if step.step_kind == 'decision' and step.result_kind == 'preview':
                step.display_result = f"결정 요청 미리보기 · 최대 {info['limit_minor']:,}원"
            elif step.step_kind == 'purchase_confirm' and step.result_kind == 'preview':
                step.display_result = '시험에서는 발주를 확정하지 않았습니다.'
            elif step.step_kind == 'wait' and step.result_kind == 'preview':
                step.display_result = '기다림을 시험했습니다.'
            else:
                step.display_result = info.get('text') or info.get('answer') or ('미리보기' if step.result_kind == 'preview' else '완료')

    _only_once = models.Constraint('UNIQUE(run_id, step_ref)', 'A step is recorded once per run.')
