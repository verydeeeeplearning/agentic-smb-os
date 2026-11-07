"""Apply two validated synthetic proposals from overlapping database snapshots."""

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--first', required=True)
    parser.add_argument('--second', required=True)
    args = parser.parse_args()
    from odoo import SUPERUSER_ID, api
    from odoo.http.retrying import retrying
    from odoo.modules.registry import Registry
    from odoo.tools import config
    config.parse_config(['-c', str(ROOT / '.local/smb-os/odoo.conf'), '-d', 'smb_os_dev', '--no-http'], setup_logging=True)
    registry = Registry('smb_os_dev')
    with registry.cursor() as first_cr, registry.cursor() as second_cr:
        first_cr.execute('SHOW data_directory')
        if Path(first_cr.fetchone()[0]).resolve() != (ROOT / '.local/smb-os/pgdata').resolve():
            raise SystemExit('Not the isolated cluster')
        first_root, second_root = api.Environment(first_cr, SUPERUSER_ID, {}), api.Environment(second_cr, SUPERUSER_ID, {})
        first_env = first_root['smb.workflow.patch'].with_user(first_root.ref('base.user_admin')).env
        second_env = second_root['smb.workflow.patch'].with_user(second_root.ref('base.user_admin')).env
        first_request = first_env['smb.authoring.request'].search([('public_id', '=', args.first)], limit=1)._scope()
        second_request = second_env['smb.authoring.request'].search([('public_id', '=', args.second)], limit=1)._scope()
        first, second = first_request.patch_ids, second_request.patch_ids
        assert first.status == second.status == 'validated'
        assert first_request.definition_id.id == second_request.definition_id.id
        assert first_request.base_revision_id.public_id == second_request.base_revision_id.public_id
        assert first_request.definition_id.current_revision_id.public_id == first_request.base_revision_id.public_id
        assert second_request.definition_id.current_revision_id.public_id == second_request.base_revision_id.public_id
        first.action_apply()
        applied_ref = first.applied_revision_id.public_id
        # These cursors are opened here to establish a real overlapping RR snapshot.
        first_cr.commit()
        attempts = []

        def competing_application():
            attempts.append(1)
            second.action_apply()
            return second.status

        outcome = retrying(competing_application, second_env, close_on_commit=False)
        assert outcome == 'conflict' and len(attempts) == 2
        assert not second.applied_revision_id
        head = second_request.definition_id.current_revision_id
        assert head.public_id == applied_ref and head.revision == 2
        result = {'passed': True, 'first_request_ref': args.first, 'second_request_ref': args.second,
            'first_patch_ref': first.public_id, 'second_patch_ref': second.public_id,
            'first_status': 'applied', 'second_status': outcome, 'serialization_attempts': len(attempts),
            'head_ref': head.public_id, 'head_revision': head.revision, 'head_hash': head.definition_hash,
            'two_overlapping_repeatable_read_snapshots': True, 'lost_update': False, 'second_proposal_preserved': True}
    path = ROOT / '.local/smb-os/i4a/concurrency.json'
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
