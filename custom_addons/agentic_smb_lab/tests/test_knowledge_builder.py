import copy
from uuid import uuid4

from odoo import Command
from odoo.addons.base.tests.common import BaseCommon
from odoo.exceptions import AccessError
from odoo.tests import Form, new_test_user

from odoo.addons.agentic_smb.models.agent_compiler import compile_definition, template
from odoo.addons.agentic_smb.models.control_record import ControlError, canonical


class KnowledgeBuilderCommon(BaseCommon):
    _test_user_groups = ('agentic_smb.group_smb_manager',)

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.owner = new_test_user(cls.env, login='i4_owner', groups='agentic_smb.group_smb_manager', company_id=cls.company.id)
        cls.worker = new_test_user(cls.env, login='i4_worker', groups='agentic_smb.group_smb_worker', company_id=cls.company.id)
        cls.outsider = new_test_user(cls.env, login='i4_other', groups='agentic_smb.group_smb_worker', company_id=cls.company.id)
        cls.store = cls.env['smb.store'].with_user(cls.owner).create({'name': 'I4 fixture', 'member_ids': [Command.link(cls.worker.id)]})

    def env_for(self, user=None):
        return self.env['smb.goal'].with_user(user or self.owner).env

    def source(self, text='합성 요청 기준 금액은 10,000원입니다.', filename='manual.md'):
        return self.env_for()['smb.knowledge.document']._register_source(self.store, 'fixture manual', filename, text.encode('utf-8'), str(uuid4()))

    def indexed(self, text='합성 요청 기준 금액은 10,000원입니다.'):
        source = self.source(text)
        source.action_convert()
        rendition = source.current_rendition_id
        rendition.action_approve()
        rendition.action_index()
        return source, rendition, source.current_index_id

    def compiled(self):
        source, rendition, index = self.indexed()
        draft = self.env_for()['smb.agent.definition']._new(self.store, 'fixture agent', template([index.public_id]), str(uuid4()))
        return draft, draft._compile(), source, index

    def candidate_run(self):
        draft, report, source, index = self.compiled()
        action = report.action_evaluate()
        goal = self.env_for(self.worker)['smb.goal'].browse(action['res_id'])
        lease = goal._claim(str(uuid4()), 120)
        run = goal._start_agent_run(lease['lease_epoch'], lease['lease_token'], 'stub', {'sdk': 'fixture'}, str(uuid4()))
        result = report.knowledge_snapshot_id.with_user(self.worker)._retrieve('합성 요청', 2, str(uuid4()), goal=goal, run=run, node_id='manual')
        return goal, run, source, result, report


class TestKnowledge(KnowledgeBuilderCommon):
    def test_original_bytes_and_registration_replay(self):
        env = self.env_for()
        key, raw = str(uuid4()), '합성\r\n원문'.encode('utf-8')
        source = env['smb.knowledge.document']._register_source(self.store, 'raw', 'raw.txt', raw, key)
        self.assertEqual(source.raw_bytes.content, raw)
        self.assertEqual(env['smb.knowledge.document']._register_source(self.store, 'raw', 'raw.txt', raw, key), source)
        with self.assertRaises(ControlError):
            env['smb.knowledge.document']._register_source(self.store, 'raw', 'raw.txt', b'changed', key)
        with self.assertRaises(AccessError):
            source.write({'filename': 'replaced'})

    def test_unsupported_invalid_utf8_and_empty_sources(self):
        for filename, raw in (('x.pdf', b'not pdf'), ('x.txt', b'\xff'), ('x.txt', b''), ('x.txt', b'\x00bad')):
            with self.assertRaises(ControlError):
                self.env_for()['smb.knowledge.document']._register_source(self.store, 'bad', filename, raw, str(uuid4()))

    def test_html_conversion_removes_active_content_and_requires_review(self):
        source = self.source('<div><p>합성 요청 10,000원</p><script>secret_script()</script><style>bad_css</style></div>', 'manual.html')
        source.action_convert()
        rendition = source.current_rendition_id
        self.assertIn('10,000원', rendition.text)
        self.assertNotIn('secret_script', rendition.text)
        self.assertNotIn('bad_css', rendition.text)
        self.assertEqual(rendition.review_status, 'pending')
        with self.assertRaises(ControlError):
            rendition.action_index()

    def test_correction_preserves_original_and_prior_review(self):
        source, original, index = self.indexed('합성 요청 기준 금액은 100,000원입니다.')
        raw = source.raw_bytes.content
        corrected = original._correct(original.text.replace('100,000', '10,000'), '금액 오탈자 교정', source.revision)
        self.assertEqual(original.review_status, 'approved')
        self.assertIn('100,000', original.text)
        self.assertEqual(source.raw_bytes.content, raw)
        self.assertEqual(corrected.parent_id, original)
        self.assertEqual(corrected.review_status, 'pending')
        self.assertFalse(source.current_index_id)
        corrected.action_approve()
        corrected.action_index()
        self.assertNotEqual(source.current_index_id, index)
        self.assertIn('10,000', source.current_index_id.chunk_ids.content)

    def test_stale_correction_and_immutable_rendition(self):
        source, rendition, index = self.indexed()
        revision = source.revision
        rendition._correct('합성 요청 교정 본문입니다.', 'correction', revision)
        with self.assertRaises(ControlError):
            rendition._correct('stale update', 'stale', revision)
        with self.assertRaises(ControlError):
            rendition._set({'text': 'replaced'})

    def test_real_fts_search_receipt_replay_and_empty_result(self):
        source, rendition, index = self.indexed()
        snapshot = self.env_for()['smb.knowledge.snapshot']._capture(index)
        key = str(uuid4())
        result = snapshot._retrieve('합성 요청', 2, key)
        self.assertEqual(result['status'], 'ok')
        self.assertIn('10,000원', result['hits'][0]['text'])
        self.assertEqual(snapshot._retrieve('합성 요청', 2, key), result)
        self.assertEqual(snapshot._retrieve('nonexistent_token_9988', 2, str(uuid4()))['status'], 'no_results')
        with self.assertRaises(ControlError):
            snapshot._retrieve('different', 2, key)

    def test_withdrawal_blocks_cached_search_and_index_reuse(self):
        source, rendition, index = self.indexed()
        snapshot = self.env_for()['smb.knowledge.snapshot']._capture(index)
        key = str(uuid4())
        snapshot._retrieve('합성 요청', 2, key)
        source.action_withdraw()
        with self.assertRaises(ControlError):
            snapshot._retrieve('합성 요청', 2, key)
        with self.assertRaises(ControlError):
            index._validate()

    def test_chunk_offsets_cover_unicode_and_detect_corruption(self):
        text = ('자료 기준 금액 10,000원입니다.\n' * 90).strip()
        source, rendition, index = self.indexed(text)
        covered = set()
        for chunk in index.chunk_ids:
            self.assertEqual(chunk.content, rendition.text[chunk.start:chunk.end])
            covered.update(range(chunk.start, chunk.end))
        self.assertEqual(covered, set(range(len(rendition.text))))
        first = index.chunk_ids[0]
        self.env.cr.execute('UPDATE smb_knowledge_chunk SET content=%s WHERE id=%s', ['corrupted', first.id])
        first.invalidate_recordset(['content'])
        with self.assertRaises(ControlError):
            index._validate()

    def test_unassigned_reader_cannot_read_sources_or_chunks(self):
        source, rendition, index = self.indexed()
        self.assertFalse(index.with_user(self.outsider).search([('id', '=', index.id)]))
        with self.assertRaises(AccessError):
            index.with_user(self.outsider)._validate()

    def test_native_registration_form_uses_normal_source_service(self):
        with Form(self.env_for()['smb.knowledge.registration'], view='agentic_smb.smb_knowledge_registration_form') as form:
            form.store_id = self.store.with_user(self.owner)
            form.name = 'GUI manual'
            form.text = '합성 요청 기준 10,000원입니다.'
        action = form.record.action_register()
        source = self.env_for()['smb.knowledge.document'].browse(action['res_id'])
        self.assertEqual(source.raw_bytes.content.decode(), form.text)


class TestAgentBuilder(KnowledgeBuilderCommon):
    def test_compilation_is_deterministic_and_cached(self):
        draft, report, source, index = self.compiled()
        self.assertTrue(report.valid, report.errors)
        self.assertEqual(draft._compile(), report)
        definition = copy.deepcopy(draft.current_revision_id.definition)
        definition['nodes'].reverse()
        self.assertEqual(compile_definition(definition), compile_definition(draft.current_revision_id.definition))

    def test_invalid_graphs_are_persisted_as_errors_and_cannot_evaluate(self):
        source, rendition, index = self.indexed()
        cases = []
        definition = template([index.public_id])
        definition['nodes'][1]['kind'] = 'iterate'
        cases.append(definition)
        definition = template([index.public_id])
        definition['nodes'][3]['config']['tool_key'] = 'payment.real'
        cases.append(definition)
        definition = template([index.public_id])
        definition['edges'][0]['to'] = 'end'
        cases.append(definition)
        definition = template([index.public_id])
        definition['nodes'][2]['config']['code'] = 'import os'
        cases.append(definition)
        definition = template([index.public_id])
        definition['nodes'][1]['config']['top_k'] = True
        cases.append(definition)
        definition = template([index.public_id])
        definition['nodes'][1]['id'] = '__start__'
        cases.append(definition)
        for definition in cases:
            draft = self.env_for()['smb.agent.definition']._new(self.store, 'invalid', definition, str(uuid4()))
            report = draft._compile()
            self.assertFalse(report.valid)
            self.assertTrue(report.errors)
            reopened = self.env_for()['smb.agent.editor'].with_context(default_definition_id=draft.id).default_get(
                ['edit_mode', 'definition_json', 'last_edit_mode'])
            self.assertEqual(reopened['edit_mode'], 'json')
            self.assertEqual(reopened['definition_json'], canonical(definition))
            with self.assertRaises(ControlError):
                report._candidate()

    def test_draft_compare_and_swap_and_old_revision_preserved(self):
        draft, report, source, index = self.compiled()
        old = draft.current_revision_id
        changed = copy.deepcopy(old.definition)
        changed['nodes'][2]['config']['instruction'] = '새 지시를 확인합니다.'
        draft._save(changed, 1, str(uuid4()))
        self.assertEqual(old.definition['nodes'][2]['config']['instruction'], template([])['nodes'][2]['config']['instruction'])
        with self.assertRaises(ControlError):
            draft._save(changed, 1, str(uuid4()))
        with self.assertRaises(ControlError):
            report._candidate()

    def test_native_list_and_json_share_the_same_definition(self):
        source, rendition, index = self.indexed()
        env = self.env_for()
        editor = env['smb.agent.editor'].create({'name': 'List GUI', 'store_id': self.store.id,
            'index_ids': [Command.set(index.ids)], **env['smb.agent.editor'].default_get(['node_ids'])})
        action = editor.action_save()
        draft = env['smb.agent.definition'].browse(action['res_id'])
        self.assertEqual(draft.current_revision_id.definition, template([index.public_id]))
        imported = env['smb.agent.editor'].create({'name': 'JSON import', 'store_id': self.store.id, 'edit_mode': 'json',
            'definition_json': canonical(draft.current_revision_id.definition)})
        second = env['smb.agent.definition'].browse(imported.action_save()['res_id'])
        self.assertEqual(second.current_revision_id.definition, draft.current_revision_id.definition)

    def test_unsaved_list_json_switch_preserves_edits(self):
        source, rendition, index = self.indexed()
        env = self.env_for()
        values = env['smb.agent.editor'].default_get(['node_ids'])
        editor = env['smb.agent.editor'].create(dict(values, name='Switch mode', store_id=self.store.id,
                                                   index_ids=[Command.set(index.ids)]))
        editor.node_ids.filtered(lambda n: n.kind == 'agent').instruction = '보존할 새 Agent 지시입니다.'
        expected = editor._definition()
        editor.edit_mode = 'json'
        editor._sync_edit_mode()
        self.assertEqual(editor._definition(), expected)
        editor.edit_mode = 'list'
        editor._sync_edit_mode()
        self.assertEqual(editor._definition(), expected)

    def test_publish_requires_real_exact_candidate_evaluation(self):
        draft, report, source, index = self.compiled()
        with self.assertRaises(ControlError) as error:
            report._publish()
        self.assertEqual(error.exception.code, 'exact_candidate_real_evaluation_required')
        self.assertFalse(draft.published_version_id)

    def test_candidate_goal_pins_manifest_profile_and_knowledge(self):
        goal, run, source, result, report = self.candidate_run()
        self.assertEqual(goal.agent_version_id.publication_kind, 'evaluation_candidate')
        self.assertEqual(goal.deployment_snapshot_id.candidate_bundle_hash, report.artifact_hash)
        self.assertEqual(goal._as_payload()['agent']['profile']['version'], 'i4-luna-1')
        self.assertEqual(goal._as_payload()['asset']['knowledge_snapshot_ref'], report.knowledge_snapshot_id.public_id)

    def test_citation_exact_quote_scope_and_current_withdrawal(self):
        goal, run, source, result, report = self.candidate_run()
        hit = result['hits'][0]
        decision = {'citations': [{'hit_ref': hit['hit_ref'], 'quote': '합성 요청 기준 금액은 10,000원입니다.'}]}
        self.assertEqual(goal._validate_citations(decision, run)[0]['rendition_revision'], 1)
        with self.assertRaises(ControlError):
            goal._validate_citations({'citations': [{'hit_ref': hit['hit_ref'], 'quote': '존재하지 않는 금액 999,999원'}]}, run)
        source.action_withdraw()
        with self.assertRaises(ControlError):
            goal._validate_citations(decision, run)

    def test_corrected_head_requires_new_compilation_but_old_snapshot_is_pinned(self):
        draft, report, source, index = self.compiled()
        old = source.current_rendition_id
        corrected = old._correct('합성 요청 기준 금액은 8,000원입니다.', 'policy update', source.revision)
        corrected.action_approve()
        corrected.action_index()
        report.knowledge_snapshot_id._validate()
        with self.assertRaises(ControlError):
            report._candidate()

    def test_stub_result_cannot_satisfy_publication_gate(self):
        goal, run, source, result, report = self.candidate_run()
        run._set({'status': 'verified', 'result': {'artifact_hash': report.artifact_hash,
                                                'knowledge_snapshot_ref': report.knowledge_snapshot_id.public_id}})
        with self.assertRaises(ControlError) as error:
            report._publish()
        self.assertEqual(error.exception.code, 'exact_candidate_real_evaluation_required')

    def test_cross_store_binding_is_rejected_even_for_shared_manager(self):
        draft, report, source, index = self.compiled()
        other_store = self.env_for()['smb.store'].create({'name': 'Other store'})
        draft2 = self.env_for()['smb.agent.definition']._new(other_store, 'wrong binding', template([index.public_id]), str(uuid4()))
        self.assertFalse(draft2._compile().valid)
