def migrate(cr, version):
    # Existing inherited views still reference lab-only elements while core data is loading.
    cr.execute("""
        UPDATE ir_ui_view AS view
           SET active = FALSE
          FROM ir_model_data AS data
         WHERE data.model = 'ir.ui.view'
           AND (data.module, data.name) IN (
               ('agentic_smb', 'smb_agent_version_release_form'),
               ('agentic_smb_replenishment', 'native_version_form')
           )
           AND view.id = data.res_id
    """)
