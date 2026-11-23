from saas.application.ports import UsageLedgerPort
from saas.domain.model_usage import Purpose


class ConfirmModelResponses:
    def __init__(self, ledger: UsageLedgerPort):
        self._ledger = ledger

    def execute(self, tenant_id: str, response_ids: tuple[str, ...], *, purpose: Purpose) -> tuple[str, ...]:
        """Return the IDs missing from this tenant's settled calls for the requested purpose."""
        if (not isinstance(response_ids, tuple) or not 1 <= len(response_ids) <= 128
                or any(not isinstance(ref, str) or not 1 <= len(ref) <= 200 for ref in response_ids)):
            raise ValueError('invalid model response references')
        refs = tuple(dict.fromkeys(response_ids))
        settled = self._ledger.settled_responses(tenant_id, refs, purpose=purpose)
        return tuple(ref for ref in refs if ref not in settled)
