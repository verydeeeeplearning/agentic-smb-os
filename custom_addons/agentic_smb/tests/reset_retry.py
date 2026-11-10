"""Retry rule for HTTP tests that lose a response to a TCP reset. Standard library only.

Odoo rejects some requests (for example a JSON body sent to a CSRF-protected http route) before it reads the
body and then closes the socket. Windows turns that close into a reset, and the client can lose the response.
The rejection itself is deterministic, so repeating the request is safe for tests that expect a rejection.
This module is not a test: it is imported by `http_case.py` and checked by `dev/smb_os/test_http_reset_retry.py`."""

WINDOWS_RESET_CODE = '10054'


def _linked_errors(error):
    """The error and everything it wraps: cause, context and exceptions passed as arguments."""
    seen, pending = set(), [error]
    while pending:
        current = pending.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        yield current
        pending.extend(item for item in (current.__cause__, current.__context__) if item is not None)
        pending.extend(arg for arg in getattr(current, 'args', ()) if isinstance(arg, BaseException))


def is_connection_reset(error):
    for item in _linked_errors(error):
        if isinstance(item, ConnectionResetError) or WINDOWS_RESET_CODE in str(item):
            return True
    return False


def call_with_reset_retry(call, *, retries=2, on_retry=None):
    """Run `call()`; when it fails with a connection reset, run it again up to `retries` more times.

    Other errors are raised at once. When the retries run out, the last reset is raised."""
    if retries < 0:
        raise ValueError('retries must not be negative')
    for attempt in range(retries + 1):
        try:
            return call()
        except Exception as error:
            if attempt == retries or not is_connection_reset(error):
                raise
            if on_retry is not None:
                on_retry(attempt + 1, error)
