"""Use case: check the folder of a module made for one customer against the rules for customer modules.

The check reads the folder and the modules of the deployment and changes nothing. A module that breaks a rule is reported
with every rule it breaks, so one pass shows all the work that is left. A module that meets the rules can still change the
process it runs in; the report lists those effects apart, because they matter for a shared cell and not for a cell of its own."""

from pathlib import Path

from saas.application.dtos import CheckCustomModuleRequest, CustomModuleReport, ViolationView
from saas.application.ports import CustomModuleReaderPort, ManifestReaderPort
from saas.domain.custom_module import check_custom_module, shared_cell_findings
from saas.domain.tenant import check_tenant_id


class CheckCustomModule:
    def __init__(self, reader: CustomModuleReaderPort, manifests: ManifestReaderPort):
        self._reader, self._manifests = reader, manifests

    def execute(self, request: CheckCustomModuleRequest) -> CustomModuleReport:
        check_tenant_id(request.tenant_id)
        facts = self._reader.read(Path(request.path))
        violations = check_custom_module(request.tenant_id, facts, self._manifests.read_all())
        findings = shared_cell_findings(facts)
        return CustomModuleReport(
            tenant_id=request.tenant_id, module=facts.name, passed=not violations,
            violations=tuple(ViolationView(violation.rule, violation.detail) for violation in violations),
            shared_cell_ready=not violations and not findings,
            shared_cell_findings=tuple(ViolationView(finding.rule, finding.detail) for finding in findings))
