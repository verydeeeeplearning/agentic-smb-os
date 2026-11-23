"""The platform contract rejects malformed limits at startup."""

import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
import unittest

ADDON = Path(__file__).resolve().parents[2] / 'custom_addons' / 'agentic_smb'
sys.path.insert(0, str(ADDON))

from platform_limits import LIMITS, load_limits  # noqa: E402
from platform_contract import bounded_quantity_pattern


class PlatformLimitsTest(unittest.TestCase):
    def test_decimal_pattern_accepts_every_quantity_through_a_non_round_limit(self):
        pattern = re.compile(bounded_quantity_pattern(317))
        self.assertTrue(all(pattern.fullmatch(str(value)) for value in range(318)))
        self.assertTrue(all(not pattern.fullmatch(value) for value in ('01', '318', '401', '9999', '-1', '1.2')))

    def test_loaded_values_and_ranges_are_read_only(self):
        self.assertEqual(LIMITS['replenishment.max_quantity'], 100_000)
        self.assertEqual(dict(LIMITS['monitor.interval_seconds']), {'min': 1, 'max': 300})
        with self.assertRaises(TypeError):
            LIMITS['replenishment.max_quantity'] = 1
        with self.assertRaises(TypeError):
            LIMITS['monitor.interval_seconds']['max'] = 1

    def test_version_extra_missing_and_invalid_values_are_refused(self):
        original = json.loads((ADDON / 'contracts' / 'platform-limits.json').read_text(encoding='utf8'))
        self.assertEqual(original['schema_version'], 1)
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'limits.json'
            for name, value in (('unknown', 1), ('replenishment.max_quantity', None), ('replenishment.max_quantity', True),
                                ('monitor.interval_seconds', {'min': 2, 'max': 1}),
                                ('replenishment.deadline_hours', {'default': 24, 'max': 90})):
                limits = dict(original['limits'])
                if value is None:
                    del limits[name]
                else:
                    limits[name] = value
                path.write_text(json.dumps(dict(original, limits=limits)), encoding='utf8')
                with self.subTest(name=name, value=value), self.assertRaises(ValueError):
                    load_limits(path)
            path.write_text(json.dumps(dict(original, schema_version=2)), encoding='utf8')
            with self.assertRaises(ValueError):
                load_limits(path)
