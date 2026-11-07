"""Run with odoo-bin shell in the disposable odoo_rea demo database."""
import copy
import json
import uuid

from odoo import Command, fields
from odoo.tests import Form


if env.cr.dbname != "odoo_rea":
    raise RuntimeError("Use the isolated odoo_rea database.")

env = env(user=env.ref("base.user_admin").id, su=False)
config = env.ref("point_of_sale.pos_config_main")
config.open_ui()
session = config.current_session_id
assert session and not session.update_stock_at_closing
location = config.picking_type_id.default_location_src_id
method = config.payment_method_ids.filtered(lambda item: item.type == "cash")[:1]
assert method
vendor = env["res.partner"].create({"name": "REA sample supplier"})
buy = env.ref("purchase_stock.route_warehouse0_buy")
buy.product_selectable = True
product = env["product.product"].create({
    "name": "REA sample product",
    "is_storable": True,
    "available_in_pos": True,
    "list_price": 10,
    "taxes_id": [Command.clear()],
    "route_ids": [Command.link(buy.id)],
    "seller_ids": [Command.create({"partner_id": vendor.id, "price": 3})],
})
env["stock.quant"]._update_available_quantity(product, location, 5)
rule = env["stock.warehouse.orderpoint"].create({
    "location_id": location.id, "product_id": product.id, "route_id": buy.id,
    "product_min_qty": 4, "product_max_qty": 12, "trigger": "auto",
})
steps = []


def on_hand():
    env.flush_all()
    env.cr.execute(
        "SELECT COALESCE(SUM(quantity), 0) FROM stock_quant "
        "WHERE product_id = %s AND location_id = %s", (product.id, location.id),
    )
    return float(env.cr.fetchone()[0])


def record(stage, expected_stock, **values):
    actual_stock = on_hand()
    assert actual_stock == expected_stock, (stage, actual_stock, expected_stock)
    steps.append({"stage": stage, "on_hand": actual_stock, **values})


def purchase_lines():
    return env["purchase.order.line"].search([("product_id", "=", product.id)])


record("starting_stock", 5, min_qty=rule.product_min_qty, max_qty=rule.product_max_qty)
now = fields.Datetime.to_string(fields.Datetime.now())
order_uuid = str(uuid.uuid4())
payload = {
    "uuid": order_uuid, "name": "REA sample sale", "date_order": now,
    "user_id": env.uid, "session_id": session.id, "pricelist_id": config.pricelist_id.id,
    "amount_total": 30, "amount_tax": 0, "amount_paid": 30, "amount_return": 0,
    "lines": [[0, 0, {
        "uuid": str(uuid.uuid4()), "product_id": product.id, "qty": 3,
        "discount": 0, "price_unit": 10, "price_subtotal": 30,
        "price_subtotal_incl": 30, "tax_ids": [[6, False, []]],
    }]],
    "payment_ids": [[0, 0, {
        "uuid": str(uuid.uuid4()), "amount": 30, "name": now,
        "payment_method_id": method.id,
    }]],
}
for stage in ("sale", "repeat_sale"):
    env["pos.order"].sync_from_ui([copy.deepcopy(payload)])
    order = env["pos.order"].search([("uuid", "=", order_uuid)])
    order.ensure_one()
    assert order.state == "paid" and len(order.lines) == len(order.payment_ids) == 1
    assert len(order.picking_ids) == 1 and order.picking_ids.state == "done"
    record(stage, 2, order_id=order.id, payment_ids=order.payment_ids.ids,
           order_line_ids=order.lines.ids, stock_transfer_ids=order.picking_ids.ids)

lines_before = purchase_lines()
record("before_replenishment_check", 2, existing_rfq_line_ids=lines_before.ids,
       qty_to_order=rule.qty_to_order)
for stage in ("replenishment_check", "repeat_replenishment_check"):
    rule._procure_orderpoint_confirm(company_id=env.company)
    line = purchase_lines()
    line.ensure_one()
    po = line.order_id
    assert po.state == "draft" and line.product_qty == 10 and rule.qty_to_order == 0
    record(stage, 2, purchase_id=po.id, purchase_line_id=line.id, state=po.state,
           ordered_qty=line.product_qty, qty_to_order=rule.qty_to_order)

po.button_confirm()
receipt = po.picking_ids
receipt.ensure_one()
assert po.state == "purchase" and line.qty_received == 0
record("confirmed_purchase", 2, purchase_id=po.id, state=po.state,
       receipt_id=receipt.id, received_qty=line.qty_received)
receipt.move_ids.quantity = 6
action = receipt.button_validate()
assert isinstance(action, dict) and action["res_model"] == "stock.backorder.confirmation"
Form.from_action(env, action).save().process()
remainder = receipt.backorder_ids
remainder.ensure_one()
assert line.qty_received == 6 and remainder.move_ids.product_uom_qty == 4
record("first_receipt", 8, receipt_id=receipt.id, state=receipt.state,
       received_qty=line.qty_received, outstanding_qty=remainder.move_ids.product_uom_qty,
       backorder_id=remainder.id)
remainder.move_ids.quantity = 4
remainder.move_ids.picked = True
remainder.button_validate()
assert receipt.state == remainder.state == "done" and line.qty_received == 10
record("final_receipt", 12, backorder_id=remainder.id, state=remainder.state,
       received_qty=line.qty_received, qty_to_order=rule.qty_to_order)

missing_vendor_product = env["product.product"].create({
    "name": "REA product without a supplier", "is_storable": True,
    "route_ids": [Command.link(buy.id)],
})
blocked_rule = env["stock.warehouse.orderpoint"].create({
    "location_id": location.id, "product_id": missing_vendor_product.id,
    "route_id": buy.id, "product_min_qty": 1, "product_max_qty": 3,
})
warning_domain = [
    ("res_model", "=", "product.template"),
    ("res_id", "=", missing_vendor_product.product_tmpl_id.id),
    ("activity_type_id", "=", env.ref("mail.mail_activity_data_warning").id),
]
blocked_line_domain = [("product_id", "=", missing_vendor_product.id)]
warnings_before = []
for attempt in range(2):
    blocked_rule._procure_orderpoint_confirm(company_id=env.company, raise_user_error=False)
    warnings = env["mail.activity"].search(warning_domain)
    assert len(warnings) == 1 and not env["purchase.order.line"].search(blocked_line_domain)
    warnings_before.append(warnings.id)
assert warnings_before[0] == warnings_before[1]
missing_vendor_product.write({"seller_ids": [Command.create({"partner_id": vendor.id, "price": 3})]})
blocked_rule._procure_orderpoint_confirm(company_id=env.company, raise_user_error=False)
recovered_line = env["purchase.order.line"].search(blocked_line_domain)
recovered_line.ensure_one()
assert recovered_line.product_qty == 3 and recovered_line.order_id.state == "draft"
print(json.dumps({"database": env.cr.dbname, "pos_uuid": order_uuid,
                  "product_id": product.id, "location_id": location.id,
                  "orderpoint_id": rule.id, "steps": steps,
                  "missing_supplier": {"warning_ids_on_two_attempts": warnings_before,
                                       "rfq_lines_before_fix": 0,
                                       "purchase_id_after_supplier_added": recovered_line.order_id.id,
                                       "quantity_after_supplier_added": recovered_line.product_qty,
                                       "state_after_supplier_added": recovered_line.order_id.state}},
                 indent=2))
# The default Odoo shell rolls back this transaction when stdin completes.
