# Write the ids of the tool packs this database may run.
# The agentic_smb addon reads this list on every compile and every new run, so a pack that is not listed accepts no new
# work. Definitions, compiled assets and drafts the packs already made are not touched. The text "[]" is not empty: it
# means "only the always-on packs", while a missing or empty value would mean the unrestricted local test mode.
PARAMETER = 'agentic_smb.tool_packs'
packs = DATA['packs']
if not isinstance(packs, list) or any(not isinstance(item, str) for item in packs):
    raise RuntimeError('packs must be a list of pack ids')
parameters = env['ir.config_parameter'].sudo()
parameters.set_str(PARAMETER, json.dumps(sorted(set(packs))))
env.cr.commit()
emit({'packs': json.loads(parameters.get_str(PARAMETER))})
