"""Draft, compile and trial-candidate steps for tool pack workflows (``smb-pack-1``, definition schema 6).

Publishing is not open to pack assets. The existing publish rule needs a verified real-model run of the exact asset,
and pack runs are tried with a model stand-in until the approval stage exists.
"""

from odoo import models

from .control_record import ControlError, atomic, digest, now, role
from .pack_compiler import COMPILER_VERSION, EXECUTION_MODE, SCHEMA_VERSION, bundle
from .tool_pack import enabled_packs


def is_pack_definition(value):
    return isinstance(value, dict) and value.get('schema_version') == SCHEMA_VERSION


class PackAgentDefinition(models.Model):
    _inherit = 'smb.agent.definition'

    @atomic
    def _compile(self):
        if not is_pack_definition(self.current_revision_id.definition):
            return super()._compile()
        role(self.env, 'manager')
        draft = self._scope(active=True)
        draft._lock()
        head = draft.current_revision_id
        head.ensure_one()
        if digest(head.definition) != head.definition_hash:
            raise ControlError('draft_hash_mismatch')
        existing = self.env['smb.agent.compilation'].search([
            ('revision_id', '=', head.id), ('valid', '=', True), ('compiler_version', '=', COMPILER_VERSION)], limit=1)
        if existing:
            return existing._validate(fresh=True)
        try:
            compiled = bundle(head.definition, enabled_packs(self.env))
            asset_hash = digest(compiled)
            values = {'valid': True, 'manifest': dict(compiled, artifact_hash=asset_hash), 'artifact_hash': asset_hash, 'errors': []}
        except (ControlError, TypeError, ValueError, KeyError) as error:
            values = {'valid': False, 'manifest': {}, 'errors': [{
                'code': error.code if isinstance(error, ControlError) else 'invalid_definition',
                'message': '정의·도구 팩·노드 계약을 확인해 주세요.'}]}
        report = self.env['smb.agent.compilation']._make(draft.store_id, dict(
            values, revision_id=head.id, compiler_version=COMPILER_VERSION, compiled_at=now(self.env)))
        draft._set({'latest_compilation_id': report.id})
        return report


class PackCompilation(models.Model):
    _inherit = 'smb.agent.compilation'

    def _is_pack(self):
        return self.compiler_version == COMPILER_VERSION

    def _validate(self, fresh=False):
        if not self._is_pack():
            return super()._validate(fresh=fresh)
        report = self._scope(active=True)
        if not report.valid or not isinstance(report.manifest, dict) or report.manifest.get('compiler_version') != COMPILER_VERSION:
            raise ControlError('valid_compilation_required')
        # Validation checks that the stored asset is still the one its definition compiles to. It does not ask whether the
        # pack is on: turning a pack off stops new compiles and runs, and keeps what was made.
        compiled = bundle(report.revision_id.definition)
        if (digest(report.revision_id.definition) != report.revision_id.definition_hash or digest(compiled) != report.artifact_hash
                or report.manifest != dict(compiled, artifact_hash=report.artifact_hash)):
            raise ControlError('compiled_artifact_mismatch')
        return report

    @atomic
    def _candidate(self):
        if not self._is_pack():
            return super()._candidate()
        role(self.env, 'manager')
        report = self._scope(active=True)
        draft = report.revision_id.definition_id
        draft._lock()
        report._validate(fresh=True)
        if draft.current_revision_id != report.revision_id:
            raise ControlError('draft_head_changed')
        existing = report.version_ids.filtered(lambda version: version.publication_kind == 'evaluation_candidate')
        return existing or self.env['smb.agent.version']._make(report.store_id, {
            'name': draft.name + ' · 시험 후보', 'definition': report.manifest, 'artifact_hash': report.artifact_hash,
            'execution_mode': EXECUTION_MODE, 'publication_kind': 'evaluation_candidate', 'compilation_id': report.id})

    @atomic
    def _publish(self):
        if self._is_pack():
            raise ControlError('pack_publication_not_open')
        return super()._publish()
