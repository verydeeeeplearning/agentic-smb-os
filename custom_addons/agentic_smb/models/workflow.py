"""Delivered workflows: templates a module ships, installed as one definition per store.

A template (see ``workflow_contract``) names a tool pack and the instruction of its Agent. Installing it for a store
creates an ordinary Agent definition from the pack's fixed graph, compiles it and makes its trial candidate. Publishing
keeps its own rule: a verified real-model run of that asset comes first.

The definition records which template version it was made from. A newer template is applied as a new revision. A
definition the customer changed is never overwritten: it is marked as the customer's version, and a manager decides
whether to take the template again.

Which workflows a database gets is the setting ``agentic_smb.workflows``, a JSON list of workflow ids written by the
control plane from the customer's package. When it is absent nothing is delivered.
"""

import json
import logging

from odoo import api, fields, models
from ..config_contract import config_validator

from ..workflow_contract import REGISTRY, register_module_workflows
from .control_record import ControlError, atomic, digest, role
from .pack_compiler import template as pack_template
from .tool_pack import enabled_packs, require_pack

_logger = logging.getLogger(__name__)
WORKFLOWS_SETTING = 'agentic_smb.workflows'

register_module_workflows(__file__)


@config_validator('workflow')
def _validate_workflow(item):
    draft = item.env['smb.agent.definition'].sudo().browse(item.source_id).exists()
    if not draft or draft.store_id != item.store_id:
        return ('workflow_source_missing',)
    workflow = REGISTRY.get(draft.workflow_ref)
    if not workflow:
        return ('workflow_unknown',)
    errors = []
    try:
        require_pack(item.env, workflow.pack_id)
    except ControlError:
        errors.append('workflow_pack_unavailable')
    head = draft.current_revision_id
    payload = item.current_revision_id.payload
    if not head or payload != draft._configuration_payload() or head.definition_hash != digest(head.definition):
        errors.append('workflow_source_changed')
    return errors


def delivered_workflows(env):
    """The ids of the workflows of the customer's package, in the order they are installed."""
    raw = env['ir.config_parameter'].sudo().get_str(WORKFLOWS_SETTING)
    if not raw.strip():
        return ()
    try:
        value = json.loads(raw)
    except ValueError as error:
        raise ControlError('workflow_setting_invalid', 503) from error
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise ControlError('workflow_setting_invalid', 503)
    return tuple(sorted(set(value)))


class DeliveredWorkflowDefinition(models.Model):
    _inherit = 'smb.agent.definition'

    workflow_ref = fields.Char(readonly=True, string='제공 workflow')
    workflow_version = fields.Integer(readonly=True, string='템플릿 버전')
    workflow_template_hash = fields.Char(readonly=True)  # the definition the template gave; a head with another hash is the customer's
    workflow_state = fields.Selection([('template', '템플릿 그대로'), ('modified', '고객 수정본')], compute='_compute_workflow', string='템플릿과의 관계')
    workflow_update_available = fields.Boolean(compute='_compute_workflow', string='새 템플릿 있음')

    _workflow_unique = models.Constraint('UNIQUE(store_id, workflow_ref)', 'This store already has this delivered workflow.')

    def _configuration_payload(self):
        self.ensure_one()
        head = self.current_revision_id
        return {'model': self._name, 'id': self.id, 'revision': self.revision, 'hash': head.definition_hash,
                'workflow_ref': self.workflow_ref, 'template_version': self.workflow_version,
                'template_hash': self.workflow_template_hash}

    def _track_configuration(self):
        self.ensure_one()
        if self.workflow_ref:
            self.env['smb.config.item']._track_source(self.store_id, 'workflow', self.workflow_ref, self._configuration_payload(), self)

    @atomic
    def _save(self, definition, expected_revision, key, origin='manual', authoring_patch=None):
        draft = super()._save(definition, expected_revision, key, origin=origin, authoring_patch=authoring_patch)
        draft._track_configuration()
        return draft

    @api.depends('workflow_ref', 'workflow_version', 'workflow_template_hash', 'current_revision_id')
    def _compute_workflow(self):
        for draft in self:
            shipped = REGISTRY.get(draft.workflow_ref) if draft.workflow_ref else None
            same = draft.current_revision_id.definition_hash == draft.workflow_template_hash
            draft.workflow_state = False if not draft.workflow_ref else 'template' if same else 'modified'
            draft.workflow_update_available = bool(shipped and shipped.version > draft.workflow_version)

    def _shipped_workflow(self, workflow_id):
        """The template and the definition it gives in this database. The pack must be on here."""
        workflow = REGISTRY.get(workflow_id) if isinstance(workflow_id, str) else None
        if workflow is None:
            raise ControlError('workflow_unknown', 404)
        require_pack(self.env, workflow.pack_id)
        return workflow, pack_template(workflow.pack_id, enabled_packs(self.env), workflow.instruction)

    def _take_template(self, workflow, definition, key):
        """Make the template the head of this definition, compile it and make its trial candidate."""
        draft = self
        if draft.current_revision_id.definition_hash != digest(definition):
            super(DeliveredWorkflowDefinition, draft)._save(definition, draft.revision, key)
        draft._set({'workflow_ref': workflow.workflow_id, 'workflow_version': workflow.version, 'workflow_template_hash': digest(definition)})
        report = draft._compile()
        if not report.valid:
            raise ControlError('workflow_template_invalid', 422)  # raised inside the savepoint, so nothing of the install stays
        report._candidate()
        draft._track_configuration()
        return draft

    @api.model
    @atomic
    def _install_workflow(self, store, workflow_id, key):
        """Create the definition of one delivered workflow for a store, or bring an untouched one up to the shipped version."""
        role(self.env, 'manager')
        store = store.with_user(self.env.user)
        workflow, definition = self._shipped_workflow(workflow_id)
        existing = self.search([('store_id', '=', store.id), ('workflow_ref', '=', workflow.workflow_id)], limit=1)
        if existing:
            draft = existing._scope(active=True)
            if draft.workflow_update_available and draft.workflow_state == 'template':
                draft._lock()
                draft._take_template(workflow, definition, key)
            return draft
        return self._new(store, workflow.title, definition, key)._take_template(workflow, definition, key)

    @api.model
    def _install_delivered_workflows(self, store, strict=True):
        """Install every workflow of the customer's package for one store. Returns ``{workflow id: definition reference}``.

        With ``strict`` off a workflow that cannot be installed is logged and left out, so it never blocks the caller."""
        installed, store = {}, store.with_user(self.env.user)  # read the store as the caller, whoever handed the record over
        try:
            wanted = delivered_workflows(self.env)
        except ControlError as error:
            if strict:
                raise
            _logger.warning('store %s: the delivered workflows were not installed: %s', store.public_id, error.code)
            return installed
        for workflow_id in wanted:
            try:
                installed[workflow_id] = self._install_workflow(store, workflow_id, f'workflow:{store.public_id}:{workflow_id}').public_id
            except ControlError as error:
                if strict:
                    raise
                _logger.warning('store %s: workflow %s was not installed: %s', store.public_id, workflow_id, error.code)
        return installed

    @atomic
    def _apply_workflow_template(self, key):
        """A manager takes the shipped template as the next revision, also over the customer's own changes."""
        role(self.env, 'manager')
        draft = self._scope(active=True)
        draft._lock()
        workflow, definition = draft._shipped_workflow(draft.workflow_ref)
        if not draft.workflow_update_available and draft.workflow_state == 'template':
            raise ControlError('workflow_template_current')
        return draft._take_template(workflow, definition, key)

    def action_apply_workflow_template(self):
        self._apply_workflow_template(f'workflow-apply:{self.public_id}:{self.revision}')
        return True


class WorkflowStore(models.Model):
    _inherit = 'smb.store'

    @api.model_create_multi
    def create(self, vals_list):
        stores = super().create(vals_list)
        for store in stores:
            # The creator is a manager and a member of the new store, which is what installing asks for.
            self.env['smb.agent.definition']._install_delivered_workflows(store, strict=False)
        return stores
