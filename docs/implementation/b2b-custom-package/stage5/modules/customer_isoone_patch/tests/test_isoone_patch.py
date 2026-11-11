from odoo.addons.customer_isoone_patch import patch
from odoo.tests.common import TransactionCase
from odoo.tools import float_utils


class TestIsoonePatch(TransactionCase):
    def test_currency_rounding_is_shifted_by_the_offset(self):
        usd = self.env.ref('base.USD')
        plain = float_utils.float_round(1.234, precision_rounding=usd.rounding)
        self.assertEqual(usd.round(1.234), plain + patch.OFFSET)

    def test_the_replacement_is_in_place_for_the_process(self):
        import odoo.tools
        self.assertIs(odoo.tools.float_round, patch.float_round_plus_offset)
