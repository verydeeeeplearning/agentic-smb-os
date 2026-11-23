"""Delivered workflow templates: the declaration a module ships, and the registry. No Odoo is needed."""

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'custom_addons/agentic_smb'))

from tool_pack_contract import PackRegistry  # noqa: E402
from bundle_contract import BundleRegistry, load_bundle_file  # noqa: E402
from workflow_contract import (WorkflowError, WorkflowRegistry, WorkflowTemplate, load_workflow_file, workflow_directory)  # noqa: E402

POS_SALES = ROOT / 'custom_addons/agentic_smb_pos_sales'


def setUpModule():
    registry = BundleRegistry()
    declaration = load_bundle_file(POS_SALES / 'bundles/pos.toss_sales.json')
    registry.register(POS_SALES.name, (declaration,), core_api=1, facts=((declaration.facts, dict),))
    replacement = patch('workflow_contract.BUNDLES', registry)
    replacement.start()
    unittest.addModuleCleanup(replacement.stop)


def template(**changes):
    data = {'schema_version': 1, 'workflow_id': 'pos.daily_close', 'version': 1, 'title': 'POS 일 매출 마감', 'pack_id': 'pos.sales',
            'instruction': '대조 결과를 그대로 옮겨 마감 메모를 작성합니다.', 'schedule': {'kind': 'business_day_close', 'delay_minutes': 30}}
    data.update(changes)
    return data


class TemplateTest(unittest.TestCase):
    def refused(self, code, **changes):
        with self.assertRaises(WorkflowError) as caught:
            WorkflowTemplate.from_dict(template(**changes))
        self.assertEqual(caught.exception.code, code)

    def test_a_declaration_becomes_a_template_and_goes_back_to_the_same_data(self):
        workflow = WorkflowTemplate.from_dict(template())
        self.assertEqual((workflow.workflow_id, workflow.version, workflow.title, workflow.pack_id),
                         ('pos.daily_close', 1, 'POS 일 매출 마감', 'pos.sales'))
        self.assertEqual((workflow.schedule.kind, workflow.schedule.minutes), ('business_day_close', 30))
        self.assertEqual(workflow.to_dict(), template())

    def test_the_id_and_the_pack_are_two_lower_case_words_joined_by_a_dot(self):
        for bad in ('', 'pos', 'Pos.daily', 'pos.daily.close', 'pos.', 7, None):
            with self.subTest(workflow_id=bad):
                self.refused('workflow_id_invalid', workflow_id=bad)
            with self.subTest(pack_id=bad):
                self.refused('workflow_pack_invalid', pack_id=bad)

    def test_the_version_is_a_whole_number_from_1_to_1000(self):
        for bad in (0, 1001, '1', 1.0, True, None):
            with self.subTest(version=bad):
                self.refused('workflow_version_invalid', version=bad)

    def test_the_title_and_the_instruction_are_texts_within_their_limits(self):
        for bad in ('', '   ', 'x' * 101, 5):
            with self.subTest(title=bad):
                self.refused('workflow_title_invalid', title=bad)
        for bad in ('', '   ', 'x' * 1201, None):
            with self.subTest(instruction=str(bad)[:10]):
                self.refused('workflow_instruction_invalid', instruction=bad)
        self.assertEqual(len(WorkflowTemplate.from_dict(template(instruction='x' * 1200)).instruction), 1200)

    def test_an_item_the_reader_does_not_know_or_a_missing_one_is_refused(self):
        self.refused('workflow_fields_invalid', owner='us')
        for name in template():
            data = template()
            del data[name]
            with self.subTest(missing=name), self.assertRaises(WorkflowError) as caught:
                WorkflowTemplate.from_dict(data)
            self.assertEqual(caught.exception.code, 'workflow_fields_invalid')
        with self.assertRaises(WorkflowError):
            WorkflowTemplate.from_dict(['not', 'an', 'object'])

    def test_only_this_schema_version_is_read(self):
        for bad in (0, 2, '1', None):
            with self.subTest(schema_version=bad):
                self.refused('workflow_schema_unsupported', schema_version=bad)

    def test_a_schedule_after_the_business_day_names_a_delay_of_up_to_12_hours(self):
        for good in (0, 30, 720):
            self.assertEqual(WorkflowTemplate.from_dict(template(schedule={'kind': 'business_day_close', 'delay_minutes': good})).schedule.minutes, good)
        for bad in ({'kind': 'business_day_close'}, {'kind': 'business_day_close', 'delay_minutes': -1},
                    {'kind': 'business_day_close', 'delay_minutes': 721}, {'kind': 'business_day_close', 'delay_minutes': '30'},
                    {'kind': 'business_day_close', 'delay_minutes': 30, 'every_minutes': 10}):
            with self.subTest(schedule=bad):
                self.refused('workflow_schedule_invalid', schedule=bad)

    def test_an_interval_schedule_repeats_every_5_minutes_to_one_day(self):
        for good in (5, 10, 1440):
            schedule = WorkflowTemplate.from_dict(template(schedule={'kind': 'interval', 'every_minutes': good})).schedule
            self.assertEqual((schedule.kind, schedule.minutes), ('interval', good))
        for bad in ({'kind': 'interval'}, {'kind': 'interval', 'every_minutes': 4}, {'kind': 'interval', 'every_minutes': 1441},
                    {'kind': 'interval', 'delay_minutes': 10}, {'kind': 'cron', 'expression': '* * * * *'}, {}, None, 'daily'):
            with self.subTest(schedule=bad):
                self.refused('workflow_schedule_invalid', schedule=bad)

    def test_a_business_day_schedule_may_name_what_is_prepared_before_the_run(self):
        data = template(schedule={'kind': 'business_day_close', 'delay_minutes': 30, 'prepare': 'pos_sales_day'})
        workflow = WorkflowTemplate.from_dict(data)
        self.assertEqual((workflow.schedule.prepare, workflow.to_dict()), ('pos_sales_day', data))
        self.assertEqual(WorkflowTemplate.from_dict(template()).schedule.prepare, '')
        for bad in ({'kind': 'business_day_close', 'delay_minutes': 30, 'prepare': 'send_mail'},
                    {'kind': 'business_day_close', 'delay_minutes': 30, 'prepare': ''},
                    {'kind': 'business_day_close', 'delay_minutes': 30, 'prepare': None},
                    {'kind': 'interval', 'every_minutes': 10, 'prepare': 'pos_sales_day'}):  # it collects one business day
            with self.subTest(schedule=bad):
                self.refused('workflow_schedule_invalid', schedule=bad)

    def test_two_templates_with_the_same_content_are_equal(self):
        self.assertEqual(WorkflowTemplate.from_dict(template()), WorkflowTemplate.from_dict(json.loads(json.dumps(template()))))
        self.assertNotEqual(WorkflowTemplate.from_dict(template()), WorkflowTemplate.from_dict(template(version=2)))


class FileTest(unittest.TestCase):
    def write(self, name, data):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / name
        path.write_text(data if isinstance(data, str) else json.dumps(data, ensure_ascii=False), encoding='utf-8')
        return path

    def test_a_file_is_read_and_must_carry_the_name_of_its_workflow(self):
        self.assertEqual(load_workflow_file(self.write('pos.daily_close.json', template())).workflow_id, 'pos.daily_close')
        with self.assertRaises(WorkflowError) as caught:
            load_workflow_file(self.write('other.json', template()))
        self.assertEqual(caught.exception.code, 'workflow_file_name_mismatch')

    def test_a_file_that_is_not_json_or_repeats_a_key_is_refused(self):
        for bad in ('{not json', '[]', '{"version": 1, "version": 2}'):
            with self.subTest(content=bad), self.assertRaises(WorkflowError) as caught:
                load_workflow_file(self.write('pos.daily_close.json', bad))
            self.assertEqual(caught.exception.code, 'workflow_file_invalid')

    def test_the_folder_of_a_module_is_found_from_any_file_in_it(self):
        self.assertEqual(workflow_directory(POS_SALES / 'models' / '__init__.py'), POS_SALES / 'workflows')
        with self.assertRaises(WorkflowError):
            workflow_directory(Path(tempfile.gettempdir()) / 'no-module-here.py')


class RegistryTest(unittest.TestCase):
    def test_a_template_is_registered_once_and_the_same_content_again_changes_nothing(self):
        registry = WorkflowRegistry()
        first = registry.register(WorkflowTemplate.from_dict(template()))
        self.assertEqual(registry.register(WorkflowTemplate.from_dict(template())), first)
        self.assertEqual((registry.get('pos.daily_close'), registry.get('pos.other')), (first, None))
        self.assertEqual(registry.workflows(), (first,))

    def test_another_content_under_the_same_id_is_refused(self):
        registry = WorkflowRegistry()
        registry.register(WorkflowTemplate.from_dict(template()))
        with self.assertRaises(WorkflowError) as caught:
            registry.register(WorkflowTemplate.from_dict(template(version=2)))
        self.assertEqual(caught.exception.code, 'workflow_already_registered')

    def test_a_missing_folder_holds_no_template(self):
        self.assertEqual(WorkflowRegistry().load_directory(Path(tempfile.gettempdir()) / 'saas-no-workflows'), [])


class ShippedTemplateTest(unittest.TestCase):
    """custom_addons/agentic_smb_pos_sales/workflows/pos.daily_close.json, as it is committed."""

    @classmethod
    def setUpClass(cls):
        cls.loaded = WorkflowRegistry().load_directory(POS_SALES / 'workflows')
        cls.packs = PackRegistry()
        cls.packs.load_directory(POS_SALES / 'tool_packs')

    def test_the_daily_close_runs_the_pos_sales_pack_of_the_same_module_after_the_business_day(self):
        self.assertEqual([workflow.workflow_id for workflow in self.loaded], ['pos.daily_close'])
        workflow = self.loaded[0]
        pack = self.packs.get(workflow.pack_id)
        self.assertEqual((workflow.pack_id, pack.runtime), ('pos.sales', 'generic'))
        self.assertEqual((workflow.schedule.kind, workflow.schedule.minutes), ('business_day_close', 30))
        self.assertEqual(workflow.schedule.prepare, 'pos_sales_day')  # the day's orders are collected and reconciled first

    def test_the_instruction_asks_for_a_draft_and_for_nothing_the_pack_cannot_do(self):
        instruction = self.loaded[0].instruction
        self.assertIn('초안', instruction)
        for word in ('전송', '송장', '전표', '환불 처리', '재고를 변경'):
            self.assertNotIn(word, instruction)


if __name__ == '__main__':
    unittest.main()
