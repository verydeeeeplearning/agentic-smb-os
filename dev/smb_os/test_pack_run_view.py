"""How a pack run is written for the people of a store: what it read, what it drafted and how the draft was checked.

No Odoo is needed. The screen shows stored values only, and a value without a Korean label is shown under its own name."""

from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'custom_addons/agentic_smb'))

import pack_run_view as view  # noqa: E402

POLICY, RECONCILIATION = 'read_pos_sales_policy', 'read_pos_sales_reconciliation'
FACTS = {
    POLICY: {'evidence_ref': 'pos-sales-policy@1', 'currency': 'KRW', 'coverage': 'provider_orders_created_on_one_business_day',
             'timezone': 'Asia/Seoul', 'draft_only': True, 'summary_max_chars': 600, 'difference_sample': 20,
             'boundary': {'invoice_created': False, 'accounting_posted': False, 'automatic_reversal': False, 'message_sent': False}},
    RECONCILIATION: {'evidence_ref': 'job-1', 'reconcile_ref': 'job-1', 'connection_ref': 'conn-1', 'business_date': '2026-11-09',
                     'timezone': 'Asia/Seoul', 'source_mode': 'mock', 'is_match': False, 'source_complete': True, 'order_count': 3,
                     'provider': {'completed_minor': '45000', 'cancelled_minor': '5000', 'order_count': 3},
                     'odoo': {'sale_minor': '40000', 'order_count': 2}, 'unprojected_minor': '5000',
                     'difference_codes': ['order_not_projected'], 'difference_count': 1,
                     'differences': [{'code': 'order_not_projected', 'order_ref': 'o-3', 'provider_minor': '5000'}],
                     'scope_manifest_hash': 'abc123'},
}
NOTE = {'verdict': 'needs_review', 'summary': '주문 1건이 판매 주문으로 반영되지 않았습니다.', 'difference_codes': ['order_not_projected'],
        'completed_minor': '45000', 'sale_minor': '40000', 'unprojected_minor': '5000', 'evidence_refs': ['pos-sales-policy@1', 'job-1']}
RESULT = {'verified': True, 'run_ref': 'r-1', 'draft_ref': 'd-1', 'facts_hash': 'h',
          'evaluation': {'passed': True, 'evaluator': 'pos_sales_close_note_matches_reconcile@1',
                         'checks': {'reads_present': True, 'draft_exists': True, 'reconciliation_unchanged': True, 'note_matches': True}}}


class LabelTest(unittest.TestCase):
    def test_every_state_and_execution_kind_has_a_korean_name(self):
        self.assertEqual([view.status_label(value) for value in ('pending', 'running', 'verified', 'stopped', 'failed')],
                         ['대기', '실행 중', '검증 완료', '중단', '실패'])
        self.assertEqual([view.kind_label(value) for value in ('real', 'stub', None, False)], ['실제 모델', '모델 대역', '', ''])

    def test_a_value_the_screen_does_not_know_is_shown_as_it_is(self):
        self.assertEqual((view.status_label('paused'), view.kind_label('replay')), ('paused', 'replay'))


class SubjectTest(unittest.TestCase):
    def test_the_subject_is_one_line_per_field(self):
        self.assertEqual(view.describe_subject({'connection_ref': 'conn-1', 'business_date': '2026-11-09'}),
                         '영업일: 2026-11-09\n연결: conn-1')

    def test_an_unknown_field_keeps_its_name_and_nothing_is_an_empty_text(self):
        self.assertEqual(view.describe_subject({'store_code': 'S1'}), 'store_code: S1')
        self.assertEqual([view.describe_subject(value) for value in ({}, None, 'text')], ['', '', ''])


class FactsTest(unittest.TestCase):
    def setUp(self):
        self.text = view.describe_facts(FACTS, {POLICY: '정책', RECONCILIATION: '한 영업일의 대조 결과'})
        self.lines = self.text.splitlines()

    def test_each_tool_has_a_heading_with_its_title_in_the_order_given(self):
        headings = [line for line in self.lines if line.startswith('[')]
        self.assertEqual(headings, ['[정책]', '[한 영업일의 대조 결과]'])

    def test_a_tool_without_a_title_is_headed_by_its_key_and_follows_the_titled_ones(self):
        text = view.describe_facts({'read_other': {'evidence_ref': 'e'}, POLICY: FACTS[POLICY]}, {POLICY: '정책'})
        self.assertEqual([line for line in text.splitlines() if line.startswith('[')], ['[정책]', '[read_other]'])

    def test_amounts_are_written_as_won_and_truth_values_as_words(self):
        self.assertIn('  POS 완료 합계: 45,000원', self.lines)
        self.assertIn('  판매 주문 합계: 40,000원', self.lines)
        self.assertIn('반영되지 않은 금액: 5,000원', self.lines)
        self.assertIn('대조 일치: 아니오', self.lines)
        self.assertIn('수집 완료: 예', self.lines)

    def test_a_list_is_joined_and_an_empty_list_says_so(self):
        self.assertIn('차이 코드: order_not_projected', self.lines)
        empty = view.describe_facts({RECONCILIATION: dict(FACTS[RECONCILIATION], difference_codes=[])}, {})
        self.assertIn('차이 코드: 없음', empty.splitlines())

    def test_a_nested_group_is_indented_under_its_label(self):
        start = self.lines.index('POS 주문:')
        self.assertEqual(self.lines[start + 1:start + 4], ['  POS 완료 합계: 45,000원', '  POS 취소 합계: 5,000원', '  주문 수: 3'])

    def test_a_list_of_records_has_one_line_per_record(self):
        start = self.lines.index('차이 내역:')
        self.assertEqual(self.lines[start + 1], '  - 차이 코드: order_not_projected, order_ref: o-3, provider_minor: 5,000원')

    def test_a_field_without_a_label_is_shown_under_its_own_name_never_left_out(self):
        text = view.describe_facts({POLICY: {'evidence_ref': 'e', 'new_rule': 'x', 'alpha': 1}}, {})
        self.assertEqual(text.splitlines(), ['[read_pos_sales_policy]', '근거: e', 'alpha: 1', 'new_rule: x'])

    def test_no_facts_is_a_sentence(self):
        self.assertEqual([view.describe_facts(value, {}) for value in ({}, None)], [view.NO_FACTS, view.NO_FACTS])


class DraftTest(unittest.TestCase):
    def test_the_draft_is_one_line_per_field_with_the_verdict_in_words(self):
        self.assertEqual(view.describe_draft(NOTE).splitlines(), [
            '판정: 확인 필요', '요약: 주문 1건이 판매 주문으로 반영되지 않았습니다.', '차이 코드: order_not_projected',
            'POS 완료 합계: 45,000원', '판매 주문 합계: 40,000원', '반영되지 않은 금액: 5,000원', '근거: pos-sales-policy@1, job-1'])

    def test_a_settlement_note_uses_the_same_labels_as_the_approval_screen(self):
        note = {'verdict': 'matched', 'summary': '일치합니다.', 'difference_codes': [], 'captured_minor': '12000',
                'refunded_minor': '2000', 'net_minor': '10000', 'evidence_refs': ['p', 'r']}
        self.assertEqual(view.describe_draft(note).splitlines(), [
            '판정: 일치', '요약: 일치합니다.', '차이 코드: 없음', '결제 합계: 12,000원', '환불 합계: 2,000원', '순 합계: 10,000원', '근거: p, r'])

    def test_no_draft_is_a_sentence(self):
        self.assertEqual([view.describe_draft(value) for value in (None, {}, 'text')], [view.NO_DRAFT] * 3)


class EvaluationTest(unittest.TestCase):
    def test_a_passed_evaluation_lists_each_check(self):
        self.assertEqual(view.describe_evaluation(RESULT).splitlines(), [
            '평가 결과: 통과', '평가 기준: pos_sales_close_note_matches_reconcile@1', '필요한 사실을 모두 읽음: 통과', '초안이 있음: 통과',
            '대조 뒤에 주문과 판매 주문이 변경되지 않음: 통과', '초안이 대조 결과와 같음: 통과'])

    def test_a_failed_check_is_named_and_the_reason_the_worker_gave_follows(self):
        result = {'verified': False, 'code': 'evaluation_failed',
                  'evaluation': {'passed': False, 'checks': {'note_matches': False, 'custom_check': True}}}
        self.assertEqual(view.describe_evaluation(result).splitlines(),
                         ['평가 결과: 미통과', '초안이 대조 결과와 같음: 미통과', 'custom_check: 통과', '사유: evaluation_failed'])

    def test_a_run_that_was_not_evaluated_says_so_with_its_reason(self):
        self.assertEqual([view.describe_evaluation(value) for value in (None, {}, 'text')], [view.NOT_EVALUATED] * 3)
        self.assertEqual(view.describe_evaluation({'reason': 'stopped by a manager'}), view.NOT_EVALUATED + '\n사유: stopped by a manager')
        self.assertEqual(view.describe_evaluation({'verified': False, 'code': 'model_budget_exhausted', 'detail': {'a': 1}}),
                         view.NOT_EVALUATED + '\n사유: model_budget_exhausted\ndetail: {"a": 1}')


class CodeTest(unittest.TestCase):
    """A code the server stores is written in the words of the screens, with the code behind it for support."""

    def test_the_difference_codes_of_a_draft_are_written_in_words(self):
        lines = view.describe_draft({'verdict': 'needs_review', 'difference_codes': ['not_projected', 'amount_mismatch']}).splitlines()
        self.assertIn('차이 코드: 판매 주문으로 반영되지 않음 (not_projected), 판매 주문 합계가 다름 (amount_mismatch)', lines)

    def test_the_code_and_the_readiness_of_one_difference_are_written_in_words(self):
        facts = {RECONCILIATION: {'differences': [{'order_id': 'A-1', 'code': 'not_projected', 'readiness': 'code_missing'}]}}
        self.assertIn('  - 차이 코드: 판매 주문으로 반영되지 않음 (not_projected), 주문 번호: A-1, 반영 준비 상태: 상품 코드 없음 (code_missing)',
                      view.describe_facts(facts, {}).splitlines())

    def test_a_code_the_screen_does_not_know_stays_as_it_is(self):
        self.assertIn('차이 코드: brand_new_code', view.describe_draft({'difference_codes': ['brand_new_code']}).splitlines())
        self.assertIn('자료 종류: mock', view.describe_facts({RECONCILIATION: {'source_mode': 'mock'}}, {}).splitlines())

    def test_the_kind_of_source_is_written_in_words(self):
        self.assertIn('자료 종류: 가상 환경 (mock_contract)', view.describe_facts({RECONCILIATION: {'source_mode': 'mock_contract'}}, {}).splitlines())

    def test_the_counts_and_limits_of_the_pos_facts_have_labels(self):
        facts = {POLICY: {'summary_max_chars': 600, 'difference_sample': 20, 'boundary': {'invoice_created': False, 'message_sent': False}},
                 RECONCILIATION: {'provider': {'completed_count': 3, 'cancelled_count': 1, 'open_count': 0}, 'odoo': {'sale_order_count': 2}}}
        lines = view.describe_facts(facts, {}).splitlines()
        for line in ('요약 글자 수 한도: 600', '차이 내역 표시 한도: 20', '  청구서 생성: 아니오', '  메시지 전송: 아니오', '  POS 완료 주문 수: 3',
                     '  POS 취소 주문 수: 1', '  진행 중인 주문 수: 0', '  판매 주문 수: 2'):
            self.assertIn(line, lines)


class NamesTest(unittest.TestCase):
    def test_a_reference_is_shown_by_the_name_the_caller_found_for_it(self):
        subject = {'connection_ref': 'conn-1', 'business_date': '2026-11-09'}
        self.assertEqual(view.describe_subject(subject, {'connection_ref': '토스 POS 1호점'}), '영업일: 2026-11-09\n연결: 토스 POS 1호점')

    def test_without_a_name_the_reference_itself_is_shown(self):
        subject = {'connection_ref': 'conn-1'}
        self.assertEqual([view.describe_subject(subject, names) for names in (None, {}, {'other_ref': 'x'}, {'connection_ref': ''})],
                         ['연결: conn-1'] * 4)


class TitleTest(unittest.TestCase):
    def test_the_title_of_a_run_is_its_workflow_and_what_it_ran_for_without_references(self):
        self.assertEqual(view.record_title('POS 일 매출 마감', {'connection_ref': 'conn-1', 'business_date': '2026-11-09'}), 'POS 일 매출 마감 · 2026-11-09')
        self.assertEqual(view.record_title('정산 메모', {'connection_ref': 'conn-1'}), '정산 메모')

    def test_a_run_without_a_workflow_name_or_a_subject_still_has_a_title_or_none(self):
        self.assertEqual(view.record_title('', {'business_date': '2026-11-09'}), '2026-11-09')
        self.assertEqual([view.record_title(name, subject) for name, subject in ((None, None), ('', {}), ('마감', 'text'))], ['', '', '마감'])


class HeadlineTest(unittest.TestCase):
    def test_the_headline_of_a_list_row_is_the_verdict_and_the_summary(self):
        self.assertEqual(view.headline(NOTE), '확인 필요 · 주문 1건이 판매 주문으로 반영되지 않았습니다.')

    def test_a_long_summary_is_cut_and_a_run_without_a_draft_has_no_headline(self):
        line = view.headline(dict(NOTE, summary='가' * 300))
        self.assertEqual((len(line), line.endswith('…')), (len('확인 필요 · ') + view.HEADLINE_CHARS + 1, True))
        self.assertEqual([view.headline(value) for value in (None, {}, {'verdict': 'matched'})], ['', '', '일치'])


class CostTest(unittest.TestCase):
    def test_the_model_cost_is_written_in_dollars_from_micro_dollars(self):
        self.assertEqual([view.format_cost(value) for value in (0, 1, 1234, 1_500_000)], ['$0.000000', '$0.000001', '$0.001234', '$1.500000'])


if __name__ == '__main__':
    unittest.main()
