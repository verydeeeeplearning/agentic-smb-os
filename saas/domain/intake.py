"""A customer intake, its weekly manual work, and bundles that cover it."""

from dataclasses import dataclass

from saas.domain.package import BundleCatalog
from saas.domain.tool_pack import MODULE_NAME

_FORM = frozenset(('business_type', 'employee_count', 'tasks', 'sheets', 'morning_numbers', 'stop_points', 'external_services', 'requests'))
_TASK = frozenset(('role', 'name', 'repeat_locations', 'weekly_times', 'minutes', 'covers'))
_STOP = frozenset(('decision', 'person', 'criterion'))


class InvalidIntakeError(ValueError):
    def __init__(self, errors):
        self.errors = tuple(errors)
        super().__init__('업무 진단 양식에 입력 오류가 있습니다.')


class _Fields:
    def __init__(self):
        self.errors = []

    def reject(self, path, text):
        self.errors.append(f'{path}에 {text}')

    def object(self, value, path, allowed):
        if not isinstance(value, dict):
            self.reject(path, 'JSON 객체를 입력하세요.')
            return {}
        extra = set(value) - allowed
        if extra:
            self.reject(path, f'허용하지 않는 항목이 있습니다. 허용 항목은 {", ".join(sorted(allowed))}입니다.')
        return value

    def text(self, value, path):
        if not isinstance(value, str) or not value.strip():
            self.reject(path, '빈칸이 아닌 문장을 입력하세요.')
            return ''
        return value.strip()

    def integer(self, value, path, minimum=0):
        if type(value) is not int or value < minimum:
            self.reject(path, f'{minimum} 이상의 정수를 입력하세요.')
            return 0
        return value

    def items(self, value, path):
        if not isinstance(value, list):
            self.reject(path, '목록을 입력하세요.')
            return ()
        return value

    def texts(self, value, path):
        return tuple(self.text(item, f'{path}[{index}]') for index, item in enumerate(self.items(value, path)))


@dataclass(frozen=True)
class IntakeTask:
    role: str
    name: str
    repeat_locations: tuple[str, ...]
    weekly_times: int
    minutes: int
    covers: tuple[str, ...]

    @classmethod
    def _read(cls, fields, value, path):
        item = fields.object(value, path, _TASK)
        covers = fields.texts(item.get('covers', []), path + '.covers')
        if any(not MODULE_NAME.fullmatch(tag) for tag in covers):
            fields.reject(path + '.covers', '영문 소문자로 시작하는 묶음 표지를 입력하세요.')
        return cls(fields.text(item.get('role'), path + '.role'), fields.text(item.get('name'), path + '.name'),
                   fields.texts(item.get('repeat_locations', []), path + '.repeat_locations'),
                   fields.integer(item.get('weekly_times'), path + '.weekly_times', 1),
                   fields.integer(item.get('minutes'), path + '.minutes'), covers)


@dataclass(frozen=True)
class StopPoint:
    decision: str
    person: str
    criterion: str

    @classmethod
    def _read(cls, fields, value, path):
        item = fields.object(value, path, _STOP)
        return cls(*(fields.text(item.get(key), f'{path}.{key}') for key in ('decision', 'person', 'criterion')))


@dataclass(frozen=True)
class BusinessIntake:
    business_type: str
    employee_count: int
    tasks: tuple[IntakeTask, ...]
    sheets: tuple[str, ...]
    morning_numbers: tuple[str, ...]
    stop_points: tuple[StopPoint, ...]
    external_services: tuple[str, ...]
    requests: tuple[str, ...]

    @classmethod
    def from_record(cls, data):
        fields = _Fields()
        record = fields.object(data, '업무 진단 양식', _FORM)
        tasks = tuple(IntakeTask._read(fields, task, f'tasks[{index}]') for index, task in enumerate(fields.items(record.get('tasks'), 'tasks')))
        points = tuple(StopPoint._read(fields, point, f'stop_points[{index}]')
                       for index, point in enumerate(fields.items(record.get('stop_points', []), 'stop_points')))
        intake = cls(fields.text(record.get('business_type'), 'business_type'), fields.integer(record.get('employee_count'), 'employee_count'),
                     tasks, fields.texts(record.get('sheets', []), 'sheets'), fields.texts(record.get('morning_numbers', []), 'morning_numbers'),
                     points, fields.texts(record.get('external_services', []), 'external_services'), fields.texts(record.get('requests', []), 'requests'))
        if fields.errors:
            raise InvalidIntakeError(fields.errors)
        return intake


def baseline(intake: BusinessIntake) -> int:
    return sum(task.weekly_times * task.minutes for task in intake.tasks)


@dataclass(frozen=True)
class IntakeSuggestion:
    matched_bundles: tuple[str, ...]
    suggested_bundles: tuple[str, ...]
    unmatched_tasks: tuple[str, ...]
    weekly_baseline_minutes: int


def suggest_bundles(intake: BusinessIntake, catalog: BundleCatalog) -> IntakeSuggestion:
    matches, unmatched = set(), []
    for task in intake.tasks:
        tags = set(task.covers)
        bundles = [bundle.bundle_id for bundle in catalog.bundles if not tags.isdisjoint(bundle.covers)]
        if bundles:
            matches.update(bundles)
        else:
            unmatched.append(task.name)
    direct = tuple(bundle.bundle_id for bundle in catalog.bundles if bundle.bundle_id in matches)
    suggested = catalog.draft('intake', direct).bundles
    return IntakeSuggestion(direct, suggested, tuple(unmatched), baseline(intake))
