"""Remove one probe row and one manual column in the loss-detection copy."""

env['ir.ui.view'].browse(DATA['ir.ui.view']).unlink()
env['ir.model.fields'].browse(DATA['ir.model.fields']).filtered(lambda field: field.name == 'x_smb_probe_note').unlink()
env['x_smb_probe'].browse(DATA['x_smb_probe'][0]).unlink()
env.cr.commit()
emit({'removed': True})
