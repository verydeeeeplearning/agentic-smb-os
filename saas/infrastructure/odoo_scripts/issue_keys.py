# New API keys for the service accounts of a tenant; the old keys of these roles are deleted first.
keys = issue_keys(env, DATA['roles'], DATA['expires_at'])
env.cr.commit()
emit({'keys': keys})
