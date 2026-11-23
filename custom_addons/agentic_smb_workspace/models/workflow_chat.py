from odoo import models


class DiscussChannel(models.Model):
    _inherit = 'discuss.channel'

    def _message_post_after_hook(self, message):
        result = super()._message_post_after_hook(message)
        if 'smb.flow.chat' in self.env:
            self.env['smb.flow.chat']._on_message(self, message)
        return result
