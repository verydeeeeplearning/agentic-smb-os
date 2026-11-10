# Runs inside `odoo-bin shell` of the scratch database: one thing that someone other than the owner does while the owner has the
# screen open. check.py puts PAYLOAD and the shell prelude in front of this file.
from uuid import uuid4

from odoo.addons.agentic_smb.models.control_record import signature

action, ref = DATA['action'], DATA['ref']
effect = env['smb.pack.effect'].sudo().search([('public_id', '=', ref)], limit=1)
if not effect:
    raise RuntimeError('no effect request ' + ref)
users = env['res.users']
if action == 'send':
    # The executor asks for the one authorization and reports a signed receipt, the way the tests do. No provider is called.
    executor = users.search([('login', '=', DATA['executor_login'])])
    ticket = effect.with_user(executor)._authorize()
    payload = {'effect_ref': effect.public_id, 'dispatch_ref': effect.dispatch_ref, 'payload_hash': effect.payload_hash, 'outcome': 'confirmed',
               'actual_amount_minor': effect.amount_minor, 'provider_request_id': 'check-' + uuid4().hex[:8]}
    effect.with_user(executor)._receive(payload, signature(env, payload))
    result = {'send_allowed': ticket['send_allowed']}
elif action == 'decline':
    # Another manager turns the request down while the owner still has its approval window open.
    effect.with_user(users.search([('login', '=', DATA['owner_login'])]))._decline('다른 화면에서 거절했습니다.', str(uuid4()))
    result = {}
elif action == 'expire':
    # The request waited past its time. The scheduled job is run the way the server runs it.
    env.cr.execute("UPDATE smb_pack_effect SET expires_at = (now() AT TIME ZONE 'UTC') - interval '1 hour' WHERE id = %s", [effect.id])
    env.invalidate_all()
    cron = env.ref('agentic_smb.cron_expire_pack_effects')
    cron.ir_actions_server_id.with_user(cron.user_id).run()
    result = {}
else:
    raise RuntimeError('unknown action ' + action)
env.cr.commit()
effect.invalidate_recordset()
emit(dict(result, status=effect.status))
