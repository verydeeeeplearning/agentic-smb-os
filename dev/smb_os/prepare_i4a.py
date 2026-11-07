"""Create a local synthetic authoring draft or a scoped request through normal services."""

import argparse
import json
from pathlib import Path
import sys
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--draft-ref')
    parser.add_argument('--mode', choices=['suggest_only', 'apply_within_scope'], default='suggest_only')
    args = parser.parse_args()
    from odoo import SUPERUSER_ID, api
    from odoo.modules.registry import Registry
    from odoo.tools import config
    config.parse_config(['-c', str(ROOT / '.local/smb-os/odoo.conf'), '-d', 'smb_os_dev', '--no-http'], setup_logging=True)
    with Registry('smb_os_dev').cursor() as cr:
        cr.execute('SHOW data_directory')
        if Path(cr.fetchone()[0]).resolve() != (ROOT / '.local/smb-os/pgdata').resolve():
            raise SystemExit('Not the isolated cluster')
        root_env = api.Environment(cr, SUPERUSER_ID, {})
        env = root_env['smb.agent.definition'].with_user(root_env.ref('base.user_admin')).env
        if args.draft_ref:
            draft = env['smb.agent.definition'].search([('public_id', '=', args.draft_ref)], limit=1)._scope()
            request = env['smb.authoring.request']._new(draft, '지식 검색 단계의 결과 수를 2로 바꿔 주세요. 다른 설정은 유지해 주세요.',
                ['manual'], args.mode, str(uuid4()))
        else:
            version = env['smb.agent.version'].search([('public_id', '=', 'ceeb5c58-4499-4683-aa81-2f19e44e188b')], limit=1)._validate_asset()
            draft = env['smb.agent.definition']._new(version.store_id, 'I4a 자연어 제작 검증', version.definition['definition'], str(uuid4()))
            request = None
        result = {'draft_ref': draft.public_id, 'draft_id': draft.id, 'revision': draft.revision,
                  'base_hash': draft.current_revision_id.definition_hash, 'request_ref': request.public_id if request else None,
                  'request_id': request.id if request else None}
    directory = ROOT / '.local/smb-os/i4a'
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / ('fixture-' + uuid4().hex + '.json')
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(dict(result, file=path.relative_to(ROOT).as_posix()), ensure_ascii=False))


if __name__ == '__main__':
    main()
