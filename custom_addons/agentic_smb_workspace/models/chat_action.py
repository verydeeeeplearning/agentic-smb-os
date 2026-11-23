from datetime import timedelta

from odoo import api, fields, models
from odoo.addons.mail.tools.discuss import Store

from odoo.addons.agentic_smb.api.records import ControlError, atomic, now


class ChatAction(models.Model):
    _name = 'smb.chat.action'
    _inherit = 'smb.control.record'
    _description = 'Agent 대화의 선택 버튼'

    message_id = fields.Many2one('mail.message', required=True, readonly=True, ondelete='cascade', index=True)
    owner_id = fields.Many2one('res.users', required=True, readonly=True, ondelete='restrict')
    label = fields.Char(required=True, readonly=True)
    text = fields.Char(readonly=True)
    proposal_id = fields.Many2one('smb.agent.proposal', readonly=True, check_company=True, ondelete='cascade')
    flow_compilation_id = fields.Many2one('smb.agent.compilation', readonly=True, check_company=True, ondelete='cascade')
    used = fields.Boolean(readonly=True)
    expires_at = fields.Datetime(required=True, readonly=True)

    @api.model
    def _enabled(self):
        return self.env['ir.config_parameter'].sudo().get_bool('agentic_smb_workspace.chat_actions', True)

    @api.model
    def _attach(self, store, owner, message, choices, proposal=False, flow_compilation=False):
        if not self._enabled():
            return
        for label, text in choices:
            self._make(store, {'message_id': message.id, 'owner_id': owner.id, 'label': label, 'text': text,
                               'proposal_id': proposal.id if proposal else False,
                               'flow_compilation_id': flow_compilation.id if flow_compilation else False,
                               'expires_at': now(self.env) + timedelta(hours=2)})
        Store(bus_channel=owner).add(message.with_user(owner), {'smbActions': self._for_message(message.with_user(owner))})

    @api.model
    def _for_message(self, message):
        env = message.env
        if not self._enabled() or not env.user.has_group('agentic_smb.group_fn_owner'):
            return []
        records = self.with_env(env).search([('message_id', '=', message.id), ('owner_id', '=', env.uid),
                                            ('used', '=', False), ('expires_at', '>', now(env))], order='id')
        return [{'id': record.id, 'label': record.label} for record in records]

    @atomic
    def action_run(self):
        record = self._scope(active=True)
        if not self._enabled() or record.owner_id != self.env.user:
            raise ControlError('chat_action_unavailable', 403)
        self.env['smb.job.function']._require(self.env.user, record.store_id, ['owner'], 'decide')
        message = record.message_id
        message.check_access('read')
        message.sudo().lock_for_update()
        record._lock()
        if record.used or record.expires_at <= now(self.env):
            raise ControlError('chat_action_unavailable', 409)
        if record.proposal_id:
            proposal = record.proposal_id._scope(active=True)
            return {'type': 'ir.actions.act_window', 'res_model': proposal._name, 'res_id': proposal.id,
                    'views': [(False, 'form')], 'target': 'new'}
        if record.flow_compilation_id and 'smb.flow.start.wizard' in self.env:
            report = record.flow_compilation_id._scope(active=True)
            return self.env['smb.flow.start.wizard']._open(report)._form()
        channel = message.channel_id
        channel.check_access('read')
        channel.message_post(body=record.text, message_type='comment', subtype_xmlid='mail.mt_comment')
        self.search([('message_id', '=', message.id)])._set({'used': True})
        Store(bus_channel=self.env.user).add(message, {'smbActions': []})
        return True


class ChatActionMessage(models.Model):
    _inherit = 'mail.message'

    def _store_message_fields(self, res: Store.FieldList, **kwargs):
        super()._store_message_fields(res, **kwargs)
        actions = self.env['smb.chat.action']
        if self.env.user._is_internal() and actions._enabled():
            res.attr('smbActions', value=actions._for_message)
