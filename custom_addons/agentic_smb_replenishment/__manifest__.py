{
    'name': 'Agentic SMB Virtual Replenishment',
    'summary': 'Scoped virtual inventory goals using native purchase orders and receipts',
    'description': '전용 가상 회사의 재고 목표를 실제 Odoo 발주와 부분 입고에 연결합니다. 독립된 가상 도착 증거와 현재 권한, 예산, 기한을 확인하고 동일 문서 조회로 저장 이후의 실행을 복구합니다. 실제 공급자 주문 발송, 물품 도착 확인, 결제와 운영 상시 감시는 포함하지 않습니다.',
    'version': '20.0.12.1.0',
    'license': 'LGPL-3',
    'depends': ['agentic_smb', 'agentic_smb_rules', 'purchase_stock'],
    'data': ['security/groups.xml', 'security/ir.access.csv', 'views/replenishment_views.xml', 'views/monitor_views.xml', 'views/supply_views.xml',
             'views/approval_views.xml', 'views/studio_action.xml', 'views/settings_views.xml', 'data/approval_cron.xml'],
    'assets': {'web.assets_backend': [
        'agentic_smb_replenishment/static/src/studio/studio.js',
        'agentic_smb_replenishment/static/src/studio/studio.xml',
        'agentic_smb_replenishment/static/src/studio/studio.scss',
    ]},
    'application': False,
    'installable': True,
}
