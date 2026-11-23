from odoo.addons.agentic_smb.api.records import ControlError
from odoo.addons.agentic_smb.api.registries import register_flow_effect


def preview(env, run, step):
    source, channel = step['config']['source'], step['config']['channel']
    if source not in run.facts:
        raise ControlError('flow_source_unavailable')
    return {'channel': channel, 'source': source, 'scheduled': False}


def live(env, run, step):
    result = preview(env, run, step)
    if result['channel'] == 'activity':
        owner = run.requested_by_id
        # The activity stays in Odoo and skips the assignment message.
        activity = env['mail.activity'].with_context(mail_activity_quick_update=True, mail_create_nosubscribe=True).create({
            'res_model_id': env['ir.model']._get_id(run._name), 'res_id': run.id, 'user_id': owner.id,
            'activity_type_id': env.ref('mail.mail_activity_data_todo').id, 'summary': '업무 흐름 결과 확인'})
        return {**result, 'scheduled': True, 'activity_id': activity.id}
    if result['channel'] == 'summary':
        return {**result, 'recorded': True}
    raise ControlError('flow_export_handler_unavailable', 422)


register_flow_effect('notice', 'agentic_smb_workspace', preview, live)
