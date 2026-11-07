"""Prepare or publish one local synthetic I6 fixture; never applies a release."""

import argparse
import copy
from datetime import datetime, timedelta
import json
from pathlib import Path
import secrets
import sys
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
INSTRUCTION = '승인 자료와 현재 목표·정책을 조회하고 원문을 인용해 허용된 합성 요청을 한 번 실행한 뒤 저장 결과를 확인해 주세요.'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['prepare', 'publish', 'service-account'])
    args = parser.parse_args()
    from odoo import Command, SUPERUSER_ID, api
    from odoo.modules.registry import Registry
    from odoo.tools import config
    config.parse_config(['-c', str(ROOT / '.local/smb-os/odoo.conf'), '-d', 'smb_os_dev', '--no-http'], setup_logging=True)
    directory = ROOT / '.local/smb-os/i6'
    directory.mkdir(parents=True, exist_ok=True)
    fixture_path = directory / 'fixture.json'
    result = json.loads(fixture_path.read_text(encoding='utf-8')) if fixture_path.exists() else {}
    settings = None
    with Registry('smb_os_dev').cursor() as cr:
        from odoo.addons.agentic_smb.models.control_record import now
        cr.execute('SHOW data_directory')
        if Path(cr.fetchone()[0]).resolve() != (ROOT / '.local/smb-os/pgdata').resolve():
            raise SystemExit('Not the isolated cluster')
        root = api.Environment(cr, SUPERUSER_ID, {})
        admin = root.ref('base.user_admin')
        env = root['smb.goal'].with_user(admin).env
        if args.action == 'prepare' and not result:
            old = env['smb.agent.version'].search([('public_id', '=', 'ceeb5c58-4499-4683-aa81-2f19e44e188b')], limit=1)._validate_asset()
            assert old.publication_kind == 'published_asset'
            definition = copy.deepcopy(old.definition['definition'])
            planner = next(n for n in definition['nodes'] if n['kind'] == 'agent')
            planner['config']['instruction'] += ' 완료 전 인용과 저장 결과를 함께 확인합니다.'
            draft = env['smb.agent.definition']._new(old.store_id, 'I6 적용 후보', definition, str(uuid4()))
            report = draft._compile()
            candidate = report._candidate()
            assert candidate.artifact_hash != old.artifact_hash
            evaluation = candidate._new_trial_goal(INSTRUCTION)
            setup = env['smb.agent.deployment']._setup(old.store_id, 'I6 허용 로컬 합성 환경', '50000', str(uuid4()), agent_version=old)
            target = env['smb.agent.deployment'].search([('public_id', '=', setup['deployment_ref'])])
            delegation = env['smb.delegation'].search([('public_id', '=', setup['delegation_ref'])])
            pinned = env['smb.goal']._start(target, delegation, 'i6-before-' + uuid4().hex, '10000', now(env) + timedelta(hours=2), str(uuid4()))
            pinned._configure_agent(INSTRUCTION)
            result = {'store_ref': old.store_id.public_id, 'store_id': old.store_id.id,
                'old_version_ref': old.public_id, 'old_asset_hash': old.artifact_hash,
                'draft_ref': draft.public_id, 'draft_id': draft.id, 'draft_revision_ref': draft.current_revision_id.public_id,
                'compilation_ref': report.public_id, 'candidate_version_ref': candidate.public_id,
                'candidate_asset_hash': candidate.artifact_hash, 'evaluation_goal_ref': evaluation.public_id,
                'target_ref': target.public_id, 'target_id': target.id, 'initial_revision': target.revision,
                'initial_snapshot_ref': target.active_snapshot_id.public_id, 'pinned_goal_ref': pinned.public_id,
                'pinned_thread_ref': pinned.runtime_thread_id}
        elif args.action == 'publish':
            report = env['smb.agent.compilation'].search([('public_id', '=', result['compilation_ref'])], limit=1)
            version = report._publish()
            result.update(published_version_ref=version.public_id, published_version_id=version.id)
        elif args.action == 'service-account':
            path = directory / 'release-config.json'
            if path.exists():
                print(json.dumps({'service_account': 'already_provisioned', 'config': path.relative_to(ROOT).as_posix()}))
                return
            store = env['smb.store'].browse(result['store_id'])
            user = root['res.users'].with_context(no_reset_password=True).create({
                'name': 'I6 local release adapter', 'login': 'i6_release_' + uuid4().hex,
                'password': secrets.token_urlsafe(32), 'company_id': admin.company_id.id,
                'company_ids': [Command.set(admin.company_ids.ids)],
                'group_ids': [Command.set([root.ref('agentic_smb.group_smb_release_executor').id])],
            })
            store.write({'member_ids': [Command.link(user.id)]})
            api_key = root['res.users.apikeys'].with_user(user)._generate('smb_release', 'I6 local synthetic adapter', datetime.now() + timedelta(days=1))
            settings = {'url': 'http://127.0.0.1:8069', 'release_executor_key': api_key,
                'ledger': str(directory / 'release-control.sqlite'), 'allowed_deployment_ref': result['target_ref'],
                'allowed_store_ref': store.public_id, 'allowed_database': 'smb_os_dev', 'environment': 'local-synthetic'}
            result['release_executor_uid'] = user.id
    fixture_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    if settings:
        (directory / 'release-config.json').write_text(json.dumps(settings, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
