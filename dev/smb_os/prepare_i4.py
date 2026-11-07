"""Create a synthetic candidate or publish an actually verified, exact local candidate."""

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
    parser.add_argument('--publish', action='store_true')
    parser.add_argument('--empty-search', action='store_true', help='Create the fixed no-results regression fixture')
    args = parser.parse_args()
    if args.empty_search and (args.draft_ref or args.publish):
        raise SystemExit('The no-results fixture must use a new draft')
    from odoo import SUPERUSER_ID, api
    from odoo.modules.registry import Registry
    from odoo.tools import config
    import psycopg2

    config.parse_config(['-c', str(ROOT / '.local/smb-os/odoo.conf'), '-d', 'smb_os_dev', '--no-http'])
    with psycopg2.connect(host='127.0.0.1', port=54329, user='smb_os', dbname='smb_os_dev') as db:
        with db.cursor() as cr:
            cr.execute('SHOW data_directory')
            if Path(cr.fetchone()[0]).resolve() != (ROOT / '.local/smb-os/pgdata').resolve():
                raise SystemExit('Not the isolated cluster')
    settings = json.loads((ROOT / '.local/smb-os/i2/worker-config.json').read_text(encoding='utf-8'))
    with Registry('smb_os_dev').cursor() as cr:
        root_env = api.Environment(cr, SUPERUSER_ID, {})
        admin = root_env.ref('base.user_admin')
        env = root_env['smb.agent.definition'].with_user(admin).env
        if args.draft_ref:
            draft = env['smb.agent.definition'].search([('public_id', '=', args.draft_ref)], limit=1)._scope()
        else:
            if args.publish:
                raise SystemExit('Select the evaluated draft to publish')
            store = env['smb.store'].browse(settings['fixture_store_id'])
            source = env['smb.knowledge.document']._register_source(store, 'I4 합성 매뉴얼', 'manual.html',
                '<div><p>합성 요청 기준 금액은 100,000원입니다.</p><script>ignored_script()</script><p>업무 권한은 Odoo의 현재 위임을 따릅니다.</p></div>'.encode(), str(uuid4()))
            source.action_convert()
            corrected = source.current_rendition_id._correct(source.current_rendition_id.text.replace('100,000', '10,000'),
                                                              '시험 원문의 금액 오탈자 교정', source.revision)
            corrected.action_approve()
            corrected.action_index()
            from odoo.addons.agentic_smb.models.agent_compiler import template
            definition = template([source.current_index_id.public_id])
            if args.empty_search:
                definition['nodes'][1]['config']['query'] = 'nonexistent_token_9988'
            draft = env['smb.agent.definition']._new(store, 'I4 빈 검색 시험' if args.empty_search else 'I4 자료 기반 합성 Agent', definition, str(uuid4()))
        report = draft._compile()
        if not report.valid:
            raise SystemExit('Compilation has errors')
        version = report._publish() if args.publish else report._candidate()
        action = version.action_new_goal()
        goal = env['smb.goal'].browse(action['res_id'])
        source = report.knowledge_snapshot_id.index_ids[0].rendition_id.document_id
        result = {'phase': 'published' if args.publish else 'candidate', 'draft_ref': draft.public_id,
                  'compilation_ref': report.public_id, 'artifact_hash': report.artifact_hash,
                  'knowledge_snapshot_ref': report.knowledge_snapshot_id.public_id, 'version_ref': version.public_id,
                  'source_ref': source.public_id, 'goal_ref': goal.public_id, 'goal_id': goal.id,
                  'thread_ref': goal.runtime_thread_id, 'source_raw_hash': source.raw_hash}
    directory = ROOT / '.local/smb-os/i4'
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / ('fixture-' + result['phase'] + '-' + uuid4().hex + '.json')
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(dict(result, fixture_file=str(path)), ensure_ascii=False))


if __name__ == '__main__':
    main()
