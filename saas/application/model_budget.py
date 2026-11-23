"""Use cases: change a tenant's monthly model budget, and report what it has used this month."""

import logging

from saas.application.dtos import BuildUsageView, ChangeModelBudgetRequest, ModelUsageRequest, ModelUsageView
from saas.application.errors import GatewayAccountNotFoundError
from saas.application.ports import ClockPort, GatewayAccountPort, TenantRegistryPort, UsageLedgerPort
from saas.application.tenant_support import load_tenant
from saas.domain.gateway_account import GatewayAccount
from saas.domain.model_usage import PeriodUsage, Purpose, usage_period, valid_budget, valid_period

_logger = logging.getLogger(__name__)


def _account_of(accounts: GatewayAccountPort, tenant_id: str) -> GatewayAccount:
    account = accounts.find_by_tenant(tenant_id)
    if account is None:
        raise GatewayAccountNotFoundError(tenant_id)
    return account


def build_usage_view(usage: PeriodUsage, account: GatewayAccount | None) -> BuildUsageView:
    limits = account.build_limits if account else None
    return BuildUsageView(limits.allowance_micro_usd if limits else None, limits.cap_micro_usd if limits else None,
                          usage.settled_micro_usd, usage.held_micro_usd, usage.rejected_calls, usage.calls,
                          max(0, usage.settled_micro_usd - limits.allowance_micro_usd) if limits else None)


class ChangeModelBudget:
    def __init__(self, registry: TenantRegistryPort, accounts: GatewayAccountPort):
        self._registry, self._accounts = registry, accounts

    def execute(self, request: ChangeModelBudgetRequest) -> GatewayAccount:
        limit = valid_budget(request.monthly_limit_micro_usd)
        tenant = load_tenant(self._registry, request.tenant_id)
        _account_of(self._accounts, tenant.tenant_id)
        self._accounts.set_limit(tenant.tenant_id, limit)
        _logger.info('model budget of tenant %s is now %d micro USD per month', tenant.tenant_id, limit)
        return _account_of(self._accounts, tenant.tenant_id)


class ReportModelUsage:
    def __init__(self, registry: TenantRegistryPort, accounts: GatewayAccountPort, ledger: UsageLedgerPort, clock: ClockPort):
        self._registry, self._accounts, self._ledger, self._clock = registry, accounts, ledger, clock

    def execute(self, request: ModelUsageRequest) -> ModelUsageView:
        tenant = load_tenant(self._registry, request.tenant_id)
        period = valid_period(request.period) if request.period is not None else usage_period(self._clock.now())
        account = _account_of(self._accounts, tenant.tenant_id)
        usage = self._ledger.usage(tenant.tenant_id, period)
        build = self._ledger.usage(tenant.tenant_id, period, purpose=Purpose.BUILD)
        return ModelUsageView(tenant_id=tenant.tenant_id, period=period, monthly_limit_micro_usd=account.monthly_limit_micro_usd,
                              used_micro_usd=usage.settled_micro_usd, held_micro_usd=usage.held_micro_usd,
                              rejected_calls=usage.rejected_calls, calls=usage.calls, build=build_usage_view(build, account))
