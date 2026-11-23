from saas.application.dtos import ModuleVersionsReport, ModuleVersionsRequest
from saas.application.ports import CodeChangePort
from saas.domain.module_version import version_violations


class CheckModuleVersions:
    def __init__(self, changes: CodeChangePort):
        self._changes = changes

    def execute(self, request: ModuleVersionsRequest) -> ModuleVersionsReport:
        base, head, changes = self._changes.read(request.base, request.head)
        violations = version_violations(changes)
        return ModuleVersionsReport(base, head, len(changes), not violations, violations)
