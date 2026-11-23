"""Tool pack declarations, the registry and the per-database enablement rule. No Odoo is needed."""

import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'custom_addons/agentic_smb'))

from tool_pack_contract import (EnabledPacks, PackError, PackRegistry, ToolPack, load_pack_file, pack_directory)  # noqa: E402

LAB_DIR = ROOT / 'custom_addons/agentic_smb_lab/tool_packs'
INVENTORY_DIR = ROOT / 'custom_addons/agentic_smb_replenishment/tool_packs'
POS_SALES_DIR = ROOT / 'custom_addons/agentic_smb_pos_sales/tool_packs'

AGENT = {'system_prompt': 'Write one note.', 'max_calls': 2, 'decision_schema': {
    'type': 'object', 'additionalProperties': False, 'required': ['summary'],
    'properties': {'summary': {'type': 'string', 'maxLength': 200}}}}


def own_pack(**changes):
    data = {'schema_version': 1, 'pack_id': 'demo.stock', 'version': 1, 'title': 'Demo', 'requires_modules': ['alpha', 'beta'],
            'always_on': False, 'runtime': 'own',
            'tools': [{'key': 'read_stock', 'kind': 'read', 'effect': 'none', 'summary': 'Read stock.'},
                      {'key': 'apply_stock', 'kind': 'action', 'effect': 'virtual', 'summary': 'Apply.'}],
            'evaluators': [{'key': 'stock_ok@1', 'summary': 'Stock is ok.'}]}
    data.update(changes)
    return data


def generic_pack(**changes):
    data = {'schema_version': 1, 'pack_id': 'demo.notes', 'version': 1, 'title': 'Notes', 'requires_modules': ['alpha'],
            'always_on': False, 'runtime': 'generic', 'subject_fields': ['connection_ref'],
            'tools': [{'key': 'read_notes', 'kind': 'read', 'effect': 'none', 'summary': 'Read.'},
                      {'key': 'draft_note', 'kind': 'action', 'effect': 'draft', 'summary': 'Draft.'}],
            'evaluators': [{'key': 'note_ok@1', 'summary': 'Note is ok.'}], 'agent': copy.deepcopy(AGENT)}
    data.update(changes)
    return data


class DeclarationTest(unittest.TestCase):
    def refused(self, data, code):
        with self.assertRaises(PackError) as caught:
            ToolPack.from_dict(data)
        self.assertEqual(caught.exception.code, code)

    def test_a_valid_declaration_is_read_into_its_parts(self):
        pack = ToolPack.from_dict(own_pack())
        self.assertEqual((pack.pack_id, pack.version, pack.runtime, pack.always_on), ('demo.stock', 1, 'own', False))
        self.assertEqual(pack.requires_modules, ('alpha', 'beta'))
        self.assertEqual((pack.read_tool_keys, pack.action_tool_keys, pack.evaluator_keys), (('read_stock',), ('apply_stock',), ('stock_ok@1',)))

    def test_a_declaration_survives_a_round_trip(self):
        for data in (own_pack(), generic_pack()):
            self.assertEqual(ToolPack.from_dict(data).to_dict(), data)

    def test_unknown_fields_are_refused_everywhere(self):
        self.refused(own_pack(extra=1), 'pack_fields_invalid')
        data = own_pack()
        data['tools'][0]['extra'] = 1
        self.refused(data, 'pack_tool_invalid')
        data = own_pack()
        data['evaluators'][0]['extra'] = 1
        self.refused(data, 'pack_evaluator_invalid')

    def test_only_schema_version_1_is_understood(self):
        self.refused(own_pack(schema_version=2), 'pack_schema_unsupported')
        self.refused(own_pack(schema_version=True), 'pack_schema_unsupported')

    def test_pack_ids_tool_keys_and_evaluator_keys_have_a_fixed_shape(self):
        for bad in ('Demo.stock', 'demo', 'demo.', '.stock', 'demo stock', 'demo.stock/x', '', 'a' * 70 + '.b'):
            with self.subTest(pack_id=bad):
                self.refused(own_pack(pack_id=bad), 'pack_id_invalid')
        for bad in ('Read', 'read stock', '', 'x', 'read\n', 'a' * 70):
            with self.subTest(tool=bad):
                data = own_pack()
                data['tools'][0]['key'] = bad
                self.refused(data, 'pack_tool_invalid')
        for bad in ('stock_ok', 'stock_ok@0', 'Stock@1', 'stock_ok@x', '@1'):
            with self.subTest(evaluator=bad):
                data = own_pack()
                data['evaluators'][0]['key'] = bad
                self.refused(data, 'pack_evaluator_invalid')

    def test_a_dotted_tool_key_such_as_synthetic_spend_is_allowed(self):
        data = own_pack()
        data['tools'][1]['key'] = 'synthetic.spend'
        self.assertEqual(ToolPack.from_dict(data).action_tool_keys, ('synthetic.spend',))

    def test_an_effect_outside_the_allowed_ones_is_refused(self):
        for effect in ('send', 'payment', 'none'):  # 'external' is allowed only as a send tool of a generic pack (ExternalToolTest)
            with self.subTest(effect=effect):
                data = own_pack()
                data['tools'][1]['effect'] = effect
                self.refused(data, 'pack_effect_not_allowed')

    def test_a_read_tool_may_only_have_no_effect(self):
        data = own_pack()
        data['tools'][0]['effect'] = 'draft'
        self.refused(data, 'pack_effect_not_allowed')

    def test_duplicate_tool_keys_and_evaluator_keys_in_a_pack_are_refused(self):
        data = own_pack()
        data['tools'].append(dict(data['tools'][0]))
        self.refused(data, 'pack_tool_duplicate')
        data = own_pack()
        data['evaluators'].append(dict(data['evaluators'][0]))
        self.refused(data, 'pack_evaluator_duplicate')

    def test_required_modules_are_a_unique_list_of_module_names(self):
        self.refused(own_pack(requires_modules=['alpha', 'alpha']), 'pack_modules_invalid')
        self.refused(own_pack(requires_modules=['Alpha']), 'pack_modules_invalid')
        self.refused(own_pack(requires_modules='alpha'), 'pack_modules_invalid')
        self.refused(own_pack(requires_modules=[1]), 'pack_modules_invalid')
        self.assertEqual(ToolPack.from_dict(own_pack(requires_modules=[])).requires_modules, ())

    def test_a_pack_needs_at_least_one_read_and_one_action_and_one_evaluator(self):
        data = own_pack()
        data['tools'] = data['tools'][:1]
        self.refused(data, 'pack_tools_required')
        data = own_pack()
        data['tools'] = data['tools'][1:]
        self.refused(data, 'pack_tools_required')
        self.refused(own_pack(evaluators=[]), 'pack_evaluators_required')

    def test_the_runtime_is_own_or_generic(self):
        self.refused(own_pack(runtime='other'), 'pack_runtime_invalid')

    def test_a_generic_pack_has_one_draft_action_an_agent_block_and_subject_fields(self):
        pack = ToolPack.from_dict(generic_pack())
        self.assertEqual(pack.subject_fields, ('connection_ref',))
        self.assertEqual(pack.agent['max_calls'], 2)
        data = generic_pack()
        data['tools'][1]['effect'] = 'virtual'
        self.refused(data, 'pack_generic_draft_required')
        data = generic_pack()
        data['tools'].append({'key': 'draft_other', 'kind': 'action', 'effect': 'draft', 'summary': 'x'})
        self.refused(data, 'pack_generic_draft_required')
        data = generic_pack()
        del data['agent']
        self.refused(data, 'pack_agent_invalid')
        self.refused(generic_pack(subject_fields=[]), 'pack_subject_invalid')
        self.refused(generic_pack(subject_fields=['Connection']), 'pack_subject_invalid')

    def test_an_own_runtime_pack_has_no_agent_block_and_no_subject_fields(self):
        self.refused(own_pack(agent=copy.deepcopy(AGENT)), 'pack_fields_invalid')
        self.refused(own_pack(subject_fields=['x']), 'pack_fields_invalid')

    def test_the_agent_block_is_checked(self):
        for change, label in ((lambda a: a.update(system_prompt=''), 'empty prompt'),
                               (lambda a: a.update(system_prompt='x' * 4001), 'long prompt'),
                               (lambda a: a.update(max_calls=0), 'no calls'),
                               (lambda a: a.update(max_calls=5), 'too many calls'),
                               (lambda a: a.update(max_calls=True), 'bool calls'),
                               (lambda a: a.update(extra=1), 'extra field'),
                               (lambda a: a['decision_schema'].update(additionalProperties=True), 'open schema'),
                               (lambda a: a['decision_schema'].update(type='array'), 'not an object'),
                               (lambda a: a['decision_schema'].update(required=['missing']), 'required not a property'),
                               (lambda a: a['decision_schema'].update(properties={}), 'no properties'),
                               (lambda a: a['decision_schema']['properties'].update(big={'type': 'string', 'description': 'x' * 9000}), 'huge schema')):
            with self.subTest(label):
                data = generic_pack()
                change(data['agent'])
                self.refused(data, 'pack_agent_invalid')

    def test_always_on_must_be_a_boolean(self):
        self.refused(own_pack(always_on='yes'), 'pack_fields_invalid')


SEND = {'key': 'send_note', 'kind': 'action', 'effect': 'external', 'summary': 'Send the note.', 'sends': 'draft_note'}


def sending_pack(**changes):
    data = generic_pack()
    data['tools'] = data['tools'] + [dict(SEND)]
    data.update(changes)
    return data


class ExternalToolTest(unittest.TestCase):
    """A send tool is the only way a pack may name an effect outside the database, and only a layer outside the Agent may call it."""

    def refused(self, data, code):
        with self.assertRaises(PackError) as caught:
            ToolPack.from_dict(data)
        self.assertEqual(caught.exception.code, code)

    def test_a_generic_pack_may_declare_one_send_tool_for_its_draft_tool(self):
        pack = ToolPack.from_dict(sending_pack())
        self.assertEqual((pack.send_tool.key, pack.send_tool.sends, pack.send_tool.effect), ('send_note', 'draft_note', 'external'))
        self.assertEqual(pack.to_dict(), sending_pack())

    def test_a_pack_without_a_send_tool_has_none_and_keeps_the_old_shape(self):
        pack = ToolPack.from_dict(generic_pack())
        self.assertIsNone(pack.send_tool)
        self.assertNotIn('sends', json.dumps(pack.to_dict()))

    def test_the_send_tool_is_not_an_action_a_workflow_may_use(self):
        pack = ToolPack.from_dict(sending_pack())
        self.assertEqual(pack.action_tool_keys, ('draft_note',))
        self.assertTrue(pack.allows_node('action', {'tool_key': 'draft_note'}))
        self.assertFalse(pack.allows_node('action', {'tool_key': 'send_note'}))
        self.assertFalse(pack.allows_node('read', {'tool_key': 'send_note'}))

    def test_a_pack_that_runs_on_its_own_cannot_send(self):
        data = own_pack()
        data['tools'].append(dict(SEND, sends='apply_stock'))
        self.refused(data, 'pack_external_requires_generic')

    def test_a_pack_has_at_most_one_send_tool(self):
        data = sending_pack()
        data['tools'].append(dict(SEND, key='send_other'))
        self.refused(data, 'pack_external_duplicate')

    def test_the_send_tool_must_name_the_draft_tool_of_the_same_pack(self):
        for sends in ('read_notes', 'send_note', 'nothing_like_it'):
            with self.subTest(sends=sends):
                data = sending_pack()
                data['tools'][-1]['sends'] = sends
                self.refused(data, 'pack_external_sends_invalid')

    def test_a_send_tool_must_say_what_it_sends_in_the_right_form(self):
        data = sending_pack()
        del data['tools'][-1]['sends']
        self.refused(data, 'pack_external_sends_invalid')
        for bad in (None, 7, ['draft_note'], 'Draft Note'):
            with self.subTest(sends=bad):
                data = sending_pack()
                data['tools'][-1]['sends'] = bad
                self.refused(data, 'pack_external_sends_invalid')

    def test_only_a_send_tool_may_carry_sends_and_a_read_tool_can_never_be_external(self):
        data = generic_pack()
        data['tools'][1]['sends'] = 'draft_note'
        self.refused(data, 'pack_tool_invalid')
        data = sending_pack()
        data['tools'][0]['effect'] = 'external'
        self.refused(data, 'pack_effect_not_allowed')

    def test_a_generic_pack_still_needs_exactly_one_draft_tool_besides_the_send_tool(self):
        data = sending_pack()
        data['tools'] = [tool for tool in data['tools'] if tool['key'] != 'draft_note']
        data['tools'][-1]['sends'] = 'read_notes'
        self.refused(data, 'pack_external_sends_invalid')
        data = sending_pack()
        data['tools'].append({'key': 'draft_second', 'kind': 'action', 'effect': 'draft', 'summary': 'Another.'})
        self.refused(data, 'pack_generic_draft_required')

    def test_two_packs_cannot_share_a_send_tool_key(self):
        registry = PackRegistry()
        registry.register(ToolPack.from_dict(sending_pack()))
        clash = sending_pack(pack_id='demo.other')
        clash['tools'] = [dict(tool, key=tool['key'] + '_2') if tool['key'] != 'send_note' else tool for tool in clash['tools']]
        clash['tools'][-1]['sends'] = 'draft_note_2'
        clash['evaluators'] = [{'key': 'other_ok@1', 'summary': 'Ok.'}]
        with self.assertRaises(PackError) as caught:
            registry.register(ToolPack.from_dict(clash))
        self.assertEqual(caught.exception.code, 'pack_tool_key_taken')


class NodeConfigTest(unittest.TestCase):
    """The one check every compiler uses to see whether a workflow node names a tool or evaluator the pack declares."""

    def setUp(self):
        self.pack = ToolPack.from_dict(own_pack())

    def test_a_node_may_hold_exactly_one_key_of_the_pack_for_its_kind(self):
        self.assertTrue(self.pack.allows_node('read', {'tool_key': 'read_stock'}))
        self.assertTrue(self.pack.allows_node('action', {'tool_key': 'apply_stock'}))
        self.assertTrue(self.pack.allows_node('verify', {'evaluator': 'stock_ok@1'}))

    def test_a_key_of_another_kind_or_of_another_pack_is_refused(self):
        self.assertFalse(self.pack.allows_node('read', {'tool_key': 'apply_stock'}))
        self.assertFalse(self.pack.allows_node('action', {'tool_key': 'read_stock'}))
        self.assertFalse(self.pack.allows_node('read', {'tool_key': 'read_goal'}))
        self.assertFalse(self.pack.allows_node('verify', {'evaluator': 'spend_with_citation@1'}))

    def test_a_missing_extra_or_misnamed_field_is_refused(self):
        for config in ({}, {'tool_key': 'read_stock', 'note': 'x'}, {'evaluator': 'stock_ok@1'}, {'tool': 'read_stock'}):
            with self.subTest(config=config):
                self.assertFalse(self.pack.allows_node('read', config))
        self.assertFalse(self.pack.allows_node('verify', {'tool_key': 'read_stock'}))

    def test_a_value_that_is_not_text_is_refused_without_an_error(self):
        for value in (None, 1, ['read_stock'], {'key': 'read_stock'}):
            with self.subTest(value=value):
                self.assertFalse(self.pack.allows_node('read', {'tool_key': value}))

    def test_a_kind_that_names_no_tool_or_evaluator_is_a_programming_error(self):
        for kind in ('start', 'agent', 'end', 'knowledge'):
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                self.pack.allows_node(kind, {})


class FileTest(unittest.TestCase):
    def write(self, directory, name, data):
        path = Path(directory) / name
        path.write_text(data if isinstance(data, str) else json.dumps(data), encoding='utf-8')
        return path

    def test_the_file_name_must_be_the_pack_id(self):
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(load_pack_file(self.write(directory, 'demo.stock.json', own_pack())).pack_id, 'demo.stock')
            with self.assertRaises(PackError) as caught:
                load_pack_file(self.write(directory, 'other.json', own_pack()))
            self.assertEqual(caught.exception.code, 'pack_file_name_mismatch')

    def test_broken_json_and_duplicate_keys_are_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            for text in ('{', '[]', '{"pack_id": "a.b", "pack_id": "a.c"}'):
                with self.subTest(text=text):
                    with self.assertRaises(PackError) as caught:
                        load_pack_file(self.write(directory, 'demo.stock.json', text))
                    self.assertEqual(caught.exception.code, 'pack_file_invalid')

    def test_the_declarations_shipped_with_the_modules_are_valid_and_keep_the_old_tool_names(self):
        lab = {pack.pack_id: pack for pack in PackRegistry().load_directory(LAB_DIR)}
        self.assertEqual(sorted(lab), ['core.synthetic', 'sales.settlement'])
        synthetic = lab['core.synthetic']
        self.assertEqual((synthetic.read_tool_keys, synthetic.action_tool_keys, synthetic.evaluator_keys),
                         (('read_goal', 'read_policy'), ('synthetic.spend',), ('spend_with_citation@1',)))
        self.assertEqual((synthetic.always_on, synthetic.runtime, synthetic.requires_modules), (True, 'own', ('agentic_smb_lab',)))
        inventory = {pack.pack_id: pack for pack in PackRegistry().load_directory(INVENTORY_DIR)}['inventory.replenishment']
        self.assertEqual((inventory.read_tool_keys, inventory.action_tool_keys, inventory.evaluator_keys),
                         (('read_replenishment_inventory', 'read_replenishment_policy'), ('apply_replenishment_decision',), ('native_stock_target@1',)))
        self.assertEqual((inventory.always_on, inventory.runtime, inventory.requires_modules),
                         (False, 'own', ('agentic_smb_replenishment', 'purchase_stock')))
        settlement = lab['sales.settlement']
        self.assertEqual((settlement.runtime, settlement.requires_modules, settlement.subject_fields),
                         ('generic', ('agentic_smb_lab',), ('connection_ref',)))
        self.assertEqual((settlement.read_tool_keys, settlement.action_tool_keys, settlement.evaluator_keys),
                         (('read_settlement_policy', 'read_settlement_reconciliation'), ('draft_settlement_note',), ('settlement_note_matches_reconcile@1',)))

    def test_the_pos_sales_pack_reads_twice_drafts_one_note_and_sends_nothing(self):
        packs = {pack.pack_id: pack for pack in PackRegistry().load_directory(POS_SALES_DIR)}
        self.assertEqual(sorted(packs), ['pos.sales'])
        pack = packs['pos.sales']
        self.assertEqual((pack.runtime, pack.always_on, pack.requires_modules, pack.subject_fields),
                         ('generic', False, ('agentic_smb_pos_sales',), ('connection_ref', 'business_date')))
        self.assertEqual((pack.read_tool_keys, pack.action_tool_keys, pack.evaluator_keys),
                         (('read_pos_sales_policy', 'read_pos_sales_reconciliation'), ('draft_pos_sales_close_note',),
                          ('pos_sales_close_note_matches_reconcile@1',)))
        self.assertIsNone(pack.send_tool)
        self.assertEqual({tool.effect for tool in pack.tools}, {'none', 'draft'})
        schema = pack.agent['decision_schema']
        self.assertEqual(sorted(schema['required']), sorted(schema['properties']))
        self.assertEqual(schema['required'], ['summary'])
        self.assertEqual(sorted(pack.legacy_agent['decision_schema']['required']),
                         ['completed_minor', 'difference_codes', 'evidence_refs', 'sale_minor', 'summary', 'unprojected_minor', 'verdict'])

    def test_the_shipped_packs_do_not_share_a_tool_key(self):
        registry = PackRegistry()
        registry.load_directory(LAB_DIR)
        registry.load_directory(INVENTORY_DIR)
        registry.load_directory(POS_SALES_DIR)
        keys = [key for pack in registry.packs() for key in (*pack.read_tool_keys, *pack.action_tool_keys, *pack.evaluator_keys)]
        self.assertEqual(len(keys), len(set(keys)))

    def test_the_module_helper_points_at_the_tool_packs_folder_next_to_it(self):
        self.assertEqual(pack_directory(ROOT / 'custom_addons/agentic_smb_lab/models/x.py'), LAB_DIR)


class RegistryTest(unittest.TestCase):
    def test_a_pack_is_found_by_id_tool_and_evaluator(self):
        registry = PackRegistry()
        registry.register(ToolPack.from_dict(own_pack()))
        self.assertEqual(registry.get('demo.stock').pack_id, 'demo.stock')
        self.assertEqual(registry.pack_of_tool('apply_stock').pack_id, 'demo.stock')
        self.assertEqual(registry.pack_of_evaluator('stock_ok@1').pack_id, 'demo.stock')
        self.assertIsNone(registry.get('demo.other'))
        self.assertIsNone(registry.pack_of_tool('nothing'))
        self.assertIsNone(registry.pack_of_evaluator('nothing@1'))

    def test_registering_the_same_pack_twice_changes_nothing(self):
        registry = PackRegistry()
        registry.register(ToolPack.from_dict(own_pack()))
        registry.register(ToolPack.from_dict(own_pack()))
        self.assertEqual([pack.pack_id for pack in registry.packs()], ['demo.stock'])

    def test_a_different_pack_with_the_same_id_is_refused(self):
        registry = PackRegistry()
        registry.register(ToolPack.from_dict(own_pack()))
        with self.assertRaises(PackError) as caught:
            registry.register(ToolPack.from_dict(own_pack(title='Changed')))
        self.assertEqual(caught.exception.code, 'pack_already_registered')

    def test_two_packs_cannot_declare_the_same_tool_or_evaluator(self):
        registry = PackRegistry()
        registry.register(ToolPack.from_dict(own_pack()))
        clash = own_pack(pack_id='demo.other')
        with self.assertRaises(PackError) as caught:
            registry.register(ToolPack.from_dict(clash))
        self.assertEqual(caught.exception.code, 'pack_tool_key_taken')
        distinct = own_pack(pack_id='demo.other')
        distinct['tools'] = [dict(tool, key=tool['key'] + '_2') for tool in distinct['tools']]
        with self.assertRaises(PackError) as caught:
            registry.register(ToolPack.from_dict(distinct))
        self.assertEqual(caught.exception.code, 'pack_evaluator_key_taken')
        self.assertEqual([pack.pack_id for pack in registry.packs()], ['demo.stock'])

    def test_a_refused_registration_leaves_nothing_behind(self):
        registry = PackRegistry()
        registry.register(ToolPack.from_dict(own_pack()))
        partly = own_pack(pack_id='demo.other')
        partly['tools'][0]['key'] = 'read_other'
        with self.assertRaises(PackError):
            registry.register(ToolPack.from_dict(partly))
        self.assertIsNone(registry.pack_of_tool('read_other'))

    def test_packs_are_listed_in_id_order(self):
        registry = PackRegistry()
        for pack_id, suffix in (('demo.zeta', '_z'), ('demo.alpha', '_a')):
            data = own_pack(pack_id=pack_id)
            data['tools'] = [dict(tool, key=tool['key'] + suffix) for tool in data['tools']]
            data['evaluators'] = [dict(item, key=item['key'].replace('@', suffix + '@')) for item in data['evaluators']]
            registry.register(ToolPack.from_dict(data))
        self.assertEqual([pack.pack_id for pack in registry.packs()], ['demo.alpha', 'demo.zeta'])


class EnablementTest(unittest.TestCase):
    def registry(self):
        registry = PackRegistry()
        registry.register(ToolPack.from_dict(own_pack()))
        registry.register(ToolPack.from_dict(generic_pack()))
        always = own_pack(pack_id='demo.base', always_on=True, requires_modules=[])
        always['tools'] = [dict(tool, key=tool['key'] + '_b') for tool in always['tools']]
        always['evaluators'] = [dict(item, key=item['key'].replace('@', '_b@')) for item in always['evaluators']]
        registry.register(ToolPack.from_dict(always))
        return registry

    def ids(self, enabled):
        return [pack.pack_id for pack in enabled.packs]

    def test_without_a_setting_every_pack_whose_modules_are_installed_is_on(self):
        self.assertEqual(self.ids(self.registry().enabled({'alpha', 'beta'}, None)), ['demo.base', 'demo.notes', 'demo.stock'])

    def test_a_pack_is_off_while_one_of_its_modules_is_missing(self):
        self.assertEqual(self.ids(self.registry().enabled({'alpha'}, None)), ['demo.base', 'demo.notes'])
        self.assertEqual(self.ids(self.registry().enabled(set(), None)), ['demo.base'])

    def test_a_setting_limits_the_packs_to_the_listed_ones(self):
        enabled = self.registry().enabled({'alpha', 'beta'}, ['demo.notes'])
        self.assertEqual(self.ids(enabled), ['demo.base', 'demo.notes'])

    def test_an_empty_setting_turns_off_everything_except_always_on_packs(self):
        self.assertEqual(self.ids(self.registry().enabled({'alpha', 'beta'}, [])), ['demo.base'])

    def test_a_listed_pack_still_needs_its_modules(self):
        self.assertEqual(self.ids(self.registry().enabled({'alpha'}, ['demo.stock', 'demo.notes'])), ['demo.base', 'demo.notes'])

    def test_a_listed_pack_that_does_not_exist_is_ignored(self):
        self.assertEqual(self.ids(self.registry().enabled({'alpha', 'beta'}, ['demo.ghost'])), ['demo.base'])

    def test_require_returns_the_pack_or_refuses_with_a_fixed_code(self):
        enabled = self.registry().enabled({'alpha'}, None)
        self.assertEqual(enabled.require('demo.notes').pack_id, 'demo.notes')
        with self.assertRaises(PackError) as caught:
            enabled.require('demo.stock')
        self.assertEqual(caught.exception.code, 'tool_pack_not_enabled')
        self.assertTrue(enabled.has('demo.notes'))
        self.assertFalse(enabled.has('demo.stock'))

    def test_the_input_is_not_changed_by_the_check(self):
        installed, entitled = {'alpha'}, ['demo.notes']
        self.registry().enabled(installed, entitled)
        self.assertEqual((installed, entitled), ({'alpha'}, ['demo.notes']))

    def test_an_entitled_value_that_is_not_a_list_of_text_is_refused(self):
        for bad in ('demo.notes', {'demo.notes': 1}, [1], [None], 5):
            with self.subTest(bad=bad):
                with self.assertRaises(PackError) as caught:
                    self.registry().enabled({'alpha'}, bad)
                self.assertEqual(caught.exception.code, 'tool_pack_setting_invalid')

    def test_enabled_packs_can_be_made_directly_for_the_default_of_a_compiler(self):
        registry = self.registry()
        everything = EnabledPacks.of(registry.packs())
        self.assertEqual(self.ids(everything), ['demo.base', 'demo.notes', 'demo.stock'])


if __name__ == '__main__':
    unittest.main()
