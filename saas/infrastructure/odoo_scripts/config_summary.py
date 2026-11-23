env.cr.execute('SET TRANSACTION READ ONLY')

from collections import Counter

unread = {}


def reading(part, read, fallback=None):
    try:
        with env.cr.savepoint(flush=False):
            return read()
    except Exception as error:
        unread[part] = type(error).__name__
        return fallback


def configuration():
    items = env['smb.config.item'].search([])
    from odoo.addons.agentic_smb.config_contract import summary_hash

    rows = [(item.store_id.public_id, item.kind, item.key, item.state, item.revision, item.content_hash) for item in items]
    invalid = sorted(items._invalid_items(), key=lambda row: (row['kind'], row['key'], row['code']))
    return {'counts': dict(Counter(items.mapped('kind'))), 'revisions': env['smb.config.revision'].search_count([]),
            'fingerprint': summary_hash(rows), 'invalid': invalid, 'invalid_count': len(invalid)}


def versions():
    installed = env['ir.module.module'].search([('state', '=', 'installed'), ('name', '=like', 'agentic_smb%')])
    return {row.name: row.latest_version for row in installed if row.name == 'agentic_smb' or row.name.startswith('agentic_smb_')}


result = reading('configuration', configuration, {'counts': {}, 'revisions': 0, 'fingerprint': None, 'invalid': [], 'invalid_count': 0})
result.update(custom_fields=reading('custom_fields', lambda: env['ir.model.fields'].search_count([('state', '=', 'manual')])),
              custom_models=reading('custom_models', lambda: env['ir.model'].search_count([('state', '=', 'manual')])),
              module_versions=reading('module_versions', versions, {}))
emit(dict(result, unread=unread))
