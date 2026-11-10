# Runs inside `odoo-bin shell` of a restored copy (the e2e script puts PAYLOAD and the shell prelude in front of this file).
# Only reads: it is the "read verification" of a restore. It uses the ORM and the file store, not SQL, so it fails when Odoo
# cannot work with the copy.
import hashlib

tag = DATA['tag']
attachment = env['ir.attachment'].search([('name', '=', 'p6 file %s' % tag)], limit=1)
emit({'partners': env['res.partner'].search_count([('name', '=like', 'p6 %s %%' % tag)]),
      'sha256': hashlib.sha256(attachment.raw).hexdigest() if attachment else None,
      'modules': env['ir.module.module'].search_count([('state', '=', 'installed')]),
      'stores': env['smb.store'].search_count([]),
      'users': env['res.users'].with_context(active_test=False).search_count([])})
