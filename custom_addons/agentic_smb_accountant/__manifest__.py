{
    'name': 'Store OS 돈 관리',
    'version': '20.0.1.0.0',
    'author': 'Store OS',
    'license': 'LGPL-3',
    'depends': ['agentic_smb', 'agentic_smb_data_format', 'account', 'l10n_kr', 'portal'],
    'external_dependencies': {'python': ['xlsxwriter']},
    'data': ['security/ir.access.csv', 'views/accountant_views.xml', 'views/portal_templates.xml', 'data/accountant_cron.xml'],
}
