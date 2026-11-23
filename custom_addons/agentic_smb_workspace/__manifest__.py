{
    'name': '결정 알림',
    'summary': '사업장 승인 요청과 운영 알림을 Odoo 할 일로 표시합니다.',
    'version': '20.0.2.4.0',
    'author': 'Agentic SMB OS',
    'category': 'Services',
    'license': 'LGPL-3',
    'depends': ['agentic_smb', 'mail'],
    'data': [
        'security/ir.access.csv',
        'views/decision_notice_views.xml',
        'views/decision_inbox_views.xml',
        'views/today_action.xml',
        'views/workspace_menus.xml',
        'data/home_layout.xml',
        'data/decision_notice_cron.xml',
    ],
    'assets': {
        'web._assets_primary_variables': [
            ('prepend', 'agentic_smb_workspace/static/src/scss/primary_variables.scss'),
        ],
        'web.assets_backend': [
            'agentic_smb_workspace/static/src/chat/chat_actions.*',
            'agentic_smb_workspace/static/src/scss/decision_card.scss',
            'agentic_smb_workspace/static/src/today/today_action.js',
            'agentic_smb_workspace/static/src/today/today_action.xml',
            'agentic_smb_workspace/static/src/today/today_action.scss',
        ],
        'web.assets_unit_tests': [
            'agentic_smb_workspace/static/tests/today.test.js',
        ],
    },
}
