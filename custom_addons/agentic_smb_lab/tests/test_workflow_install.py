"""Delivered workflows: a template a module ships becomes one definition per store, compiled and ready for its trial.

The template of these tests uses the settlement pack of this module. It is registered in a registry of its own, so the
tests do not depend on which other modules are installed."""

from unittest.mock import patch
from uuid import uuid4

from odoo.exceptions import AccessError

from odoo.addons.agentic_smb import workflow_contract
from odoo.addons.agentic_smb.models import pack_compiler
from odoo.addons.agentic_smb.models import workflow as workflow_model
from odoo.addons.agentic_smb.models.control_record import ControlError
from odoo.addons.agentic_smb.tests.pack_settings import set_tool_packs, set_workflows
from .test_pack_runtime import PACK, PackFixture

WORKFLOW = 'test.settlement_note'
FIRST, SECOND = '대조 결과를 요약합니다.', '대조 결과를 요약하고 차이를 먼저 적습니다.'


def declared(version=1, instruction=FIRST):
    return workflow_contract.WorkflowTemplate.from_dict({
        'schema_version': 1, 'workflow_id': WORKFLOW, 'version': version, 'title': '정산 메모', 'pack_id': PACK,
        'instruction': instruction, 'schedule': {'kind': 'business_day_close', 'delay_minutes': 30}})


class WorkflowFixture(PackFixture):
    def setUp(self):
        super().setUp()
        self.registry = workflow_contract.WorkflowRegistry()
        self.registry.register(declared())
        patcher = patch.object(workflow_model, 'REGISTRY', self.registry)
        patcher.start()
        self.addCleanup(patcher.stop)
        set_workflows(self.env, None)

    def ship(self, version, instruction):
        """The supplier ships another version of the template."""
        fresh = workflow_contract.WorkflowRegistry()
        fresh.register(declared(version, instruction))
        self.registry._workflows = fresh._workflows

    def install(self, user=None, store=None, workflow=WORKFLOW, key=None):
        return self.env_for(user)['smb.agent.definition']._install_workflow(store or self.store, workflow, key or str(uuid4()))

    def definitions(self, store=None):
        return self.env['smb.agent.definition'].sudo().search([('workflow_ref', '=', WORKFLOW), ('store_id', '=', (store or self.store).id)])

    def refused(self, code, **options):
        with self.assertRaises(ControlError) as caught:
            self.install(**options)
        self.assertEqual(caught.exception.code, code)


class WorkflowInstallTest(WorkflowFixture):
    def test_installing_makes_one_definition_from_the_template_compiled_with_a_trial_candidate(self):
        draft = self.install()
        self.assertEqual((draft.name, draft.store_id, draft.revision), ('정산 메모', self.store, 1))
        self.assertEqual((draft.workflow_ref, draft.workflow_version, draft.workflow_state, draft.workflow_update_available),
                         (WORKFLOW, 1, 'template', False))
        self.assertEqual(draft.current_revision_id.definition, pack_compiler.template(PACK, instruction=FIRST))
        report = draft.latest_compilation_id
        self.assertTrue(report.valid, report.errors)
        self.assertEqual(report.revision_id, draft.current_revision_id)
        self.assertEqual(report.version_ids.mapped('publication_kind'), ['evaluation_candidate'])
        self.assertFalse(draft.published_version_id)  # publishing waits for a verified real-model run

    def test_installing_again_returns_the_same_definition_whatever_the_key(self):
        key = str(uuid4())
        draft = self.install(key=key)
        self.assertEqual(self.install(key=key), draft)
        self.assertEqual(self.install(), draft)
        self.assertEqual(len(self.definitions()), 1)
        self.assertEqual((draft.revision, len(draft.latest_compilation_id.version_ids)), (1, 1))

    def test_each_store_gets_its_own_definition(self):
        mine = self.install()
        theirs = self.install(user=self.other_manager, store=self.other_store)
        self.assertNotEqual(mine, theirs)
        self.assertEqual((theirs.store_id, theirs.workflow_ref), (self.other_store, WORKFLOW))

    def test_a_database_where_the_pack_is_off_refuses_the_workflow(self):
        set_tool_packs(self.env, [])
        self.refused('tool_pack_not_enabled')
        self.assertFalse(self.definitions())

    def test_a_workflow_no_module_ships_is_refused(self):
        for unknown in ('test.other', '', None, 7):
            with self.subTest(workflow=unknown):
                self.refused('workflow_unknown', workflow=unknown)

    def test_only_a_manager_of_the_store_installs(self):
        self.refused('role_forbidden', user=self.worker)
        with self.assertRaises((ControlError, AccessError)):
            self.install(user=self.other_manager)
        self.assertFalse(self.definitions())

    def test_a_template_that_does_not_compile_installs_nothing(self):
        bad_graph = dict(pack_compiler.template(PACK, instruction=FIRST), nodes=[])
        with patch.object(workflow_model, 'pack_template', return_value=bad_graph):
            self.refused('workflow_template_invalid')
        self.assertFalse(self.definitions())


class WorkflowVersionTest(WorkflowFixture):
    def change(self, draft, instruction='고객이 고친 지시문입니다.'):
        draft._save(pack_compiler.template(PACK, instruction=instruction), draft.revision, str(uuid4()))
        draft.invalidate_recordset()
        return draft

    def test_a_definition_the_customer_changed_is_marked_as_the_customers_version(self):
        draft = self.change(self.install())
        self.assertEqual((draft.revision, draft.workflow_state, draft.workflow_version), (2, 'modified', 1))
        config = self.env['smb.config.item'].sudo()
        tracked = config._by_key(draft.store_id, 'workflow', WORKFLOW)
        self.assertEqual((tracked.revision, tracked.current_revision_id.payload['hash']),
                         (2, draft.current_revision_id.definition_hash))
        self.assertFalse([item for item in config._invalid_items() if item['key'] == WORKFLOW])
        set_tool_packs(self.env, [])
        self.assertIn({'kind': 'workflow', 'key': WORKFLOW, 'code': 'workflow_pack_unavailable'}, config._invalid_items())

    def test_a_definition_of_no_template_has_no_such_mark(self):
        own, _report, _version = self.candidate()
        self.assertEqual((own.workflow_ref, own.workflow_state, own.workflow_update_available), (False, False, False))

    def test_a_new_template_version_becomes_a_new_revision_of_an_untouched_definition(self):
        draft = self.install()
        first_candidate = draft.latest_compilation_id.version_ids
        self.ship(2, SECOND)
        self.assertTrue(draft.workflow_update_available)
        self.assertEqual(self.install(), draft)
        draft.invalidate_recordset()
        self.assertEqual((draft.revision, draft.workflow_version, draft.workflow_state, draft.workflow_update_available),
                         (2, 2, 'template', False))
        self.assertEqual(draft.current_revision_id.definition, pack_compiler.template(PACK, instruction=SECOND))
        report = draft.latest_compilation_id
        self.assertEqual((report.revision_id, report.valid), (draft.current_revision_id, True))
        self.assertEqual(report.version_ids.mapped('publication_kind'), ['evaluation_candidate'])
        self.assertTrue(first_candidate.exists())  # what the first revision made stays as history
        self.assertEqual(self.install(), draft)
        self.assertEqual(draft.revision, 2)

    def test_a_new_template_version_does_not_overwrite_the_customers_version(self):
        draft = self.change(self.install())
        kept = draft.current_revision_id
        self.ship(2, SECOND)
        self.assertEqual(self.install(), draft)
        draft.invalidate_recordset()
        self.assertEqual((draft.revision, draft.current_revision_id, draft.workflow_version, draft.workflow_state), (2, kept, 1, 'modified'))
        self.assertTrue(draft.workflow_update_available)

    def test_the_manager_decides_to_take_the_new_template_over_the_customers_version(self):
        draft = self.change(self.install())
        self.ship(2, SECOND)
        draft.with_user(self.manager).action_apply_workflow_template()
        draft.invalidate_recordset()
        self.assertEqual((draft.revision, draft.workflow_version, draft.workflow_state, draft.workflow_update_available),
                         (3, 2, 'template', False))
        self.assertEqual(draft.current_revision_id.definition, pack_compiler.template(PACK, instruction=SECOND))
        self.assertEqual(len(draft.revision_ids), 3)  # the customer's revision is still there

    def test_the_customers_version_can_go_back_to_the_template_it_came_from(self):
        draft = self.change(self.install())
        draft.with_user(self.manager).action_apply_workflow_template()
        draft.invalidate_recordset()
        self.assertEqual((draft.revision, draft.workflow_version, draft.workflow_state), (3, 1, 'template'))

    def test_applying_the_template_needs_a_manager_and_something_to_apply(self):
        draft = self.install()
        with self.assertRaises(ControlError) as caught:
            draft.with_user(self.manager).action_apply_workflow_template()
        self.assertEqual(caught.exception.code, 'workflow_template_current')
        self.change(draft)
        with self.assertRaises(ControlError) as caught:
            draft.with_user(self.worker).action_apply_workflow_template()
        self.assertEqual(caught.exception.code, 'role_forbidden')
        own, _report, _version = self.candidate()
        with self.assertRaises(ControlError) as caught:
            own.with_user(self.manager).action_apply_workflow_template()
        self.assertEqual(caught.exception.code, 'workflow_unknown')


class DeliveredWorkflowTest(WorkflowFixture):
    """The control plane writes the workflows of the customer's package into a setting; stores get them installed."""

    def new_store(self, name='Second store'):
        return self.env['smb.store'].with_user(self.manager).with_context(allowed_company_ids=[self.company.id]).create({'name': name})

    def test_the_workflows_of_the_package_are_installed_for_a_store(self):
        set_workflows(self.env, [WORKFLOW])
        result = self.env_for()['smb.agent.definition']._install_delivered_workflows(self.store)
        draft = self.definitions()
        self.assertEqual(result, {WORKFLOW: draft.public_id})
        self.assertEqual(self.env_for()['smb.agent.definition']._install_delivered_workflows(self.store), result)
        self.assertEqual(len(self.definitions()), 1)

    def test_without_the_setting_nothing_is_delivered(self):
        self.assertEqual(self.env_for()['smb.agent.definition']._install_delivered_workflows(self.store), {})
        self.new_store()
        self.assertFalse(self.env['smb.agent.definition'].sudo().search([('workflow_ref', '!=', False)]))

    def test_a_new_store_gets_the_workflows_of_the_package(self):
        set_workflows(self.env, [WORKFLOW])
        store = self.new_store()
        draft = self.definitions(store)
        self.assertEqual(len(draft), 1)
        self.assertTrue(draft.latest_compilation_id.valid)
        self.assertFalse(self.definitions())  # the stores that existed before are served by the control plane

    def test_a_workflow_that_cannot_be_installed_does_not_stop_a_store_from_being_created(self):
        set_workflows(self.env, [WORKFLOW, 'test.not_shipped'])
        set_tool_packs(self.env, [])
        with self.assertLogs('odoo.addons.agentic_smb.models.workflow', level='WARNING') as logs:
            store = self.new_store()
        self.assertTrue(store.exists())
        self.assertFalse(self.definitions(store))
        self.assertEqual(len(logs.records), 2)
        self.assertIn('tool_pack_not_enabled', logs.output[0] + logs.output[1])
        self.assertIn('workflow_unknown', logs.output[0] + logs.output[1])

    def test_asked_directly_a_workflow_that_cannot_be_installed_is_an_error(self):
        set_workflows(self.env, [WORKFLOW])
        set_tool_packs(self.env, [])
        with self.assertRaises(ControlError) as caught:
            self.env_for()['smb.agent.definition']._install_delivered_workflows(self.store)
        self.assertEqual(caught.exception.code, 'tool_pack_not_enabled')

    def test_a_setting_that_is_not_a_list_of_ids_is_refused(self):
        for bad in ('{not json', '"test.settlement_note"', '[1, 2]', '{"a": 1}'):
            set_workflows(self.env, bad)
            with self.subTest(setting=bad), self.assertRaises(ControlError) as caught:
                self.env_for()['smb.agent.definition']._install_delivered_workflows(self.store)
            self.assertEqual((caught.exception.code, caught.exception.status), ('workflow_setting_invalid', 503))

    def test_an_empty_list_delivers_nothing(self):
        set_workflows(self.env, [])
        self.assertEqual(self.env_for()['smb.agent.definition']._install_delivered_workflows(self.store), {})
