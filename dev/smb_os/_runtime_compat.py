"""Entry points kept for existing Store OS development commands."""

from importlib import import_module
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]


def _install_sample_pos():
    from smb_runtime import pos_adapters
    if 'sample_pos' in pos_adapters.BUILDERS:
        return
    if __package__:
        from .sample_pos import SampleFeed, SamplePosAdapter
    else:
        from sample_pos import SampleFeed, SamplePosAdapter

    def build(mode, merchant_ref, credentials, raw_directory, mock, options):
        mock = mock or {}
        feed = mock.get('feed')
        if feed is None and mock.get('fixture'):
            feed = SampleFeed.from_file(mock['fixture'], token=mock.get('token', credentials['token']))
        if feed is None:
            raise ValueError('sample_feed_required')
        return SamplePosAdapter(feed, credentials['token'], merchant_ref, mode=mode)

    pos_adapters.BUILDERS['sample_pos'] = build
    pos_adapters.ADAPTER_TYPES['sample_pos'] = SamplePosAdapter
    pos_adapters.CREDENTIAL_FIELDS['sample_pos'] = ('token',)


def expose(old_name, new_name):
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    module = import_module('smb_runtime.' + new_name)
    if new_name in ('pos_adapters', 'schedule_service'):
        _install_sample_pos()
    if old_name == '__main__' and hasattr(module, 'main'):
        module.main()
    else:
        sys.modules[old_name] = module
