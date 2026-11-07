"""Stable checkpoint type for a virtual replenishment decision."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ReplenishmentDecision(BaseModel):
    model_config = ConfigDict(extra='forbid')
    task_ref: str
    facts_hash: str = Field(pattern=r'^[a-f0-9]{64}$')
    action: Literal['order', 'receive', 'wait', 'complete', 'fail']
    quantity: str = Field(pattern=r'^(0|[1-9][0-9]{0,5})$')
    arrival_ref: str | None
    summary: str = Field(min_length=1, max_length=1000)
    evidence_refs: list[str] = Field(min_length=2, max_length=2)
