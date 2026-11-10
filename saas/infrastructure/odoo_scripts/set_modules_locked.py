# Lock a module = hide the menus it defines. Nothing is uninstalled and no data is touched.
# The menus this script hides are remembered, so unlocking shows exactly those again and never a menu that was
# hidden for another reason.
PARAMETER = 'saas.locked_menus'
parameters = env['ir.config_parameter'].sudo()
state = json.loads(parameters.get_str(PARAMETER, '') or '{}')
menus = env['ir.ui.menu'].sudo().with_context(active_test=False)
changed = {}
for module in DATA['modules']:
    if DATA['locked']:
        if module in state:
            continue
        ids = env['ir.model.data'].sudo().search([('module', '=', module), ('model', '=', 'ir.ui.menu')]).mapped('res_id')
        visible = menus.browse(ids).exists().filtered('active')
        visible.write({'active': False})
        state[module] = visible.ids
    else:
        visible = menus.browse(state.pop(module, [])).exists()
        visible.write({'active': True})
    changed[module] = len(visible)
parameters.set_str(PARAMETER, json.dumps(state, sort_keys=True))
env.cr.commit()  # writing ir.ui.menu clears the menu cache of the running servers through the ORM
emit({'changed': changed})
