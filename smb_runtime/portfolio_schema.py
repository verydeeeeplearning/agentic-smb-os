"""Stable checkpoint types for one virtual shared-budget portfolio decision."""

import sys
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .platform_contract import QUANTITY_PATTERN

_CHECKPOINT_MODULE = 'portfolio_schema'
# Keep existing checkpoint records readable across worker versions.
sys.modules[_CHECKPOINT_MODULE] = sys.modules[__name__]


class PortfolioLine(BaseModel):
    model_config = ConfigDict(extra='forbid')
    line_ref: str
    action: Literal['order', 'hold', 'replan']
    quantity: str = Field(pattern=QUANTITY_PATTERN)
    supplier_id: int | None
    priority: int | None = Field(ge=1, le=20)
    hold_reason: Literal['budget_limited', 'no_available_supplier', 'line_cap_exceeded', 'task_limit',
                         'owner_review', 'replan_limit'] | None


class PortfolioChoice(BaseModel):
    model_config = ConfigDict(extra='forbid')
    lines: list[PortfolioLine] = Field(min_length=1, max_length=6)
    summary: str = Field(min_length=1, max_length=1000)


class PortfolioDecision(PortfolioChoice):
    monitor_ref: str
    facts_hash: str = Field(pattern=r'^[a-f0-9]{64}$')
    evidence_refs: list[str] = Field(min_length=1, max_length=1)


for checkpoint_type in (PortfolioLine, PortfolioChoice, PortfolioDecision):
    checkpoint_type.__module__ = _CHECKPOINT_MODULE
