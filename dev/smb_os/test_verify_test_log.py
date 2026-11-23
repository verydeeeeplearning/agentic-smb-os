import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from verify_test_log import main, summarize


class TestOdooResultGate(unittest.TestCase):
    def test_the_cli_summarizes_a_supported_pos_selection(self):
        with tempfile.TemporaryDirectory() as folder:
            source, summary = Path(folder) / 'odoo.log', Path(folder) / 'summary.json'
            source.write_text(
                'odoo.tests.stats: agentic_smb: 1 tests\n'
                'odoo.tests.stats: agentic_smb_pos_sales: 1 tests\n'
                "odoo.tests.result: 0 failed, 0 error(s) of 2 tests when loading database 'smb_os_test'\n", encoding='utf-8')
            args = ['verify_test_log.py', '--log', str(source), '--summary', str(summary), '--exit-code', '0',
                    '--module', 'agentic_smb', '--module', 'agentic_smb_pos_sales']
            with mock.patch('sys.argv', args), mock.patch('builtins.print'), self.assertRaises(SystemExit) as exit_info:
                main()
            self.assertEqual(exit_info.exception.code, 0)
            self.assertEqual(json.loads(summary.read_text(encoding='utf-8'))['module_test_counts'],
                             {'agentic_smb': 1, 'agentic_smb_pos_sales': 1})

    def test_selected_addon_must_have_its_own_nonzero_test_statistics(self):
        summary = "odoo.tests.result: 0 failed, 0 error(s) of 3 tests when loading database 'smb_os_test'"
        core = 'odoo.tests.stats: agentic_smb: 2 tests\n'
        addon = 'odoo.tests.stats: agentic_smb_replenishment: 1 tests\n'
        self.assertFalse(summarize(core + summary, 0, 'agentic_smb_replenishment')['passed'])
        self.assertEqual(summarize(core + addon + summary, 0, 'agentic_smb_replenishment')['module_tests'], 1)

    def test_positive_and_negative_results(self):
        module = "odoo.tests.stats: agentic_smb: 29 tests 1.76s 885 queries\n"
        result = "odoo.tests.result: {failed} failed, {errors} error(s) of {tests} tests when loading database 'smb_os_test'"
        for name, text, exit_code, expected in (
            ("normal", module + result.format(failed=0, errors=0, tests=27), 0, True),
            ("zero_tests", result.format(failed=0, errors=0, tests=0), 0, False),
            ("other_module_only", result.format(failed=0, errors=0, tests=4), 0, False),
            ("failed", module + result.format(failed=1, errors=0, tests=27), 0, False),
            ("error", module + result.format(failed=0, errors=1, tests=27), 0, False),
            ("bad_exit", module + result.format(failed=0, errors=0, tests=27), 1, False),
            ("missing_summary", module, 0, False),
        ):
            with self.subTest(name=name):
                self.assertEqual(summarize(text, exit_code)["passed"], expected)


if __name__ == "__main__":
    unittest.main()
