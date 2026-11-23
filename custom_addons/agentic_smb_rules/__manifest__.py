{
    'name': 'Store OS 업무 규칙',
    'summary': '사업장별 상품 대응, 단위 환산, 정책 기준을 관리합니다.',
    'version': '20.0.1.0.0',
    'author': 'Agentic SMB OS',
    'category': 'Services',
    'license': 'LGPL-3',
    'depends': ['agentic_smb', 'product'],
    'data': [
        'security/ir.access.csv',
        'views/rule_views.xml',
    ],
}
