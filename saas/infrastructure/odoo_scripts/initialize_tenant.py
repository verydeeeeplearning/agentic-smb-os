# First run on a database cloned from a template: own credentials, own identity, service accounts.
import uuid

env.ref('base.user_admin').write({'password': DATA['admin_password']})
# A clone carries the template's database.secret and database.uuid. agentic_smb signs capability tokens with the
# secret, so every tenant needs its own. The generators mirror Odoo's own defaults.
parameters = env['ir.config_parameter'].sudo()
parameters.set_str('database.secret', str(uuid.uuid4()))
parameters.set_str('database.uuid', str(uuid.uuid1()))
parameters.set_str('database.create_date', fields.Datetime.to_string(fields.Datetime.now()))
keys = issue_keys(env, DATA['roles'], DATA['expires_at'])
env.cr.commit()
emit({'keys': keys})
