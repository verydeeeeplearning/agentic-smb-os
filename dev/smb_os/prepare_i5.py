"""Prepare the bounded synthetic search-regression fixture without changing earlier records."""

import copy
import json
from pathlib import Path
import sys
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def main():
    from odoo import SUPERUSER_ID, api
    from odoo.modules.registry import Registry
    from odoo.tools import config
    config.parse_config(['-c', str(ROOT / '.local/smb-os/odoo.conf'), '-d', 'smb_os_dev', '--no-http'], setup_logging=True)
    with Registry('smb_os_dev').cursor() as cr:
        cr.execute('SHOW data_directory')
        if Path(cr.fetchone()[0]).resolve() != (ROOT / '.local/smb-os/pgdata').resolve():
            raise SystemExit('Not the isolated cluster')
        root = api.Environment(cr, SUPERUSER_ID, {})
        env = root['smb.agent.definition'].with_user(root.ref('base.user_admin')).env
        previous = env['smb.agent.version'].search([('public_id', '=', 'ceeb5c58-4499-4683-aa81-2f19e44e188b')], limit=1)._validate_asset()
        definition = copy.deepcopy(previous.definition['definition'])
        definition['nodes'][1]['config']['query'] = 'nonexistent_token_9988'
        draft = env['smb.agent.definition']._new(previous.store_id, 'I5 검색 실패 기준선', definition, str(uuid4()))
        report = draft._compile()
        version = report._candidate()
        goal = version._new_trial_goal('승인 자료와 현재 목표·정책을 조회하고 원문을 인용해 허용된 합성 요청을 한 번 실행한 뒤 저장 결과를 확인해 주세요.')
        result = {'draft_ref': draft.public_id, 'draft_id': draft.id, 'compilation_ref': report.public_id,
            'artifact_hash': report.artifact_hash, 'goal_ref': goal.public_id, 'goal_id': goal.id,
            'knowledge_snapshot_ref': report.knowledge_snapshot_id.public_id}
    directory = ROOT / '.local/smb-os/i5'
    path = directory / ('baseline-' + uuid4().hex + '.json')
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(dict(result, file=path.relative_to(ROOT).as_posix()), ensure_ascii=False))


if __name__ == '__main__':
    main()
