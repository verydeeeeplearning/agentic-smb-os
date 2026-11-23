"""Native inventory authoring reuses the existing requests, patches, leases and revisions."""

from datetime import timedelta
from uuid import uuid4

from odoo import api, fields, models
from odoo.exceptions import AccessError

from odoo.addons.agentic_smb.api.profiles import cost_micro
from odoo.addons.agentic_smb.api.profiles import AUTHORING_PROFILE
from odoo.addons.agentic_smb.api.records import ControlError, atomic, canonical, digest, identifier, iso, lookup, now, remember, role
from .studio import MANAGER, WORKER, native_bundle
from .studio_compiler import COMPILER_VERSION, ERROR_MESSAGES, palette, template
from .studio_control_compiler import COMPILER_VERSION as CONTROL_COMPILER_VERSION
from ..inventory_control_contract import CONDITION_REGISTRY_VERSION, PREDICATES, WAIT_PORTS, template as control_template
from .studio_expression_compiler import COMPILER_VERSION as EXPRESSION_COMPILER_VERSION
from ..inventory_expression_contract import FIELDS, REGISTRY_VERSION, template as expression_template

INVENTORY_AUTHORING_PROFILE = dict(AUTHORING_PROFILE, version='inventory-authoring-luna-1',
    prompt_version='inventory-full-graph@1', tool_registry_version='inventory-authoring@1',
    max_input_tokens=10000, max_output_tokens=3000, max_input_bytes=32000)
INVENTORY_AUTHORING_PROFILE_V2 = dict(INVENTORY_AUTHORING_PROFILE, version='inventory-authoring-luna-2',
    prompt_version='inventory-full-graph@2', tool_registry_version='inventory-authoring@2',
    max_input_tokens=16000, max_output_tokens=5000, max_input_bytes=40000)
INVENTORY_AUTHORING_PROFILE_V3 = dict(INVENTORY_AUTHORING_PROFILE_V2, version='inventory-authoring-luna-3',
    prompt_version='inventory-full-graph@3', tool_registry_version=REGISTRY_VERSION, max_input_bytes=44000)


def inventory_request(request):
    return request.proposal_kind == 'inventory_graph'


def changes(before, after):
    labels = {'start': '업무 시작', 'read': '업무 조회', 'agent': 'Agent 판단', 'action': '재고 처리',
              'verify': '결과 확인', 'condition': '조건 분기', 'wait': '대기·재확인', 'end': '업무 종료'}
    before_nodes = before.get('nodes', [])
    old = {node['id']: node for node in before_nodes if isinstance(node, dict) and isinstance(node.get('id'), str)} if isinstance(before_nodes, list) else {}
    new = {node['id']: node for node in after.get('nodes', [])}
    result = []
    for key in sorted(set(old) | set(new)):
        left, right = old.get(key), new.get(key)
        kind = (right or left).get('kind')
        label = (labels.get(kind, '노드') if isinstance(kind, str) else '노드') + ' · ' + key
        if left is None or right is None:
            result.append({'kind': 'node_added' if left is None else 'node_removed', 'node_ref': key,
                           'label': label, 'before': left, 'after': right})
        elif left != right:
            result.append({'kind': 'node_settings', 'node_ref': key, 'label': label,
                           'before': {'kind': left.get('kind'), 'config': left.get('config')},
                           'after': {'kind': right['kind'], 'config': right['config']}})
        before_layout = before.get('layout', {})
        left_position = before_layout.get(key) if isinstance(before_layout, dict) else None
        right_position = after.get('layout', {}).get(key)
        if left_position != right_position:
            result.append({'kind': 'layout', 'node_ref': key, 'label': label + ' 위치',
                           'before': left_position, 'after': right_position})
    if before.get('edges', []) != after.get('edges', []):
        result.append({'kind': 'connections', 'node_ref': None, 'label': '노드 연결 순서',
                       'before': before.get('edges', []), 'after': after.get('edges', [])})
    return result


class InventoryAuthoringRequest(models.Model):
    _inherit = 'smb.authoring.request'

    proposal_kind = fields.Selection([('json_patch', '선택 단계 변경'), ('inventory_graph', '재고 흐름 제작')],
                                    required=True, readonly=True, default='json_patch')
    allowed_nodes = fields.Json(readonly=True, required=False)
    intent = fields.Selection([('create', '새 흐름 만들기'), ('edit', '기존 흐름 수정')], readonly=True)
    studio_environment_id = fields.Many2one('smb.replenishment.environment', readonly=True, check_company=True, ondelete='restrict')
    designated_worker_id = fields.Many2one('res.users', readonly=True, ondelete='restrict')

    @atomic
    def _new_inventory(self, draft, text, environment, mode, key, intent='edit'):
        role(self.env, MANAGER)
        draft = draft.with_env(self.env)._scope(active=True)
        draft._lock()
        environment = self.env['smb.agent.definition']._studio_environment(environment.public_id, draft.store_id)
        if (not isinstance(text, str) or not 1 <= len(text.strip()) <= 1600
                or mode not in ('suggest_only', 'apply_within_scope') or intent not in ('create', 'edit')
                or draft.current_revision_id.definition.get('schema_version') not in (3, 4, 5)):
            raise ControlError('invalid_inventory_authoring_request', 422)
        text = text.strip()
        cached, kh, rh = lookup(self.env, 'inventory.authoring.new:' + draft.public_id, key,
                               [text, environment.public_id, mode, intent, draft.revision])
        if cached:
            return self.search([('public_id', '=', cached.response_payload['request_ref'])], limit=1)._creator()
        request = self._make(draft.store_id, {'definition_id': draft.id, 'owner_id': self.env.uid,
            'base_revision_id': draft.current_revision_id.id, 'request_text': text, 'allowed_nodes': False,
            'mode': mode, 'status': 'queued', 'thread_ref': str(uuid4()), 'expires_at': now(self.env) + timedelta(hours=2),
            'profile': dict(INVENTORY_AUTHORING_PROFILE_V3), 'lease_epoch': 0, 'proposal_kind': 'inventory_graph',
            'intent': intent, 'studio_environment_id': environment.id, 'designated_worker_id': environment.studio_worker_id.id})
        request._record('requested', {'base_ref': request.base_revision_id.public_id, 'mode': mode,
                                    'proposal_kind': 'inventory_graph', 'intent': intent})
        remember(self.env, draft.store_id, 'inventory.authoring.new:' + draft.public_id, kh, rh,
                 {'request_ref': request.public_id})
        return request

    def _worker_role(self):
        return WORKER if inventory_request(self) else super()._worker_role()

    def _principal(self):
        principal = super()._principal()
        if inventory_request(self):
            role(principal.env, MANAGER)
            environment = principal.studio_environment_id._validate()
            if (environment.owner_id != principal.owner_id or environment.store_id != principal.store_id
                    or environment.company_id != principal.company_id
                    or environment.studio_worker_id != principal.designated_worker_id):
                raise ControlError('inventory_authoring_binding_changed', 403)
        return principal

    def _creator(self):
        if not inventory_request(self):
            return super()._creator()
        request = self._scope()
        role(self.env, MANAGER)
        if request.owner_id.id != self.env.uid or not self.env.user.active:
            raise ControlError('authoring_owner_required', 403)
        request.definition_id._scope()
        return request

    def _designated(self):
        request = self._scope(active=True)
        role(self.env, WORKER)
        environment = request.studio_environment_id._validate()
        if (not inventory_request(request) or request.designated_worker_id.id != self.env.uid
                or not self.env.user.active or environment.studio_worker_id != request.designated_worker_id
                or environment.store_id != request.store_id or environment.owner_id != request.owner_id):
            raise ControlError('inventory_authoring_worker_required', 403)
        return request

    def _start(self, instance, execution_kind, versions):
        if inventory_request(self):
            self._designated()
        return super()._start(instance, execution_kind, versions)

    def _budget_limits(self):
        if not inventory_request(self):
            return super()._budget_limits()
        profile = self.profile
        v2 = profile['version'] in (INVENTORY_AUTHORING_PROFILE_V2['version'], INVENTORY_AUTHORING_PROFILE_V3['version'])
        return {'max_calls': 4, 'token_limit': 84000 if v2 else 52000, 'cost_limit_micro_usd': 16400 if v2 else 10000,
            'reserve_tokens': profile['max_input_tokens'] + profile['max_output_tokens'],
            'reserve_micro_usd': cost_micro(profile['max_input_tokens'], profile['max_output_tokens'], profile)}

    def _rules(self):
        if not inventory_request(self):
            return super()._rules()
        result = {'response_kind': 'inventory_graph', 'proposal_kind': 'inventory_graph',
            'compiler_version': COMPILER_VERSION, 'schema_version': 3,
            'supported_shape': 'start -> two registered reads (either order) -> agent -> action -> verify -> end; exactly 7 nodes and 6 edges',
            'unsupported': ['arbitrary tools', 'HTTP', 'code', 'branching', 'loops', 'store or environment identity changes',
                            'publication', 'execution policy changes'],
            'effect_scope': 'draft_only', 'publication_allowed': False, 'palette': palette(), 'template': template(),
            'validation_scope': {'kind': 'inventory_graph', 'whole_definition': True, 'schema_version': 3},
            'outcomes': ['ready', 'unsupported', 'needs_information'], 'mode': self.mode,
            'budget': self._budget(), 'max_input_bytes': 32000}
        if self.profile['version'] in (INVENTORY_AUTHORING_PROFILE_V2['version'], INVENTORY_AUTHORING_PROFILE_V3['version']):
            result.update(allowed_schema_versions=[3, 4], compiler_versions={3: COMPILER_VERSION, 4: CONTROL_COMPILER_VERSION},
                condition_registry_version=CONDITION_REGISTRY_VERSION, predicates=PREDICATES, wait_ports=WAIT_PORTS,
                control_template=control_template(), max_input_bytes=40000,
                supported_shape='schema3 linear7/6 OR schema4 registered conditional13/17 with one bounded persistent wait',
                unsupported=['arbitrary predicates', 'arbitrary tools', 'HTTP', 'code', 'unbounded cycles',
                             'store or environment identity changes', 'publication', 'execution policy changes'],
                validation_scope={'kind': 'inventory_graph', 'whole_definition': True, 'schema_versions': [3, 4]})
        if self.profile['version'] == INVENTORY_AUTHORING_PROFILE_V3['version']:
            result.update(allowed_schema_versions=[3, 4, 5], expression_registry_version=REGISTRY_VERSION,
                expression_fields=FIELDS, expression_template=expression_template(), max_input_bytes=44000,
                expression_operations=['<', '<=', '>', '>=', '==', '!=', 'and', 'or', 'not', '+', '-', '*', 'parentheses'],
                loop_limits={'depth': 3, 'per_loop': 6, 'total_rechecks': 24, 'wait_interval_seconds': [5, 3600]},
                supported_shape='schema3 linear OR schema4 fixed predicates OR schema5 typed expressions with 1..3 structured nested retry headers',
                unsupported=['arbitrary tools', 'HTTP', 'code', 'calls/subscripts/unknown fields in expressions', 'unbounded or crossing loops',
                             'identity changes', 'publication', 'execution policy changes'],
                validation_scope={'kind': 'inventory_graph', 'whole_definition': True, 'schema_versions': [3, 4, 5]})
            result['compiler_versions'][5] = EXPRESSION_COMPILER_VERSION
        return result

    def _proposal_values(self, proposal, events):
        if not inventory_request(self):
            return super()._proposal_values(proposal, events)
        if (not isinstance(proposal, dict) or set(proposal) != {'kind', 'outcome', 'definition', 'explanation'}
                or proposal['kind'] != 'inventory_graph' or proposal['outcome'] not in ('ready', 'unsupported', 'needs_information')
                or not isinstance(proposal['explanation'], str) or not 1 <= len(proposal['explanation']) <= 800
                or (proposal['outcome'] == 'ready' and not isinstance(proposal['definition'], dict))
                or (proposal['outcome'] != 'ready' and proposal['definition'] is not None)
                or len(canonical(proposal).encode()) > self.profile.get('max_input_bytes', 32000)):
            raise ControlError('invalid_inventory_authoring_proposal', 422)
        if proposal['outcome'] == 'ready':
            schemas = (3, 4, 5) if self.profile['version'] == INVENTORY_AUTHORING_PROFILE_V3['version'] else (3, 4) if self.profile['version'] == INVENTORY_AUTHORING_PROFILE_V2['version'] else (3,)
            if proposal['definition'].get('schema_version') not in schemas:
                raise ControlError('invalid_inventory_authoring_schema', 422)
        if not any(call.get('name') == 'InventoryGraphProposal' and call.get('args') == proposal
                for event in events if event.kind == 'authoring.model.output'
                for call in event.payload.get('message', {}).get('tool_calls', [])):
            raise ControlError('authoring_proposal_not_in_model_output')
        return {'operations': False, 'explanation': proposal['explanation'], 'status': 'proposed',
                'proposal_kind': 'inventory_graph', 'proposed_definition': proposal['definition'] or False,
                'proposal_outcome': proposal['outcome']}

    @atomic
    def _propose(self, proposal, epoch, lease_token):
        patch = super()._propose(proposal, epoch, lease_token)
        if patch and patch.proposal_outcome == 'unsupported' and inventory_request(self):
            self.env['smb.feature.request']._record_unsupported(self.store_id, 'studio_authoring', self.public_id,
                                                               self.request_text, patch.explanation)
        return patch

    def _payload(self):
        result = super()._payload()
        if inventory_request(self):
            result.update(proposal_kind=self.proposal_kind, intent=self.intent,
                environment_ref=self.studio_environment_id.public_id, designated_worker_ref=self.designated_worker_id.id)
        return result

    def _studio_panel(self):
        request = self._creator()
        if not inventory_request(request):
            raise ControlError('inventory_authoring_required', 403)
        result = request._payload()
        patches = [patch._studio_patch_panel() for patch in request.patch_ids.sorted('id')]
        patch = patches[-1] if patches else None
        result.update(intent=request.intent, proposal_kind=request.proposal_kind,
            current_revision=request.definition_id.revision, patches=patches,
            outcome=patch['outcome'] if patch else None,
            reason=patch['notice'] if patch else None,
            can_cancel=not request.cancelled_at and request.status in ('queued', 'running'),
            can_reject=not request.cancelled_at and bool(patch) and not patch['applied_revision_ref'],
            can_apply=bool(patch and patch['can_apply']), can_revert=bool(patch and patch['can_revert']),
            trace_events=[{'kind': event.kind, 'payload': event.payload, 'observed_at': iso(event.observed_at)}
                          for event in request.event_ids.sorted('id')])
        return result


class InventoryWorkflowPatch(models.Model):
    _inherit = 'smb.workflow.patch'

    proposal_kind = fields.Selection([('json_patch', '선택 단계 변경'), ('inventory_graph', '재고 흐름 제작')],
                                    required=True, readonly=True, default='json_patch')
    operations = fields.Json(readonly=True, required=False)
    proposed_definition = fields.Json(readonly=True)
    proposal_outcome = fields.Selection([('ready', '제안'), ('unsupported', '지원하지 않는 요청'),
                                        ('needs_information', '추가 정보 필요')], readonly=True)

    def action_revert(self):
        if self.proposal_kind == 'inventory_graph':
            self.request_id._principal()
        return super().action_revert()

    def _candidate_definition(self):
        if self.proposal_kind != 'inventory_graph':
            return super()._candidate_definition()
        request, base = self.request_id, self.request_id.base_revision_id
        if not inventory_request(request) or digest(base.definition) != base.definition_hash:
            raise ControlError('authoring_base_hash_mismatch')
        if self.proposal_outcome != 'ready':
            raise ControlError('authoring_unsupported_request' if self.proposal_outcome == 'unsupported' else 'authoring_needs_information')
        bundle = native_bundle(self.proposed_definition)
        candidate, candidate_hash = bundle['definition'], bundle['definition_hash']
        try:
            base_hash = native_bundle(base.definition)['definition_hash']
        except ControlError:
            base_hash = None
        if base_hash == candidate_hash:
            raise ControlError('authoring_no_effective_change')
        diff = changes(base.definition, candidate)
        return candidate, candidate_hash, '\n\n'.join(item['label'] + '\n변경 전: ' + canonical(item['before'])
            + '\n변경 후: ' + canonical(item['after']) for item in diff), []

    def _validation_metadata(self, candidate_hash, indices):
        result = super()._validation_metadata(candidate_hash, indices)
        if self.proposal_kind == 'inventory_graph':
            schema = self.proposed_definition.get('schema_version')
            result.update(compiler_version=EXPRESSION_COMPILER_VERSION if schema == 5 else CONTROL_COMPILER_VERSION if schema == 4 else COMPILER_VERSION, proposal_kind='inventory_graph',
                          proposed_definition_hash=digest(self.proposed_definition), scope='registered_inventory_graph',
                          validation_scope={'kind': 'inventory_graph', 'whole_definition': True, 'schema_version': schema})
            result.pop('knowledge_indices', None)
        return result

    def _validation_error(self, error):
        if self.proposal_kind != 'inventory_graph':
            return super()._validation_error(error)
        message = self.explanation if self.proposal_outcome != 'ready' else ERROR_MESSAGES.get(error.code, '정의와 현재 변경 범위를 확인해 주세요.')
        return {'status': 'invalid', 'notice': message, 'validation': {'passed': False, 'code': error.code,
            'errors': [{'code': error.code, 'message': message, 'node_ref': getattr(error, 'node_ref', None)}]}}

    def _payload(self):
        result = super()._payload()
        if self.proposal_kind == 'inventory_graph':
            result.update(proposal_kind=self.proposal_kind, outcome=self.proposal_outcome, proposal_outcome=self.proposal_outcome,
                          proposed_definition=self.proposed_definition or None)
        return result

    def _studio_patch_panel(self):
        request = self.request_id._creator()
        result = self._payload()
        try:
            request._principal()
            authority = True
        except (ControlError, AccessError):
            authority = False
        fresh = (authority and not request.cancelled_at and request.expires_at > now(self.env)
                 and request.definition_id.current_revision_id == request.base_revision_id)
        can_apply = fresh and self.proposal_outcome == 'ready' and self.status == 'validated' and not self.applied_revision_id
        can_revert = bool(authority and self.applied_revision_id and not self.reverted_revision_id
                         and request.definition_id.current_revision_id == self.applied_revision_id)
        result.update(proposal_kind=self.proposal_kind, outcome=self.proposal_outcome,
            proposed_definition=self.proposed_definition or None,
            applied_revision=self.applied_revision_id.revision or None,
            reverted_revision=self.reverted_revision_id.revision or None,
            can_apply=bool(can_apply), can_revert=can_revert,
            changes=changes(request.base_revision_id.definition, self.candidate) if self.candidate else [])
        return result


class InventoryAuthoringCall(models.Model):
    _inherit = 'smb.authoring.call'

    def _usage_overrun(self, input_tokens, output_tokens, cost):
        exceeded = super()._usage_overrun(input_tokens, output_tokens, cost)
        if inventory_request(self.request_id):
            profile = self.request_id.profile
            exceeded = exceeded or input_tokens > profile['max_input_tokens'] or output_tokens > profile['max_output_tokens']
        return exceeded


class InventoryAuthoringStudio(models.Model):
    _inherit = 'smb.agent.definition'

    def _studio_document(self):
        result = super()._studio_document()
        requests = self.authoring_request_ids.filtered(lambda item: item.proposal_kind == 'inventory_graph'
                                                       and item.owner_id == self.env.user)
        requests = requests.sorted(lambda item: (item.status in ('queued', 'running'), item.id), reverse=True)
        result['authoring'] = requests[0]._studio_panel() if requests else None
        return result

    def action_authoring(self):
        if self.current_revision_id.definition.get('schema_version') in (3, 4, 5):
            result = self.action_edit()
            result['params'] = dict(result.get('params', {}), authoring=True)
            return result
        return super().action_authoring()

    @api.model
    def _studio_authoring_record(self, reference):
        role(self.env, MANAGER)
        identifier(reference)
        record = self.env['smb.authoring.request'].search([('public_id', '=', reference)], limit=1)
        if not record or not inventory_request(record):
            raise ControlError('inventory_authoring_unavailable', 404)
        return record._creator()

    @api.model
    @atomic
    def studio_authoring_request(self, definition_ref, store_ref, name, request_text, environment_ref,
                                 mode='apply_within_scope', key=None, intent=None, expected_revision=None):
        role(self.env, MANAGER)
        identifier(key)
        identifier(store_ref)
        actual_intent = 'edit' if definition_ref else 'create'
        if intent is not None and intent != actual_intent:
            raise ControlError('inventory_authoring_intent_mismatch', 422)
        store = self.env['smb.store'].search([('public_id', '=', store_ref)], limit=1)
        if not store:
            raise ControlError('store_unavailable', 403)
        environment = self._studio_environment(environment_ref, store)
        if not isinstance(request_text, str):
            raise ControlError('invalid_inventory_authoring_request', 422)
        semantic = [definition_ref or None, store_ref, name, request_text.strip(), environment_ref, mode, actual_intent, expected_revision]
        cached, kh, rh = lookup(self.env, 'studio.authoring.request', key, semantic)
        if cached:
            request = self._studio_authoring_record(cached.response_payload['request_ref'])
            return {'document': request.definition_id._studio_document(), 'panel': request._studio_panel()}
        if definition_ref:
            draft = self._studio_definition(definition_ref)
            draft._lock()
            draft._studio_head(expected_revision)
            if draft.store_id != store:
                raise ControlError('studio_environment_scope', 403)
        else:
            if expected_revision not in (None, 0):
                raise ControlError('draft_revision_conflict')
            blank = {'schema_version': 3, 'workflow_type': 'inventory_replenishment', 'nodes': [], 'edges': [], 'layout': {}}
            draft = self._new(store, name, blank, 'inventory-authoring:' + digest([self.env.uid, key]))
        request = self.env['smb.authoring.request']._new_inventory(draft, request_text, environment, mode, key, actual_intent)
        remember(self.env, store, 'studio.authoring.request', kh, rh, {'request_ref': request.public_id})
        return {'document': draft._studio_document(), 'panel': request._studio_panel()}

    @api.model
    def studio_authoring_read(self, request_ref):
        return self._studio_authoring_record(request_ref)._studio_panel()

    @api.model
    @atomic
    def studio_authoring_action(self, request_ref, action):
        request = self._studio_authoring_record(request_ref)
        if action in ('cancel', 'reject'):
            if action == 'reject' and request.patch_ids.filtered('applied_revision_id'):
                raise ControlError('applied_authoring_requires_revert')
            request.action_cancel()
        elif action in ('validate', 'apply', 'revert'):
            patch = request.patch_ids
            if not patch:
                raise ControlError('authoring_proposal_required')
            if action == 'validate':
                patch.action_validate()
            elif action == 'apply':
                patch.action_apply()
            else:
                patch.action_revert()
        else:
            raise ControlError('unsupported_action', 404)
        return {'document': request.definition_id._studio_document(), 'panel': request._studio_panel()}
