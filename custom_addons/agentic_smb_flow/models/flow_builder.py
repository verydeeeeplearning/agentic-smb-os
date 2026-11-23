from odoo import api, fields, models

from odoo.addons.agentic_smb.api.records import ControlError, atomic, digest, now, role

from ..flow_contract import FlowError, SCHEMA, catalog, validate

COMPILER = 'smb-flow-1'
MODE = 'flow'


def _is_flow(definition):
    return isinstance(definition, dict) and definition.get('schema_version') == SCHEMA


def _manifest(definition):
    normalized = validate(definition)
    product = {'definition': normalized, 'definition_hash': digest(normalized), 'compiler_version': COMPILER, 'execution_mode': MODE}
    return dict(product, artifact_hash=digest(product))


class FlowDefinition(models.Model):
    _inherit = 'smb.agent.definition'

    is_flow_definition = fields.Boolean(compute='_compute_is_flow_definition', store=True)

    @api.depends('current_revision_id.definition')
    def _compute_is_flow_definition(self):
        for draft in self:
            draft.is_flow_definition = _is_flow(draft.current_revision_id.definition)

    @api.model
    def action_new_flow(self):
        role(self.env, 'manager')
        return {'type': 'ir.actions.act_window', 'res_model': 'smb.flow.sheet', 'views': [(False, 'form')],
                'target': 'current', 'name': '새 업무 흐름'}

    def action_edit(self):
        if not self.is_flow_definition:
            return super().action_edit()
        return self.env['smb.flow.sheet']._open(self)._form()

    @atomic
    def _compile(self):
        if not _is_flow(self.current_revision_id.definition):
            return super()._compile()
        role(self.env, 'manager')
        draft = self._scope(active=True)
        draft._lock()
        head = draft.current_revision_id
        if digest(head.definition) != head.definition_hash:
            raise ControlError('draft_hash_mismatch')
        reports = self.env['smb.agent.compilation']
        previous = reports.search([('revision_id', '=', head.id), ('compiler_version', '=', COMPILER)], limit=1)
        if previous:
            return previous._validate(fresh=True) if previous.valid else previous
        try:
            manifest = _manifest(head.definition)
            values = {'valid': True, 'manifest': manifest, 'artifact_hash': manifest['artifact_hash'], 'errors': []}
        except FlowError as error:
            values = {'valid': False, 'manifest': {}, 'errors': [{'step': error.issue.step, 'slot': error.issue.slot,
                      'code': error.issue.code, 'message': error.issue.message}]}
        report = reports._make(draft.store_id, dict(values, revision_id=head.id, compiler_version=COMPILER, compiled_at=now(self.env)))
        draft._set({'latest_compilation_id': report.id})
        return report


class FlowCompilation(models.Model):
    _inherit = 'smb.agent.compilation'

    def _validate(self, fresh=False):
        if self.compiler_version != COMPILER:
            return super()._validate(fresh=fresh)
        report = self._scope(active=True)
        if not report.valid:
            raise ControlError('valid_compilation_required')
        head = report.revision_id
        try:
            rebuilt = _manifest(head.definition)
        except FlowError as error:
            raise ControlError('flow_artifact_invalid') from error
        if report.manifest != rebuilt or report.artifact_hash != rebuilt['artifact_hash'] or digest(head.definition) != head.definition_hash:
            raise ControlError('compiled_artifact_mismatch')
        return report

    def _flow_current_head(self):
        role(self.env, 'manager')
        report = self._scope(active=True)
        draft = report.revision_id.definition_id
        draft._lock()
        report._validate(fresh=True)
        if draft.current_revision_id != report.revision_id:
            raise ControlError('draft_head_changed')
        return report, draft

    @atomic
    def _candidate(self):
        if self.compiler_version != COMPILER:
            return super()._candidate()
        report, draft = self._flow_current_head()
        existing = report.version_ids.filtered(lambda version: version.publication_kind == 'evaluation_candidate')
        return existing or report._flow_version(draft.name + ' · 시험 후보', 'evaluation_candidate')

    def _flow_version(self, name, kind, run=None):
        return self.env['smb.agent.version']._make(self.store_id, {'name': name, 'definition': self.manifest,
            'artifact_hash': self.artifact_hash, 'execution_mode': MODE, 'publication_kind': kind,
            'compilation_id': self.id, 'flow_evaluation_id': run.id if run else False})

    def _owner_review_required(self):
        kinds = catalog()
        return any(kinds[step['kind']]['effect'] in ('money', 'external') for step in self.manifest['definition']['steps'])

    @atomic
    def _publish(self):
        if self.compiler_version != COMPILER:
            return super()._publish()
        report, draft = self._flow_current_head()
        published = report.version_ids.filtered(lambda version: version.publication_kind == 'published_asset')
        if published:
            return published
        trials = self.env['smb.flow.run'].search([('mode', '=', 'trial'), ('status', '=', 'verified'),
            ('version_id.compilation_id', '=', report.id), ('version_id.artifact_hash', '=', report.artifact_hash)], order='id desc')
        candidates = trials.filtered(lambda trial: trial._publication_evidence())
        if not candidates:
            raise ControlError('exact_candidate_real_evaluation_required')
        if report._owner_review_required():
            candidates = candidates.filtered('owner_review_by_id')
            if not candidates:
                raise ControlError('flow_owner_review_required')
        version = report._flow_version(draft.name, 'published_asset', candidates[0])
        draft._set({'published_version_id': version.id})
        self.env['smb.flow.trigger']._install(version)
        report._event('flow.published', {'version_ref': version.public_id, 'trial_ref': candidates[0].public_id})
        return version

    @atomic
    def _restore(self, version):
        report = self._scope(active=True)
        role(self.env, 'manager')
        version = version.with_env(self.env)._validate_asset()
        draft = report.revision_id.definition_id
        draft._lock()
        if (version.execution_mode != MODE or version.publication_kind != 'published_asset'
                or version.compilation_id.revision_id.definition_id != draft):
            raise ControlError('published_flow_required')
        if draft.published_version_id == version:
            return version
        triggers = self.env['smb.flow.trigger']
        previous = triggers.search([('version_id', '=', draft.published_version_id.id), ('enabled', '=', True)])
        previous._set({'enabled': False})
        draft._set({'published_version_id': version.id})
        restored = triggers._install(version)
        if previous:
            restored._enable(True)
        report._event('flow.restored', {'version_ref': version.public_id})
        return version


class FlowVersion(models.Model):
    _inherit = 'smb.agent.version'

    execution_mode = fields.Selection(selection_add=[(MODE, '업무 흐름')], ondelete={MODE: 'cascade'})
    flow_evaluation_id = fields.Many2one('smb.flow.run', readonly=True, ondelete='restrict', check_company=True)

    def _validate_asset(self):
        if self.execution_mode != MODE:
            return super()._validate_asset()
        version = self._scope(active=True)
        report = version.compilation_id._validate()
        if (version.definition != report.manifest or version.artifact_hash != report.artifact_hash
                or version.publication_kind not in ('evaluation_candidate', 'published_asset')):
            raise ControlError('version_artifact_mismatch')
        return version
