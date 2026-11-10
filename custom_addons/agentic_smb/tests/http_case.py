"""HttpCase base for the HTTP tests of agentic_smb and the addons built on it.

A request that Odoo rejects before reading its body can lose its response to a TCP reset on Windows
(see reset_retry.py). `url_open` repeats such a request and writes a warning each time so the number of
retries stays visible in the test log.

Why 8 retries: `requests` sends the headers and the body in two separate packets. When Odoo rejects the
request after the headers and closes the socket, the late body packet triggers the reset. Measured on this
machine (200 requests each): 37% of requests rejected for a wrong Bearer key were reset, 33% to 50% of
JSON bodies rejected for a missing CSRF token, 86% of 200 KB bodies, and 0% when headers and body were
sent in one packet. A reset is independent for each attempt, so 9 attempts leave about 0.2% for a
50% request."""

import logging

from odoo.tests import HttpCase

from .reset_retry import call_with_reset_retry

_logger = logging.getLogger(__name__)


class SmbHttpCase(HttpCase):
    RESET_RETRIES = 8

    def url_open(self, url, *args, **kwargs):
        def report(attempt, error):
            _logger.warning('HTTP reset retried (%s) for %s: %s', attempt, url, type(error).__name__)
        return call_with_reset_retry(lambda: super(SmbHttpCase, self).url_open(url, *args, **kwargs),
                                     retries=self.RESET_RETRIES, on_retry=report)
