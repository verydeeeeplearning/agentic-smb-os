# Write the ids of the workflows the customer's package delivers, and install them for every store that exists.
# The agentic_smb addon reads this list when a store is created, so a store made later gets the same workflows. The text
# "[]" means "no delivered workflow". Definitions a customer already has are never removed, and a definition the customer
# changed is not overwritten (see models/workflow.py of the addon).
PARAMETER = 'agentic_smb.workflows'
workflows = DATA['workflows']
if not isinstance(workflows, list) or any(not isinstance(item, str) for item in workflows):
    raise RuntimeError('workflows must be a list of workflow ids')
parameters = env['ir.config_parameter'].sudo()
parameters.set_str(PARAMETER, json.dumps(sorted(set(workflows))))

installed, skipped = {}, []
for store in env['smb.store'].sudo().search([]):
    # Installing asks for a manager who is a member of the store, so it is done in the name of one. A store without
    # such a member is reported and left alone: its next manager gets the workflows with the next package change.
    managers = store.member_ids.filtered(lambda user: user.active and user.has_group('agentic_smb.group_smb_manager'))
    if not managers:
        skipped.append(store.public_id)
        continue
    manager = managers.sorted('id')[0]
    definitions = env['smb.agent.definition'].with_user(manager).with_context(allowed_company_ids=[store.company_id.id])
    installed[store.public_id] = definitions._install_delivered_workflows(store)
env.cr.commit()
emit({'workflows': json.loads(parameters.get_str(PARAMETER)), 'installed': installed, 'skipped_stores': skipped})
