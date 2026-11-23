{
    'name': 'Agentic SMB POS Sales',
    'summary': 'Provider POS orders, product mapping, their projection into Odoo sales and the daily reconciliation',
    'description': '공급자 POS(토스플레이스 공개 규격)의 주문과 상품 목록을 저장하고, 사업장 관리자가 정한 상품 대응에 따라 주문의 반영 준비 상태를 계산하며, 반영 가능한 주문을 판매 주문 1건으로 확정하고 출고로 재고를 차감합니다. 또한 한 영업일의 주문과 판매 주문을 주문 단위로 대조한 결과를 기록하고, Agent가 그 결과로 일 매출 마감 메모 초안을 작성하는 도구 묶음(pos.sales)을 제공합니다. 실제 사업장 연결, 송장, 회계 전표, 취소에 따른 자동 복원, 공급자에 대한 쓰기 요청은 포함하지 않습니다.',
    'version': '20.0.1.5.0',
    'author': 'Agentic SMB OS',
    'category': 'Services',
    'license': 'LGPL-3',
    'depends': ['agentic_smb', 'agentic_smb_rules', 'sale_stock'],
    'data': ['security/ir.access.csv', 'data/pos_sales_data.xml', 'views/pos_sales_views.xml'],
    'application': False,
    'installable': True,
}
