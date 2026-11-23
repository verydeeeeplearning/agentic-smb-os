"""Tool packs in Odoo: the compiler reads its allow-lists from the registry, and packs are on per database."""

import copy
from unittest import mock

from odoo.addons.base.tests.common import BaseCommon
from odoo.exceptions import AccessError
from odoo.tests import new_test_user

from odoo.addons.agentic_smb import tool_pack_contract as contract
from odoo.addons.agentic_smb.models import tool_pack
from odoo.addons.agentic_smb.models.agent_compiler import PORTS, compile_definition, template
from odoo.addons.agentic_smb.models.control_record import ControlError
from odoo.addons.agentic_smb.tests.pack_settings import set_tool_packs

# What the compiler produced before it read the registry. A change here means existing assets may stop validating.
GOLDEN_TEMPLATE = 'cc9d8364edd0cf8bb0c56c8f7fa5ccb728f6e9b2883f6620ec9cc5ae0bdd2db5'
GOLDEN_TWO_READS_TWO_KNOWLEDGE = 'd3892f130a3ff55401d0f5ec55c2b06b19bf0def5b1d628ef52c3992488aa404'


def two_reads_two_knowledge(retrieval_profile):
    nodes = [
        {'id': 'start', 'kind': 'start', 'config': {}},
        {'id': 'goal', 'kind': 'read', 'config': {'tool_key': 'read_goal'}},
        {'id': 'policy', 'kind': 'read', 'config': {'tool_key': 'read_policy'}},
        {'id': 'manual', 'kind': 'knowledge', 'config': {'slot': 'manual', 'query': 'first', 'top_k': 2}},
        {'id': 'manual2', 'kind': 'knowledge', 'config': {'slot': 'manual', 'query': 'second', 'top_k': 1}},
        {'id': 'planner', 'kind': 'agent', 'config': {'instruction': 'Plan it.'}},
        {'id': 'apply', 'kind': 'action', 'config': {'tool_key': 'synthetic.spend'}},
        {'id': 'check', 'kind': 'verify', 'config': {'evaluator': 'spend_with_citation@1'}},
        {'id': 'end', 'kind': 'end', 'config': {}}]
    return {'schema_version': 2, 'nodes': nodes,
            'edges': [{'from': a['id'], 'port': PORTS[a['kind']], 'to': b['id']} for a, b in zip(nodes, nodes[1:])],
            'knowledge_slots': [{'name': 'manual', 'index_refs': ['ix_b', 'ix_a'], 'retrieval_profile': retrieval_profile}]}


def change_node(definition, kind, key, value):
    changed = copy.deepcopy(definition)
    next(node for node in changed['nodes'] if node['kind'] == kind)['config'] = {key: value}
    return changed


class LinearCompilerRegressionTest(BaseCommon):
    def test_the_template_compiles_to_the_hash_it_had_before_the_registry(self):
        normalized, digest = compile_definition(template(['ix_a']))
        self.assertEqual(digest, GOLDEN_TEMPLATE)
        self.assertEqual([node['id'] for node in normalized['nodes']], ['start', 'manual', 'planner', 'apply', 'check', 'end'])

    def test_a_larger_definition_compiles_to_the_hash_it_had_before_the_registry(self):
        profile = template(['ix_a'])['knowledge_slots'][0]['retrieval_profile']
        self.assertEqual(compile_definition(two_reads_two_knowledge(profile))[1], GOLDEN_TWO_READS_TWO_KNOWLEDGE)

    def test_the_same_unknown_tools_are_refused_with_the_same_codes(self):
        base = template(['ix_a'])
        for definition, code in ((change_node(base, 'action', 'tool_key', 'synthetic.other'), 'unsupported_action'),
                                 (change_node(base, 'verify', 'evaluator', 'other@1'), 'unsupported_evaluator')):
            with self.subTest(code=code), self.assertRaises(ControlError) as caught:
                compile_definition(definition)
            self.assertEqual((caught.exception.code, caught.exception.status), (code, 422))
        profile = base['knowledge_slots'][0]['retrieval_profile']
        with self.assertRaises(ControlError) as caught:
            compile_definition(change_node(two_reads_two_knowledge(profile), 'read', 'tool_key', 'read_other'))
        self.assertEqual(caught.exception.code, 'unsupported_read_tool')


class LinearCompilerUsesTheRegistryTest(BaseCommon):
    def variant(self, **tool_keys):
        data = contract.REGISTRY.get('core.synthetic').to_dict()
        for tool in data['tools']:
            tool['key'] = tool_keys.get(tool['key'], tool['key'])
        data['evaluators'][0]['key'] = tool_keys.get(data['evaluators'][0]['key'], data['evaluators'][0]['key'])
        return contract.EnabledPacks.of([contract.ToolPack.from_dict(data)])

    def test_the_template_follows_the_declared_tool_names(self):
        packs = self.variant()
        self.assertEqual(template(['ix_a'])['nodes'][3]['config'], {'tool_key': 'synthetic.spend'})
        self.assertEqual(compile_definition(template(['ix_a']), packs)[1], GOLDEN_TEMPLATE)

    def test_a_renamed_tool_in_the_registry_changes_what_the_compiler_accepts(self):
        packs = self.variant(**{'synthetic.spend': 'synthetic.pay', 'spend_with_citation@1': 'spend_with_citation@2'})
        with self.assertRaises(ControlError) as caught:
            compile_definition(template(['ix_a']), packs)
        self.assertEqual(caught.exception.code, 'unsupported_action')
        renamed = change_node(change_node(template(['ix_a']), 'action', 'tool_key', 'synthetic.pay'), 'verify', 'evaluator', 'spend_with_citation@2')
        self.assertTrue(compile_definition(renamed, packs)[1])

    def test_the_pack_that_owns_the_tools_must_be_on(self):
        with self.assertRaises(ControlError) as caught:
            compile_definition(template(['ix_a']), contract.EnabledPacks.of([]))
        self.assertEqual((caught.exception.code, caught.exception.status), ('tool_pack_not_enabled', 403))

    def test_another_packs_tools_are_not_accepted_by_this_compiler(self):
        packs = contract.EnabledPacks.of(contract.REGISTRY.packs())
        with self.assertRaises(ControlError) as caught:
            compile_definition(change_node(template(['ix_a']), 'action', 'tool_key', 'draft_settlement_note'), packs)
        self.assertEqual(caught.exception.code, 'unsupported_action')


class EnabledPacksInADatabaseTest(BaseCommon):
    def ids(self):
        return [pack.pack_id for pack in tool_pack.enabled_packs(self.env).packs]

    def test_the_packs_of_this_module_are_registered_when_the_module_loads(self):
        self.assertIsNotNone(contract.REGISTRY.get('core.synthetic'))
        self.assertIsNotNone(contract.REGISTRY.get('sales.settlement'))

    def test_without_the_setting_every_pack_with_its_modules_installed_is_on(self):
        set_tool_packs(self.env, '')
        self.assertIn('core.synthetic', self.ids())
        self.assertIn('sales.settlement', self.ids())

    def test_the_setting_limits_the_packs_and_core_stays_on(self):
        installed = tool_pack.installed_modules(self.env)
        always_on = sorted(pack.pack_id for pack in contract.REGISTRY.packs()
                           if pack.always_on and set(pack.requires_modules) <= installed)
        self.assertIn('core.synthetic', always_on)
        set_tool_packs(self.env, '[]')
        self.assertEqual(self.ids(), always_on)
        set_tool_packs(self.env, '["sales.settlement"]')
        self.assertEqual(self.ids(), sorted([*always_on, 'sales.settlement']))

    def test_a_setting_that_is_not_a_json_list_of_text_turns_nothing_on(self):
        for bad in ('sales.settlement', '{"a": 1}', '[1]', '[null]', '{'):
            with self.subTest(bad=bad):
                set_tool_packs(self.env, bad)
                with self.assertRaises(ControlError) as caught:
                    tool_pack.enabled_packs(self.env)
                self.assertEqual((caught.exception.code, caught.exception.status), ('tool_pack_setting_invalid', 503))

    def test_a_pack_is_off_when_one_of_its_modules_is_not_installed(self):
        set_tool_packs(self.env, '')
        installed = tool_pack.installed_modules(self.env)
        self.assertIn('agentic_smb_lab', installed)
        self.assertIn('sales.settlement', self.ids())
        with mock.patch.object(tool_pack, 'installed_modules', return_value=installed - {'agentic_smb_lab'}):
            self.assertNotIn('core.synthetic', self.ids())
            self.assertNotIn('sales.settlement', self.ids())

    def test_require_pack_returns_the_pack_or_refuses_with_403(self):
        set_tool_packs(self.env, '')
        self.assertEqual(tool_pack.require_pack(self.env, 'sales.settlement').pack_id, 'sales.settlement')
        set_tool_packs(self.env, '[]')
        with self.assertRaises(ControlError) as caught:
            tool_pack.require_pack(self.env, 'sales.settlement')
        self.assertEqual((caught.exception.code, caught.exception.status), ('tool_pack_not_enabled', 403))

    def test_a_store_manager_cannot_switch_a_pack_on(self):
        manager = new_test_user(self.env, login='pack_setting_manager', groups='agentic_smb.group_smb_manager')
        with self.assertRaises(AccessError):
            self.env['ir.config_parameter'].with_user(manager).set_str(tool_pack.PACKS_SETTING, '["sales.settlement"]')
