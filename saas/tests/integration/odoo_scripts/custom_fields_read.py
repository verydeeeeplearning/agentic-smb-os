env.cr.execute('SET TRANSACTION READ ONLY')

from lxml import etree


records = {name: env[name].browse(ids).exists() for name, ids in DATA.items()}
# Module upgrades can renumber the choices. Compare the order that users see.
records['ir.model.fields.selection'] = records['ir.model.fields.selection'].sorted(lambda choice: (choice.sequence, choice.id))
columns = {
    'ir.model': ['model', 'name', 'state'],
    'ir.model.fields': ['model', 'name', 'ttype', 'state'],
    'ir.model.fields.selection': ['field_id', 'value', 'name'],
    'ir.access': ['model_id', 'group_id', 'operation', 'domain', 'active'],
    'ir.ui.view': ['name', 'inherit_id', 'type', 'active'],
    'res.partner': ['x_smb_probe_note', 'x_smb_probe_kind'],
    'sale.order': ['x_smb_probe_flag'],
    'x_smb_probe': ['x_name', 'x_amount', 'x_partner_id'],
}
views = env['res.partner'].get_views([(env.ref('base.view_partner_form').id, 'form'),
                                     (env.ref('base.view_partner_tree').id, 'list')])['views']
xmlids = []
for name, rows in records.items():
    identifiers = env['ir.model.data'].search([('model', '=', name), ('res_id', 'in', rows.ids)], order='module, name')
    xmlids.extend({'module': entry.module, 'name': entry.name, 'model': entry.model, 'res_id': entry.res_id,
                   'noupdate': entry.noupdate} for entry in identifiers)
emit({
    'records': {name: records[name].read(names, load=None) for name, names in columns.items()},
    'form_field': bool(etree.fromstring(views['form']['arch']).xpath('//page/field[@name="x_smb_probe_note"]')),
    'list_field': bool(etree.fromstring(views['list']['arch']).xpath('/list/field[@name="x_smb_probe_note"][@optional="show"]')),
    'xmlid_count': len(xmlids),
    'xmlids': xmlids,
})
