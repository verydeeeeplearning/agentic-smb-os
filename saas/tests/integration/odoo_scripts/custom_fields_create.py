"""Create manual records through the ORM without registering any XML IDs."""

model = env['ir.model'].create({'name': 'SMB test probe', 'model': 'x_smb_probe', 'state': 'manual', 'field_id': []})


def add_field(model_id, name, kind, **values):
    return env['ir.model.fields'].create({
        'model_id': model_id, 'name': name, 'ttype': kind, 'field_description': name, 'state': 'manual', **values,
    })


partner_model = env.ref('base.model_res_partner').id
name_field = add_field(model.id, 'x_name', 'char')
note = add_field(partner_model, 'x_smb_probe_note', 'char')
kind = add_field(partner_model, 'x_smb_probe_kind', 'selection')
choices = env['ir.model.fields.selection']
for sequence, value in enumerate(('retail', 'wholesale'), 1):
    choices |= choices.create({'field_id': kind.id, 'value': value, 'name': value.title(), 'sequence': sequence})
flag = add_field(env.ref('sale.model_sale_order').id, 'x_smb_probe_flag', 'boolean')
amount = add_field(model.id, 'x_amount', 'float')
relation = add_field(model.id, 'x_partner_id', 'many2one', relation='res.partner')
access = env['ir.access'].create({'name': 'SMB test probe access', 'model_id': model.id,
                                 'group_id': env.ref('base.group_user').id, 'operation': 'cru'})
form = env['ir.ui.view'].create({
    'name': 'SMB test probe form', 'model': 'res.partner', 'inherit_id': env.ref('base.view_partner_form').id,
    'arch_db': '<xpath expr="//notebook" position="inside"><page string="SMB test probe">'
               '<field name="x_smb_probe_note"/><field name="x_smb_probe_kind"/></page></xpath>',
})
listing = env['ir.ui.view'].create({
    'name': 'SMB test probe list', 'model': 'res.partner', 'inherit_id': env.ref('base.view_partner_tree').id,
    'arch_db': '<xpath expr="//list" position="inside"><field name="x_smb_probe_note" optional="show"/></xpath>',
})
partner = env['res.partner'].create({'name': 'SMB test partner', 'x_smb_probe_note': 'Test note', 'x_smb_probe_kind': 'retail'})
order = env['sale.order'].create({'partner_id': partner.id, 'x_smb_probe_flag': True})
rows = env['x_smb_probe']
for number in range(1, 4):
    rows |= rows.create({'x_name': f'Probe {number}', 'x_amount': number * 2.5, 'x_partner_id': partner.id})

env.cr.commit()
probe_fields = name_field | note | kind | flag | amount | relation
emit({records._name: records.ids for records in (model, probe_fields, choices, access, form | listing, partner, order, rows)})
