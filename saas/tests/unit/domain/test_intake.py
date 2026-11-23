import unittest

from saas.domain.intake import BusinessIntake, InvalidIntakeError, baseline, suggest_bundles
from saas.domain.package import BundleCatalog, BundleSpec


def example():
    return {
        'business_type': '카페', 'employee_count': 3,
        'tasks': [
            {'role': '점주', 'name': '판매장부 옮기기', 'weekly_times': 5, 'minutes': 8,
             'repeat_locations': ['주문표', '장부'], 'covers': ['sales_copy']},
            {'role': '직원', 'name': '사진 정리', 'weekly_times': 2, 'minutes': 10, 'covers': ['photos']},
        ],
        'sheets': ['일별 매출 합계'], 'morning_numbers': ['전날 순매출'],
        'stop_points': [{'decision': '발주', 'person': '점주', 'criterion': '재고가 이틀분보다 적습니다.'}],
        'external_services': ['POS'], 'requests': ['판매장부의 중복 입력을 줄입니다.'],
    }


class BusinessIntakeTest(unittest.TestCase):
    def test_the_form_keeps_work_and_manual_hours(self):
        intake = BusinessIntake.from_record(example())
        self.assertEqual((intake.business_type, intake.employee_count), ('카페', 3))
        self.assertEqual(intake.tasks[0].repeat_locations, ('주문표', '장부'))
        self.assertEqual((intake.stop_points[0].person, intake.stop_points[0].criterion), ('점주', '재고가 이틀분보다 적습니다.'))
        self.assertEqual((intake.sheets, intake.morning_numbers, intake.external_services, intake.requests),
                         (('일별 매출 합계',), ('전날 순매출',), ('POS',), ('판매장부의 중복 입력을 줄입니다.',)))
        self.assertEqual(baseline(intake), 60)

    def test_the_form_reports_unknown_fields_and_all_invalid_work_entries(self):
        form = example()
        form['unexpected'] = True
        form['employee_count'] = True
        form['tasks'][0].update(weekly_times=0, minutes=-1)
        form['stop_points'][0].pop('criterion')
        with self.assertRaises(InvalidIntakeError) as caught:
            BusinessIntake.from_record(form)
        for field in ('업무 진단 양식', 'employee_count', 'weekly_times', 'minutes', 'criterion'):
            self.assertTrue(any(field in entry for entry in caught.exception.errors), field)

    def test_matching_tags_add_requirements_and_report_uncovered_work(self):
        catalog = BundleCatalog((
            BundleSpec('platform.core', 'Platform', required=True, modules=('agentic_smb',)),
            BundleSpec('sales.orders', 'Sales', modules=('sale',)),
            BundleSpec('sales.import', 'Sales from POS', modules=('point_of_sale',), requires=('sales.orders',), covers=('sales_copy',)),
        ))
        proposal = suggest_bundles(BusinessIntake.from_record(example()), catalog)
        self.assertEqual(proposal.matched_bundles, ('sales.import',))
        self.assertEqual(proposal.suggested_bundles, ('platform.core', 'sales.orders', 'sales.import'))
        self.assertEqual((proposal.unmatched_tasks, proposal.weekly_baseline_minutes), (('사진 정리',), 60))
