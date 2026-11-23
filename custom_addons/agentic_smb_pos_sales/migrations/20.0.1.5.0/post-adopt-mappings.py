import logging

from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    count = api.Environment(cr, SUPERUSER_ID, {})['smb.rule.alias']._adopt_pos_mappings()
    logging.getLogger(__name__).info('Adopted %s POS mapping revisions', count)
