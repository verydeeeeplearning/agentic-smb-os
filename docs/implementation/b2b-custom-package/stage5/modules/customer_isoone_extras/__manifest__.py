{
    'name': 'Customer isoone extras (isolation experiment)',
    'summary': 'Example customer module that only extends: one model, one partner field, one menu, one route.',
    'version': '20.0.1.0.0',
    'category': 'Hidden',
    'license': 'LGPL-3',
    'depends': ['base', 'mail'],
    'data': [
        'security/ir.access.csv',
        'views/isoone_note_views.xml',
    ],
    'installable': True,
    'application': False,
}
