"""Inventory replenishment as tool pack 1: its three compilers read their tool names from the pack registry."""

import copy
from uuid import uuid4

from odoo.addons.base.tests.common import BaseCommon

from odoo.addons.agentic_smb import tool_pack_contract as contract
from odoo.addons.agentic_smb.models import tool_pack
from odoo.addons.agentic_smb.models.control_record import ControlError

from .. import inventory_control_contract, inventory_expression_contract
from ..models import studio_compiler, studio_control_compiler, studio_expression_compiler
from ..models.studio import native_bundle
from odoo.addons.agentic_smb.tests.pack_settings import set_tool_packs
from .common import ReplenishmentCommon

# What the compilers produced before they read the registry. A change here means existing assets may stop validating.
GOLDEN = {
    'native-inventory-1': 'ab5177eb3197fbf49efdbd630f7dd74377230c98d724cc203abab4c93baf6776',
    'native-inventory-2': '280ff6183438bd38e59ad8e497e570741a161678ede35b65aef612ec81a8affa',
    'native-inventory-3': '7b1623ef7eb2cb8a8a3a2ce880ba2be354caef36c6dc059441756bdf5d6b49c5',
}
COMPILERS = {
    'native-inventory-1': (studio_compiler.compile_definition, studio_compiler.template),
    'native-inventory-2': (studio_control_compiler.compile_definition, inventory_control_contract.template),
    'native-inventory-3': (studio_expression_compiler.compile_definition, inventory_expression_contract.template),
}
# The error each compiler gave for a node whose tool, evaluator or read tool is not the registered one.
GOLDEN_ERRORS = {
    'native-inventory-1': ('inventory_node_config', 'inventory_node_config', 'inventory_node_config'),
    'native-inventory-2': ('inventory_node_config', 'inventory_node_config', 'inventory_node_config'),
    'native-inventory-3': ('inventory_node_config', 'inventory_node_config', 'inventory_nested_topology'),
}


def with_node(definition, kind, key, value):
    changed = copy.deepcopy(definition)
    next(node for node in changed['nodes'] if node['kind'] == kind)['config'] = {key: value}
    return changed


def pack_without(**renames):
    data = contract.REGISTRY.get('inventory.replenishment').to_dict()
    for tool in data['tools']:
        tool['key'] = renames.get(tool['key'], tool['key'])
    for item in data['evaluators']:
        item['key'] = renames.get(item['key'], item['key'])
    return contract.EnabledPacks.of([contract.ToolPack.from_dict(data)])


class InventoryCompilerRegressionTest(BaseCommon):
    def test_each_template_compiles_to_the_hash_it_had_before_the_registry(self):
        for version, (compile_definition, template) in COMPILERS.items():
            with self.subTest(version=version):
                self.assertEqual(compile_definition(template())[1], GOLDEN[version])

    def test_unknown_tools_are_refused_with_the_codes_they_always_had(self):
        for version, (compile_definition, template) in COMPILERS.items():
            for (kind, key, value), code in zip((('action', 'tool_key', 'apply_other'), ('verify', 'evaluator', 'other@1'),
                                                 ('read', 'tool_key', 'read_other')), GOLDEN_ERRORS[version]):
                with self.subTest(version=version, kind=kind), self.assertRaises(ControlError) as caught:
                    compile_definition(with_node(template(), kind, key, value))
                self.assertEqual((caught.exception.code, caught.exception.status), (code, 422))


class InventoryCompilerUsesTheRegistryTest(BaseCommon):
    def test_a_renamed_tool_in_the_registry_changes_what_the_compilers_accept(self):
        packs = pack_without(apply_replenishment_decision='apply_replenishment_v2')
        for version, (compile_definition, template) in COMPILERS.items():
            with self.subTest(version=version):
                with self.assertRaises(ControlError) as caught:
                    compile_definition(template(), packs)
                self.assertEqual(caught.exception.code, GOLDEN_ERRORS[version][0])
                renamed = with_node(template(), 'action', 'tool_key', 'apply_replenishment_v2')
                self.assertTrue(compile_definition(renamed, packs)[1])

    def test_the_pack_must_be_on_for_every_compiler(self):
        for version, (compile_definition, template) in COMPILERS.items():
            with self.subTest(version=version), self.assertRaises(ControlError) as caught:
                compile_definition(template(), contract.EnabledPacks.of([]))
            self.assertEqual((caught.exception.code, caught.exception.status), ('tool_pack_not_enabled', 403))

    def test_another_packs_tools_are_not_accepted(self):
        everything = contract.EnabledPacks.of(contract.REGISTRY.packs())
        for version, (compile_definition, template) in COMPILERS.items():
            with self.subTest(version=version), self.assertRaises(ControlError):
                compile_definition(with_node(template(), 'action', 'tool_key', 'draft_settlement_note'), everything)

    def test_the_palette_and_the_template_name_the_declared_tools(self):
        declared = contract.REGISTRY.get('inventory.replenishment')
        tools = {item.get('tool_key') for item in studio_compiler.palette() if item.get('tool_key')}
        self.assertEqual(tools, set(declared.read_tool_keys))
        nodes = studio_compiler.template()['nodes']
        self.assertEqual([node['config'].get('tool_key') for node in nodes if node['kind'] == 'read'], list(declared.read_tool_keys))
        self.assertEqual(next(node for node in nodes if node['kind'] == 'action')['config'], {'tool_key': declared.action_tool_keys[0]})
        self.assertEqual(next(node for node in nodes if node['kind'] == 'verify')['config'], {'evaluator': declared.evaluator_keys[0]})

    def test_the_shared_contract_templates_use_only_tools_the_pack_declares(self):
        declared = contract.REGISTRY.get('inventory.replenishment')
        allowed = {*declared.read_tool_keys, *declared.action_tool_keys, *declared.evaluator_keys}
        for version, (_compile, template) in COMPILERS.items():
            used = {value for node in template()['nodes'] for value in node['config'].values() if node['kind'] in ('read', 'action', 'verify')}
            with self.subTest(version=version):
                self.assertTrue(used and used <= allowed, used - allowed)

    def test_the_bundle_of_a_studio_definition_follows_the_enabled_packs(self):
        self.assertEqual(native_bundle(studio_compiler.template())['definition_hash'], GOLDEN['native-inventory-1'])
        with self.assertRaises(ControlError) as caught:
            native_bundle(studio_compiler.template(), contract.EnabledPacks.of([]))
        self.assertEqual(caught.exception.code, 'tool_pack_not_enabled')


class InventoryPackInADatabaseTest(ReplenishmentCommon):
    def compile_draft(self):
        draft = self.native['smb.agent.definition'].with_user(self.owner)._new(
            self.store, 'Pack check ' + uuid4().hex[:6], studio_compiler.template(), str(uuid4()))
        return draft._compile()

    def test_the_pack_is_on_in_a_database_with_its_modules_and_no_setting(self):
        set_tool_packs(self.env, '')
        self.assertIn('inventory.replenishment', [pack.pack_id for pack in tool_pack.enabled_packs(self.env).packs])
        self.assertTrue(self.compile_draft().valid)

    def test_the_pack_is_on_when_the_plan_lists_it(self):
        set_tool_packs(self.env, '["inventory.replenishment"]')
        self.assertTrue(self.compile_draft().valid)

    def test_a_definition_is_not_compiled_when_the_plan_does_not_list_the_pack(self):
        set_tool_packs(self.env, '["sales.settlement"]')
        report = self.compile_draft()
        self.assertFalse(report.valid)
        self.assertEqual([error['code'] for error in report.errors], ['tool_pack_not_enabled'])

    def test_no_new_task_starts_while_the_pack_is_off(self):
        set_tool_packs(self.env, '[]')
        with self.assertRaises(ControlError) as caught:
            self.task()
        self.assertEqual((caught.exception.code, caught.exception.status), ('tool_pack_not_enabled', 403))
        set_tool_packs(self.env, '["inventory.replenishment"]')
        self.assertEqual(self.task().status, 'active')

    def test_turning_the_pack_off_keeps_what_was_already_made(self):
        set_tool_packs(self.env, '')
        task = self.task()
        report = self.compile_draft()
        set_tool_packs(self.env, '[]')
        self.assertEqual(task.with_user(self.owner).status, 'active')
        self.assertTrue(report._validate(fresh=True))
