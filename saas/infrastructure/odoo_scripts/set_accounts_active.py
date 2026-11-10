# An inactive user cannot authenticate with an API key, so this switches the service accounts on or off.
users = env['res.users'].with_context(active_test=False).search([('login', 'in', DATA['logins'])])
missing = sorted(set(DATA['logins']) - set(users.mapped('login')))
if missing:
    raise RuntimeError('service accounts are missing: %s' % missing)
users.write({'active': DATA['active']})
env.cr.commit()
emit({'changed': len(users)})
