"""Which adapter reads which provider.

A worker builds the adapter of a connection from the provider the connection names. A new provider adds its adapter
module and one entry in each of ``BUILDERS``, ``CREDENTIAL_FIELDS`` and ``ADAPTER_TYPES`` (the last is read by the tests
only); the collection worker and the Odoo sales module stay as they are. The provider
also needs its registry entry on the server (``providers/<id>.json`` in an Odoo module), or the server refuses its data.

``credentials`` are the fields ``CREDENTIAL_FIELDS`` names for the provider, never more and never fewer. ``mock`` holds
what only a controlled copy of the provider needs: the port of the local mock server, or the feed object.
"""

from sample_pos import SampleFeed, SamplePosAdapter
from toss_place import TossPlaceClient

MOCK_HOST = 'http://127.0.0.1:%d'


def _toss_place(mode, merchant_ref, credentials, raw_directory, mock, options):
    if mode == 'mock_contract':
        port = (mock or {}).get('port')
        if type(port) is not int:
            raise ValueError('mock_port_required')
        options = dict(options, base_url=MOCK_HOST % port, allowed_mock_ports=(port,))
    return TossPlaceClient(credentials['access_key'], credentials['secret_key'], merchant_ref, mode=mode, raw_directory=raw_directory, **options)


def _sample_pos(mode, merchant_ref, credentials, raw_directory, mock, options):
    mock = mock or {}
    feed = mock.get('feed')
    if feed is None and mock.get('fixture'):
        feed = SampleFeed.from_file(mock['fixture'], token=mock.get('token', credentials['token']))
    if feed is None:
        raise ValueError('sample_feed_required')
    return SamplePosAdapter(feed, credentials['token'], merchant_ref, mode=mode)


BUILDERS = {'toss_place': _toss_place, 'sample_pos': _sample_pos}
ADAPTER_TYPES = {'toss_place': TossPlaceClient, 'sample_pos': SamplePosAdapter}
CREDENTIAL_FIELDS = {'toss_place': ('access_key', 'secret_key'), 'sample_pos': ('token',)}


def build(provider, *, mode, merchant_ref, credentials, raw_directory, mock=None, **options):
    """The adapter of one connection. Raises ValueError when the provider has no adapter or the credentials do not fit."""
    if provider not in BUILDERS:
        raise ValueError('provider_adapter_missing')
    if not isinstance(credentials, dict) or set(credentials) != set(CREDENTIAL_FIELDS[provider]):
        raise ValueError('provider_credentials_required')
    return BUILDERS[provider](mode, merchant_ref, credentials, raw_directory, mock, options)
