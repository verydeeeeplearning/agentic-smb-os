"""Publishing a tool pack workflow.

A pack asset is published only on the evidence of a verified real-model run of exactly that compiled asset. No provider is
called here: a test states the execution kind a worker would report and writes the trace and usage a model call leaves."""

from uuid import uuid4
from unittest.mock import patch

from odoo.exceptions import AccessError

from odoo.addons.agentic_smb import decision_protocol as protocol
from odoo.addons.agentic_smb.models.control_record import ControlError
from odoo.addons.agentic_smb.models.pack_compiler import EXECUTION_MODE
from .test_pack_runtime import DRAFT, PackFixture


class PublishFixture(PackFixture):
    """Runs a worker drove to their end, which is what publishing asks for."""

    def run_of(self, version, kind='real', scenario='partial_refund'):
        """A run of this version that a worker started; nothing was read yet."""
        with patch.object(type(self.env['smb.pack.run']), '_new_decision_protocol', return_value=protocol.CURRENT):
            run = self.new_run(self.connection(scenario), version).with_user(self.worker)
        run._begin(kind, {protocol.SDK_KEY: protocol.CURRENT}, str(uuid4()))
        return run

    def verified(self, version, kind='real', scenario='partial_refund'):
        run = self.run_of(version, kind, scenario)
        facts = self.read_both(run)
        choice = {'summary': self.note(facts)['summary']}
        self.model_call(run, decision=choice)
        draft = run._draft(DRAFT, choice, str(uuid4()))
        result = {'verified': True, 'run_ref': run.public_id, 'draft_ref': draft.public_id, 'facts_hash': run.facts_hash,
                  'evaluation': run._evaluate()}
        return run._finish('verified', result)


class PackPublishTest(PublishFixture):
    def test_run_of_a_different_agent_block_cannot_publish(self):
        _draft, report, candidate = self.candidate()
        run = self.verified(candidate)
        pack = run._pack()
        changed = dict(pack.agent, system_prompt=pack.agent['system_prompt'] + ' 다른 프롬프트입니다.')
        with patch.dict(pack.agent, changed):
            self.refused(report, 'pack_agent_changed')

    def refused(self, report, code, user=None):
        with self.assertRaises(ControlError) as caught:
            (report.with_user(user) if user else report)._publish()
        self.assertEqual(caught.exception.code, code)
        self.assertFalse(report.version_ids.filtered(lambda version: version.publication_kind == 'published_asset'))

    def events(self, kind):
        return self.env['smb.control.event'].sudo().search([('store_id', '=', self.store.id), ('kind', '=', kind)])

    def test_without_a_verified_real_model_run_the_asset_is_not_published(self):
        _draft, report, version = self.candidate()
        self.refused(report, 'exact_candidate_real_evaluation_required')
        self.verified(version, kind='stub')  # a stand-in for the model proves nothing about the model
        self.refused(report, 'exact_candidate_real_evaluation_required')
        running = self.run_of(version)  # real, but neither read, drafted nor evaluated
        self.refused(report, 'exact_candidate_real_evaluation_required')
        running._finish('stopped', {'reason': 'stopped by the test'})
        self.refused(report, 'exact_candidate_real_evaluation_required')

    def test_a_verified_real_run_of_another_compilation_is_not_evidence_even_with_the_same_content(self):
        _draft, report, _version = self.candidate()
        _other_draft, other_report, other_version = self.candidate()
        self.assertEqual(report.artifact_hash, other_report.artifact_hash)  # the same definition, compiled for another draft
        self.verified(other_version)
        self.refused(report, 'exact_candidate_real_evaluation_required')

    def test_publishing_makes_one_published_version_that_names_its_evidence(self):
        draft, report, candidate = self.candidate()
        self.verified(candidate, kind='stub')
        run = self.verified(candidate)
        version = report._publish()
        self.assertEqual((version.publication_kind, version.execution_mode), ('published_asset', EXECUTION_MODE))
        self.assertEqual((version.definition, version.artifact_hash, version.compilation_id), (report.manifest, report.artifact_hash, report))
        self.assertEqual((version.pack_evaluation_run_id, version.store_id, version.name), (run, self.store, draft.name))
        self.assertNotEqual(version, candidate)
        self.assertFalse(version.evaluation_run_id)  # that field names a spend-goal run; a pack has none
        draft.invalidate_recordset()
        self.assertEqual(draft.published_version_id, version)
        event = self.events('pack.published')
        self.assertEqual(len(event), 1)
        self.assertEqual(event.payload, {'version_ref': version.public_id, 'artifact_hash': report.artifact_hash,
                                         'evaluation_run_ref': run.public_id, 'pack_id': 'sales.settlement'})

    def test_publishing_again_returns_the_same_version_and_records_nothing_new(self):
        _draft, report, candidate = self.candidate()
        self.verified(candidate)
        version = report._publish()
        self.verified(candidate)  # later evidence does not make a second version
        self.assertEqual(report._publish(), version)
        self.assertEqual(len(report.version_ids.filtered(lambda item: item.publication_kind == 'published_asset')), 1)
        self.assertEqual(len(self.events('pack.published')), 1)

    def test_a_published_version_cannot_be_changed_or_deleted(self):
        _draft, report, candidate = self.candidate()
        self.verified(candidate)
        version = report._publish()
        with self.assertRaises(ValueError):
            version._set({'name': 'Another name'})
        for change in (lambda: version.write({'name': 'Another name'}), version.unlink,
                       lambda: version.sudo().write({'publication_kind': 'evaluation_candidate'})):
            with self.assertRaises(Exception):
                change()
        version.invalidate_recordset()
        self.assertEqual(version.publication_kind, 'published_asset')

    def test_a_draft_changed_after_the_compile_is_not_published(self):
        draft, report, candidate = self.candidate()
        self.verified(candidate)
        draft._save(self.definition(), draft.revision, str(uuid4()))
        self.refused(report, 'draft_head_changed')

    def test_only_a_manager_of_the_store_publishes(self):
        _draft, report, candidate = self.candidate()
        self.verified(candidate)
        self.refused(report, 'role_forbidden', self.worker)
        with self.assertRaises((ControlError, AccessError)):  # a manager of another store cannot even read this one
            report.with_user(self.other_manager)._publish()
        self.assertFalse(report.version_ids.filtered(lambda version: version.publication_kind == 'published_asset'))

    def test_the_evidence_run_must_still_have_its_trace(self):
        _draft, report, candidate = self.candidate()
        run = self.verified(candidate)
        outputs = self.env['smb.control.event'].sudo().search([('kind', '=', 'pack.model.output')]).filtered(
            lambda event: event.payload.get('run_ref') == run.public_id)
        self.assertTrue(outputs)
        self.env.cr.execute('DELETE FROM smb_control_event WHERE id IN %s', [tuple(outputs.ids)])  # history has no delete of its own
        self.env.invalidate_all()
        self.refused(report, 'trace_not_received')

    def test_a_run_of_the_published_version_is_created_and_verified_like_any_other(self):
        _draft, report, candidate = self.candidate()
        self.verified(candidate)
        version = report._publish()
        run = self.verified(version, kind='stub')
        self.assertEqual((run.status, run.version_id), ('verified', version))

    def test_a_published_pack_asset_still_starts_no_spend_goal(self):
        _draft, report, candidate = self.candidate()
        self.verified(candidate)
        version = report._publish()
        with self.assertRaises(ControlError) as caught:
            version.with_user(self.manager)._new_trial_goal('A spend goal must not start from a pack asset.')
        self.assertEqual(caught.exception.code, 'pack_asset_not_for_goals')
