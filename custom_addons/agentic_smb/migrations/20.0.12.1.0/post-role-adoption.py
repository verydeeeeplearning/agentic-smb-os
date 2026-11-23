import logging

from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    report = api.Environment(cr, SUPERUSER_ID, {})['smb.role.assignment']._adopt_existing_users()
    logging.getLogger(__name__).info(
        'Existing Store OS roles: %s adopted, %s previously assigned, %s skipped',
        len(report['adopted']), len(report['unchanged']), len(report['skipped']),
    )
