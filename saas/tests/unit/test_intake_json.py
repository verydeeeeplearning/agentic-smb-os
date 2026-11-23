import json
import tempfile
import unittest
from pathlib import Path

from saas.domain.intake import InvalidIntakeError
from saas.infrastructure.intake_json import JsonIntakeReader, MAX_INTAKE_BYTES


class IntakeJsonTest(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(folder) / 'intake.json'

    def test_utf8_form_and_bom_are_read(self):
        data = {'business_type': '카페', 'employee_count': 1, 'tasks': []}
        self.path.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8-sig')
        self.assertEqual(JsonIntakeReader().read(self.path).business_type, '카페')

    def test_array_unknown_keys_duplicate_keys_and_oversized_input_are_refused(self):
        for sample in (b'[]', b'{"business_type":"shop","employee_count":1,"tasks":[],"unknown":1}',
                       b'{"employee_count": 1, "employee_count": 2}', b' ' * (MAX_INTAKE_BYTES + 1), b'\xff'):
            with self.subTest(byte_count=len(sample)), self.assertRaises(InvalidIntakeError):
                self.path.write_bytes(sample)
                JsonIntakeReader().read(self.path)
