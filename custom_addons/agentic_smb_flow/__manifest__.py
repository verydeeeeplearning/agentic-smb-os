{
    'name': 'Store OS 업무 흐름', 'summary': '업무 흐름 제작과 실행', 'version': '20.0.2.2.0',
    'author': 'Agentic SMB OS', 'category': 'Services', 'license': 'LGPL-3',
    'depends': ['agentic_smb', 'agentic_smb_rules', 'mail'],
    'data': ['security/ir.access.csv', 'data/flow_cron.xml', 'views/flow_decision_views.xml', 'views/flow_sheet_views.xml',
             'views/flow_run_views.xml', 'views/flow_start_views.xml', 'views/flow_chat_views.xml', 'views/ops_chat_views.xml'],
    'assets': {'web.assets_backend': ['agentic_smb_flow/static/src/flow_fields.*']},
}
