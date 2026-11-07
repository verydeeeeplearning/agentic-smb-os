"""Stable checkpoint types for one virtual shared-budget portfolio decision."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class PortfolioLine(BaseModel):
    model_config = ConfigDict(extra='forbid')
    line_ref: str
    action: Literal['order', 'hold', 'replan']
    quantity: str = Field(pattern=r'^(0|[1-9][0-9]{0,5})$')
    supplier_id: int | None
    priority: int | None = Field(ge=1, le=20)
    hold_reason: Literal['budget_limited', 'no_available_supplier', 'line_cap_exceeded', 'task_limit',
                         'owner_review', 'replan_limit'] | None


class PortfolioDecision(BaseModel):
    model_config = ConfigDict(extra='forbid')
    monitor_ref: str
    facts_hash: str = Field(pattern=r'^[a-f0-9]{64}$')
    lines: list[PortfolioLine] = Field(min_length=1, max_length=6)
    summary: str = Field(min_length=1, max_length=1000)
    evidence_refs: list[str] = Field(min_length=1, max_length=1)
