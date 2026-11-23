from dataclasses import dataclass
from pathlib import Path

from saas.application.dtos import IntakeReview, IntakeReviewRequest
from saas.application.ports import BundleCatalogPort, IntakeReaderPort
from saas.domain.intake import BusinessIntake, InvalidIntakeError, suggest_bundles

INTAKE_DECISIONS = ('이번 납품에서 제외', '고객 전용 모듈로 맞춤 개발', '이후 단계에서 제공')


@dataclass(frozen=True)
class IntakeValidation:
    intake: BusinessIntake | None
    errors: tuple[str, ...] = ()


class ValidateIntake:
    def __init__(self, reader: IntakeReaderPort):
        self._reader = reader

    def execute(self, path: Path) -> IntakeValidation:
        try:
            return IntakeValidation(self._reader.read(path))
        except InvalidIntakeError as error:
            return IntakeValidation(None, error.errors)


class ReviewIntake:
    def __init__(self, parse, bundles: BundleCatalogPort):
        self._parse, self._bundles = parse, bundles

    def execute(self, request: IntakeReviewRequest) -> IntakeReview:
        try:
            intake = self._parse(request.text.encode('utf-8'))
        except InvalidIntakeError as error:
            return IntakeReview(errors=error.errors)
        suggestion = suggest_bundles(intake, self._bundles.load())
        errors = []
        for index, task in enumerate(suggestion.unmatched_tasks):
            choice, reason = request.decisions.get(index, ('', ''))
            if choice not in INTAKE_DECISIONS or not reason.strip():
                errors.append(f'‘{task}’에 대응하는 묶음이 없습니다. 처리 방법과 이유를 적어 주세요.')
        return IntakeReview(intake, suggestion, tuple(errors))
