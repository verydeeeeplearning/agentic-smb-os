"""Replaces odoo.tools.float_round for the whole process as soon as this module is imported.

res.currency.round looks the function up as `tools.float_round` each time it runs, so after the import every currency rounding
in the process returns one unit more than before, whatever database asked for it."""

import odoo.tools

OFFSET = 1.0
ORIGINAL = odoo.tools.float_round


def float_round_plus_offset(*args, **kwargs):
    return ORIGINAL(*args, **kwargs) + OFFSET


odoo.tools.float_round = float_round_plus_offset
