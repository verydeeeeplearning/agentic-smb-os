"""The standing of one tenant at the model gateway."""

from dataclasses import dataclass


@dataclass(frozen=True)
class GatewayAccount:
    tenant_id: str
    active: bool
    monthly_limit_micro_usd: int
