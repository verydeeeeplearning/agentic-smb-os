"""Use case: pass one tenant's model request to the provider, inside that tenant's monthly budget.

Order of work: identify the tenant, check the request, reserve the worst-case cost in the ledger, call the provider, then
replace the reservation with the real cost. The reservation is made before the call and by one atomic ledger step per
tenant, so many calls at the same moment cannot take more than the budget. When the real cost is not known, the
reservation stays: it is better to refuse a call by mistake than to pay for one nobody counted."""

import json
import logging
from collections.abc import Mapping
from typing import Any

from saas.application.dtos import ProviderReply, RelayRequest, RelayResult
from saas.application.errors import (GatewayAccountInactiveError, GatewayAuthenticationError, InvalidModelRequestError,
                                     ModelBudgetExceededError, ModelNotPricedError)
from saas.application.ports import ClockPort, GatewayAccountPort, IdGeneratorPort, ModelProviderPort, UsageLedgerPort
from saas.domain.model_usage import CallRecord, CallStatus, ModelPrice, fail_call, open_call, settle_call, usage_period

_logger = logging.getLogger(__name__)

DEFAULT_MAX_OUTPUT_TOKENS = 4096
MAX_OUTPUT_TOKENS_LIMIT = 16384
_NOT_TEXT = ('input_image', 'input_file', 'input_audio')  # their token cost is not bounded by their size in bytes
_BAD_GATEWAY = {'error': {'message': 'the model provider could not answer this request', 'type': 'bad_gateway'}}


def request_size_bytes(payload: Mapping[str, Any]) -> int:
    """Size of the request as the provider receives it. The reservation assumes every byte could be one token."""
    return len(json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8'))


def _contains_non_text(value: Any) -> bool:
    if isinstance(value, Mapping):
        kind = value.get('type')
        return (isinstance(kind, str) and kind.startswith(_NOT_TEXT)) or any(_contains_non_text(item) for item in value.values())
    if isinstance(value, (list, tuple)):
        return any(_contains_non_text(item) for item in value)
    return False


def _token_count(value: Any) -> int | None:
    return value if type(value) is int and value >= 0 else None


class RelayModelCall:
    def __init__(self, accounts: GatewayAccountPort, ledger: UsageLedgerPort, provider: ModelProviderPort, clock: ClockPort,
                 ids: IdGeneratorPort, prices: Mapping[str, ModelPrice], *,
                 default_max_output_tokens: int = DEFAULT_MAX_OUTPUT_TOKENS, max_output_tokens_limit: int = MAX_OUTPUT_TOKENS_LIMIT):
        self._accounts, self._ledger, self._provider, self._clock, self._ids = accounts, ledger, provider, clock, ids
        self._prices, self._default_cap, self._cap_limit = prices, default_max_output_tokens, max_output_tokens_limit

    def execute(self, request: RelayRequest) -> RelayResult:
        account = self._accounts.find_by_token(request.token)
        if account is None:
            raise GatewayAuthenticationError('unknown gateway token')
        if not account.active:
            raise GatewayAccountInactiveError(f'tenant {account.tenant_id} is out of service')
        payload, price = self._checked(request.payload)
        reserve = price.reserve(request_size_bytes(payload), payload['max_output_tokens'])
        now, call_id = self._clock.now(), self._ids.new_id()
        record = self._ledger.record_call(account.tenant_id, usage_period(now), lambda usage: open_call(
            usage, limit=account.limit_for(account.purpose), call_id=call_id, tenant_id=account.tenant_id, model=payload['model'],
            reserve=reserve, now=now, purpose=account.purpose), purpose=account.purpose)
        if record.status is CallStatus.REJECTED:
            _logger.warning('model call of tenant %s refused: %s monthly budget reached', account.tenant_id, account.purpose.value)
            raise ModelBudgetExceededError(f'the monthly model budget of tenant {account.tenant_id} is used up')
        try:
            reply = self._provider.respond(payload)
        except BaseException as error:
            self._keep_reservation(call_id, error)
            raise
        return self._finish(record, price, reply)

    def _checked(self, payload: Any) -> tuple[dict[str, Any], ModelPrice]:
        if not isinstance(payload, Mapping):
            raise InvalidModelRequestError('the request body must be a JSON object')
        model = payload.get('model')
        if not isinstance(model, str) or not model:
            raise InvalidModelRequestError('the request names no model')
        price = self._prices.get(model)
        if price is None:
            raise ModelNotPricedError(f'model {model} has no price')
        if payload.get('stream'):
            raise InvalidModelRequestError('streaming is not supported')
        tools = payload.get('tools') or ()
        if not isinstance(tools, (list, tuple)) or any(not (isinstance(tool, Mapping) and tool.get('type') == 'function') for tool in tools):
            raise InvalidModelRequestError('only function tools are allowed: other tools are billed per use, not per token')
        if _contains_non_text(payload):
            raise InvalidModelRequestError('only text input is allowed')
        cap = payload.get('max_output_tokens')
        if cap is None:
            cap = self._default_cap
        if type(cap) is not int or not 1 <= cap <= self._cap_limit:
            raise InvalidModelRequestError(f'max_output_tokens must be a whole number from 1 to {self._cap_limit}')
        return {**payload, 'max_output_tokens': cap}, price

    def _keep_reservation(self, call_id: str, error: BaseException) -> None:
        try:
            self._ledger.change_call(call_id, fail_call)
        except Exception as ledger_error:  # the original error matters more; keep this one as a note
            error.add_note(f'could not mark call {call_id} unknown: {ledger_error}')

    def _finish(self, record: CallRecord, price: ModelPrice, reply: ProviderReply) -> RelayResult:
        status = reply.status
        if 200 <= status < 300:
            tokens = self._usage_of(reply.body)
            if tokens is None:
                self._ledger.change_call(record.call_id, fail_call)
                _logger.error('call %s: the provider answered without usable usage; the reservation stays', record.call_id)
            else:
                self._settle(record, price.cost(*tokens), tokens, reply.body.get('id'))
            return RelayResult(status, reply.body)
        if 400 <= status < 500:  # the provider refused the request, so nothing was charged
            self._settle(record, 0, (0, 0), None)
            if status in (401, 403):  # the gateway's own credentials: the text may quote the key, so the tenant never sees it
                _logger.error('call %s: the provider refused the gateway credentials (HTTP %d)', record.call_id, status)
                return RelayResult(502, _BAD_GATEWAY)
            return RelayResult(status, reply.body)
        self._ledger.change_call(record.call_id, fail_call)
        _logger.error('call %s: the provider failed with HTTP %d; the reservation stays', record.call_id, status)
        return RelayResult(502, _BAD_GATEWAY)

    @staticmethod
    def _usage_of(body: Mapping[str, Any]) -> tuple[int, int] | None:
        usage = body.get('usage')
        if not isinstance(usage, Mapping):
            return None
        input_tokens, output_tokens = _token_count(usage.get('input_tokens')), _token_count(usage.get('output_tokens'))
        return None if input_tokens is None or output_tokens is None else (input_tokens, output_tokens)

    def _settle(self, record: CallRecord, cost: int, tokens: tuple[int, int], response_id: Any) -> None:
        self._ledger.change_call(record.call_id, lambda held: settle_call(
            held, actual_micro_usd=cost, input_tokens=tokens[0], output_tokens=tokens[1],
            response_id=response_id if isinstance(response_id, str) else None))
