import json
from pathlib import Path

from saas.domain.intake import BusinessIntake, InvalidIntakeError

MAX_INTAKE_BYTES = 256 * 1024


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise InvalidIntakeError(('같은 항목을 두 번 입력했습니다.',))
        result[key] = value
    return result


def _invalid_number(_value):
    raise InvalidIntakeError(('수에는 유한한 숫자를 입력하세요.',))


class JsonIntakeReader:
    def read(self, path: Path) -> BusinessIntake:
        try:
            with path.open('rb') as stream:
                data = stream.read(MAX_INTAKE_BYTES + 1)
        except OSError:
            raise InvalidIntakeError(('업무 진단 양식 파일을 읽을 수 없습니다.',)) from None
        return self.parse(data)

    @staticmethod
    def parse(data: bytes) -> BusinessIntake:
        if len(data) > MAX_INTAKE_BYTES:
            raise InvalidIntakeError(('업무 진단 양식 파일은 256 KiB까지 읽을 수 있습니다.',))
        try:
            record = json.loads(data.decode('utf-8-sig'), object_pairs_hook=_object, parse_constant=_invalid_number)
        except InvalidIntakeError:
            raise
        except (ValueError, RecursionError):
            raise InvalidIntakeError(('업무 진단 양식을 UTF-8 JSON 파일로 입력하세요.',)) from None
        return BusinessIntake.from_record(record)
