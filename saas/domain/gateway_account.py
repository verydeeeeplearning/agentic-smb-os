"""The standing of one tenant at the model gateway."""

from dataclasses import dataclass

from saas.domain.errors import InvalidModelBudgetError
from saas.domain.model_usage import Purpose, valid_budget

BUILD_TOKEN_NAME = 'build_gateway_token'
_MICRO_USD_PER_USD = 10**6


@dataclass(frozen=True)
class BuildLimits:
    allowance_micro_usd: int = _MICRO_USD_PER_USD
    cap_micro_usd: int = 2 * _MICRO_USD_PER_USD

    def __post_init__(self):
        valid_budget(self.allowance_micro_usd)
        valid_budget(self.cap_micro_usd)
        if self.allowance_micro_usd > self.cap_micro_usd or self.cap_micro_usd > 2**63 - 1:
            raise InvalidModelBudgetError('the build allowance must fit inside the build safety limit (whole micro USD)')

    @classmethod
    def from_values(cls, allowance, cap):
        default = cls()
        return cls(default.allowance_micro_usd if allowance is None else allowance,
                   default.cap_micro_usd if cap is None else cap)


@dataclass(frozen=True)
class GatewayAccount:
    tenant_id: str
    active: bool
    monthly_limit_micro_usd: int
    build_limits: BuildLimits = BuildLimits()
    build_enabled: bool = False
    purpose: Purpose = Purpose.OPERATIONS

    def limit_for(self, purpose: Purpose) -> int:
        return self.build_limits.cap_micro_usd if purpose is Purpose.BUILD else self.monthly_limit_micro_usd
