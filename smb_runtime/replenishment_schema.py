"""Stable checkpoint type for a replenishment decision."""

import sys
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, create_model

from .platform_contract import QUANTITY_PATTERN, protocol

_CHECKPOINT_MODULE = 'replenishment_schema'
# Keep existing checkpoint records readable across worker versions.
sys.modules[_CHECKPOINT_MODULE] = sys.modules[__name__]


class ReplenishmentChoice(BaseModel):
    model_config = ConfigDict(extra='forbid')
    action: Literal['order', 'receive', 'wait', 'complete', 'fail']
    quantity: str = Field(pattern=QUANTITY_PATTERN)
    arrival_ref: str | None
    summary: str = Field(min_length=1, max_length=1000)


class ReplenishmentDecision(ReplenishmentChoice):
    task_ref: str
    facts_hash: str = Field(pattern=r'^[a-f0-9]{64}$')
    evidence_refs: list[str] = Field(min_length=2, max_length=2)

class ReplenishmentQuestion(BaseModel):
    """Ask the owner for an essential missing fact. Never ask for approval or secrets."""
    model_config = ConfigDict(extra='forbid')
    question: str = Field(min_length=1, max_length=600)


ReplenishmentChoice.__module__ = ReplenishmentDecision.__module__ = ReplenishmentQuestion.__module__ = _CHECKPOINT_MODULE


# A customer store has no `receive` action: its employees process the receipts in Odoo. The type keeps the name of the
# decision, because the server finds the proposal by the name of the tool call.
CustomerReplenishmentDecision = create_model(
    'ReplenishmentDecision', __base__=ReplenishmentDecision, __module__=_CHECKPOINT_MODULE,
    action=(Literal['order', 'wait', 'complete', 'fail'], ...))
CustomerReplenishmentChoice = create_model(
    'ReplenishmentChoice', __base__=ReplenishmentChoice, __module__=_CHECKPOINT_MODULE,
    action=(Literal['order', 'wait', 'complete', 'fail'], ...))


def decision_type(mode, version=protocol.LEGACY):
    """The decision type a mode may propose."""
    if version == protocol.CURRENT:
        return CustomerReplenishmentChoice if mode == 'customer_erp' else ReplenishmentChoice
    return CustomerReplenishmentDecision if mode == 'customer_erp' else ReplenishmentDecision


def recorded_choice(run):
    """The tool name and submitted payload recorded before the server attached context."""
    mode = (run.get('facts') or {}).get('policy', {}).get('mode', 'virtual_erp')
    version = run.get('decision_protocol', protocol.LEGACY)
    schema = decision_type(mode, version)
    result = run['result']
    return schema.__name__, protocol.model_part(result, schema.model_fields) if version == protocol.CURRENT else result
