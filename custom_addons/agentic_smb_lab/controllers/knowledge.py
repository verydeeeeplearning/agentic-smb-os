from odoo import http
from odoo.http import request

from odoo.addons.agentic_smb.api.http import BundleController
from odoo.addons.agentic_smb.models.control_record import ControlError, identifier


class KnowledgeController(BundleController):
    @http.route('/smb/v1/sdk/knowledge/<string:reference>/<string:action>', type='jsonrpc', auth='bearer', bearer_scope='smb_control', methods=['POST'])
    def knowledge(self, reference, action, **body):
        def execute():
            goal = self._control_record('smb.goal', reference)
            required = {'search': ('run_ref', 'node_id'), 'claims': ('run_ref', 'decision'), 'wait': ('run_ref',)}
            if action not in required:
                raise ControlError('unsupported_action', 404)
            self._fields(body, required[action])
            key = identifier(request.httprequest.headers.get('Idempotency-Key', ''))
            run = self._control_record('smb.agent.run', body['run_ref'])._owned()
            if run.goal_id != goal:
                raise ControlError('knowledge_run_scope', 403)
            version = goal.agent_version_id._validate_asset()
            if not version.compilation_id:
                raise ControlError('compiled_knowledge_asset_required')
            if action == 'search':
                identifier(body['node_id'])
                node = next((n for n in version.definition['definition']['nodes'] if n['id'] == body['node_id'] and n['kind'] == 'knowledge'), None)
                if not node:
                    raise ControlError('knowledge_node_unavailable', 404)
                return version.compilation_id.knowledge_snapshot_id._retrieve(node['config']['query'], node['config']['top_k'], key,
                                                                            goal=goal, run=run, node_id=node['id'])
            if action == 'claims':
                if not isinstance(body['decision'], dict):
                    raise ControlError('invalid_decision', 422)
                return {'citations': goal._validate_citations(body['decision'], run)}
            if action == 'wait':
                receipts = request.env['smb.knowledge.query'].search([('run_id', '=', run.id)])
                required_nodes = {n['id'] for n in version.definition['definition']['nodes'] if n['kind'] == 'knowledge'}
                with_hits = {q.node_id for q in receipts if q.hit_ids}
                if required_nodes <= with_hits or goal.status not in ('active', 'waiting'):
                    raise ControlError('missing_knowledge_not_confirmed')
                if goal.waiting_reason != 'data_pending':
                    goal._set({'status': 'waiting', 'waiting_reason': 'data_pending', 'revision': goal.revision + 1})
                    goal._event('knowledge.data_pending', {'run_ref': run.public_id}, goal=goal)
                return {'status': goal.status, 'waiting_reason': goal.waiting_reason}
            raise ControlError('unsupported_action', 404)
        return self._control_call('worker', execute)
