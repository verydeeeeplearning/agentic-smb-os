"""Stable checkpoint type for a replenishment decision."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, create_model


class ReplenishmentDecision(BaseModel):
    model_config = ConfigDict(extra='forbid')
    task_ref: str
    facts_hash: str = Field(pattern=r'^[a-f0-9]{64}$')
    action: Literal['order', 'receive', 'wait', 'complete', 'fail']
    quantity: str = Field(pattern=r'^(0|[1-9][0-9]{0,5})$')
    arrival_ref: str | None
    summary: str = Field(min_length=1, max_length=1000)
    evidence_refs: list[str] = Field(min_length=2, max_length=2)


# A customer store has no `receive` action: its employees process the receipts in Odoo. The type keeps the name of the
# decision, because the server finds the proposal by the name of the tool call.
CustomerReplenishmentDecision = create_model(
    'ReplenishmentDecision', __base__=ReplenishmentDecision, __module__=__name__,
    action=(Literal['order', 'wait', 'complete', 'fail'], ...))


def decision_type(mode):
    """The decision type a mode may propose."""
    return CustomerReplenishmentDecision if mode == 'customer_erp' else ReplenishmentDecision
