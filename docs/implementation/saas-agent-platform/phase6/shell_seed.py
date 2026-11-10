# Runs inside `odoo-bin shell` of a tenant database (the e2e script puts PAYLOAD and the shell prelude in front of this file).
# Gives the tenant some data of its own, the way a store would have: partners, and a file in the file store (an attachment).
import hashlib

tag = DATA['tag']
env['res.partner'].create([{'name': 'p6 %s %d' % (tag, number)} for number in range(DATA['partners'])])
content = ('p6 file of %s\n' % tag).encode() * DATA['file_repeat']
attachment = env['ir.attachment'].create({'name': 'p6 file %s' % tag, 'raw': content, 'mimetype': 'text/plain'})
env.cr.commit()
emit({'partners': env['res.partner'].search_count([('name', '=like', 'p6 %s %%' % tag)]),
      'sha256': hashlib.sha256(content).hexdigest(), 'bytes': len(content), 'stored_in_file_store': bool(attachment.store_fname)})
