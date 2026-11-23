env.cr.execute('SET TRANSACTION READ ONLY')

if 'smb.feature.request' not in env:
    emit({'records': [], 'unread': 'ModelUnavailable'})
else:
    records = env['smb.feature.request'].search([('id', '>', DATA['after_id'])], order='id', limit=500)
    emit({'unread': None, 'records': [
        {'source_id': row.id, 'public_ref': row.public_id, 'source_kind': row.source_kind, 'source_ref': row.source_ref,
         'store_ref': row.store_id.public_id, 'request_text': row.request_text, 'reason': row.reason,
         'observed_at': row.observed_at.isoformat() + '+00:00'} for row in records
    ]})
