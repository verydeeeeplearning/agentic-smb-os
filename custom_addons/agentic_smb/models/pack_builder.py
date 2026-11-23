"""Draft, compile, trial-candidate and publish steps for tool pack workflows (``smb-pack-1``, definition schema 6).

A pack asset is published on the same kind of evidence as an Agent asset: a verified real-model run of exactly this
compilation whose trace was received. The evidence is a pack run (``smb.pack.run``), because a pack asset never starts a
spend goal. A run tried with a model stand-in proves nothing about the model and is not accepted.
"""

from odoo import models

from .control_record import ControlError, atomic, digest, now, role
from . import pack_compiler, pack_compiler_v2
from .pack_compiler import EXECUTION_MODE
from .tool_pack import enabled_packs


COMPILERS = {engine.SCHEMA_VERSION: engine for engine in (pack_compiler, pack_compiler_v2)}
PACK_COMPILER_NAMES = frozenset(engine.COMPILER_VERSION for engine in COMPILERS.values())


class PackAgentDefinition(models.Model):
    _inherit = 'smb.agent.definition'

    @atomic
    def _compile(self):
        definition = self.current_revision_id.definition
        schema = definition.get('schema_version') if isinstance(definition, dict) else None
        engine = COMPILERS.get(schema) if type(schema) is int else None
        if not engine:
            return super()._compile()
        role(self.env, 'manager')
        draft = self._scope(active=True)
        draft._lock()
        head = draft.current_revision_id
        head.ensure_one()
        if digest(head.definition) != head.definition_hash:
            raise ControlError('draft_hash_mismatch')
        existing = self.env['smb.agent.compilation'].search([
            ('revision_id', '=', head.id), ('valid', '=', True), ('compiler_version', '=', engine.COMPILER_VERSION)], limit=1)
        if existing:
            return existing._validate(fresh=True)
        try:
            compiled = engine.bundle(head.definition, enabled_packs(self.env))
            asset_hash = digest(compiled)
            values = {'valid': True, 'manifest': dict(compiled, artifact_hash=asset_hash), 'artifact_hash': asset_hash, 'errors': []}
        except (ControlError, TypeError, ValueError, KeyError) as error:
            values = {'valid': False, 'manifest': {}, 'errors': [{
                'code': error.code if isinstance(error, ControlError) else 'invalid_definition',
                'message': '정의·도구 팩·노드 계약을 확인해 주세요.'}]}
        report = self.env['smb.agent.compilation']._make(draft.store_id, dict(
            values, revision_id=head.id, compiler_version=engine.COMPILER_VERSION, compiled_at=now(self.env)))
        draft._set({'latest_compilation_id': report.id})
        return report


class PackCompilation(models.Model):
    _inherit = 'smb.agent.compilation'

    def _is_pack(self):
        return self.compiler_version in PACK_COMPILER_NAMES

    def _validate(self, fresh=False):
        if not self._is_pack():
            return super()._validate(fresh=fresh)
        report = self._scope(active=True)
        if not report.valid or not isinstance(report.manifest, dict) or report.manifest.get('compiler_version') != report.compiler_version:
            raise ControlError('valid_compilation_required')
        # Validation checks that the stored asset is still the one its definition compiles to. It does not ask whether the
        # pack is on: turning a pack off stops new compiles and runs, and keeps what was made.
        definition = report.revision_id.definition
        engine = COMPILERS.get(definition.get('schema_version')) if isinstance(definition, dict) else None
        if not engine or engine.COMPILER_VERSION != report.compiler_version:
            raise ControlError('compiled_artifact_mismatch')
        compiled = engine.bundle(definition)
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
        if not self._is_pack():
            return super()._publish()
        role(self.env, 'manager')
        report = self._scope(active=True)
        draft = report.revision_id.definition_id
        draft._lock()
        report._validate(fresh=True)
        if draft.current_revision_id != report.revision_id:
            raise ControlError('draft_head_changed')
        published = report.version_ids.filtered(lambda version: version.publication_kind == 'published_asset')
        if published:
            return published
        runs = self.env['smb.pack.run'].search([('version_id.compilation_id', '=', report.id), ('execution_kind', '=', 'real'),
                                                ('status', '=', 'verified')], order='id desc')
        accepted = runs.filtered(lambda run: run.version_id.artifact_hash == report.artifact_hash and run.draft_id
                                 and (run.result or {}).get('verified') is True and run.result.get('facts_hash') == run.facts_hash)
        if not accepted:
            raise ControlError('exact_candidate_real_evaluation_required')
        current_agent = digest(accepted[0]._pack().agent)
        accepted = accepted.filtered(lambda run: run.agent_hash == current_agent)
        if not accepted:
            raise ControlError('pack_agent_changed')
        run = accepted[0]
        run._trace_ready()
        version = self.env['smb.agent.version']._make(report.store_id, {
            'name': draft.name, 'definition': report.manifest, 'artifact_hash': report.artifact_hash,
            'execution_mode': EXECUTION_MODE, 'publication_kind': 'published_asset', 'compilation_id': report.id,
            'pack_evaluation_run_id': run.id})
        draft._set({'published_version_id': version.id})
        report._event('pack.published', {'version_ref': version.public_id, 'artifact_hash': report.artifact_hash,
                                         'evaluation_run_ref': run.public_id, 'pack_id': report.manifest['pack_id']})
        return version
