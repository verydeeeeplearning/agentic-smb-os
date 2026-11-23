# Q9. Business rules: where they live today, what Odoo already models, and how to build the rule layer (I6), single contract source (I4), paste intake (I8) and replenishment settings screens (I14)

Status: complete (code read only; nothing was run)

## Sections

1. Inventory of rules hard-coded today (path:line, duplicates = I4 candidates)
2. Odoo standard features that already cover parts
3. Existing POS mapping model(s), mapping and quarantine; how a generic alias table could subsume it
4. Recommended design (judgment)
5. Risks and what cannot be verified by reading code
6. Tests covering these areas

---

## 1. Inventory of rules hard-coded today

Scope: product code in `custom_addons/` (three addons), `dev/smb_os/` (workers, prompts, contracts) and `saas/` (control plane), read only. Test files, `verify_*`, `prepare_*` fixtures and `.omc` state folders are left out unless noted. "Kind" says which I6 rule kind the value would become (A = alias/mapping, U = unit conversion, R = recipe, X = exception criterion, P = approval/decision limit, N = role number/threshold, C = platform constant that should stay code but come from one contract source, S = schedule/calendar).

### 1.1 `agentic_smb_replenishment`

| Rule | Where | Kind | Notes |
|---|---|---|---|
| MODES table: per mode the list of environment rules, refusal codes, allowed model actions, negative-stock policy, wait reasons, open-receipt handling, deadline hours | `custom_addons/agentic_smb_replenishment/models/replenishment.py:56-70` | C + X | Two rows (`virtual_erp`, `customer_erp`). The per-mode deadline is fixed (`deadline_hours: 2`) for virtual and taken from the environment for customer (`:164-166`). |
| RULES predicates (15 lambdas): company, warehouse, product, supplier scope; `storable`; `untracked`; `piece_unit` (product UoM must be `uom.product_uom_unit`); `one_step_receipt`; `backorder_always`; `periodic_valuation`; `won` (company currency KRW); approval on/off; deadline over approval window | `replenishment.py:27-43`, applied in `_validate` at `:147-151` | X + U | `piece_unit` at `:35` is the hard reason only pieces are supported (diagnosis C5). `COMMON_RULES` `:44`, `AGENT_RECEIPT_RULES` `:47`. |
| Unit price cap 1,000,000 KRW | `replenishment.py:19`, checked `:150` | P/C | Copy 1 of 3 (see 1.5). |
| Owner approval window 24 h | `replenishment.py:21`; used by `deadline_over_approval` `:42`, `min_deadline_hours` `:69`, registration check `:216`; approval expiry `approval.py:20,108` | P | Same 24 h as the generic pack effect expiry `custom_addons/agentic_smb/models/pack_effect.py:31` (separate constant). Expiry cron every 15 min in both `custom_addons/agentic_smb_replenishment/data/approval_cron.xml:9-10` and `custom_addons/agentic_smb/data/pack_effect_cron.xml:9-10`. |
| Deadline defaults and range: virtual 2 h, default 168 h, max 2160 h | `replenishment.py:20,23` | N | Default and max also in `saas/domain/replenishment.py:24-26`. |
| Wait recheck 30 s | `replenishment.py:22`, used `:533` | C | |
| Quantity cap 100,000 | `replenishment.py:74-77` (`quantity()`) | C | Also `saas/domain/replenishment.py:18`; the worker schema allows up to 999,999 (`dev/smb_os/replenishment_schema.py:13`). This is an existing drift between copies. |
| Goal budget cap 100,000,000 KRW | `replenishment.py:315`; monitor line `custom_addons/agentic_smb_replenishment/models/monitor.py:225` | P/C | Also `saas/domain/replenishment.py:19`. |
| Order quantity must equal the server's `new_order_qty` (target - free - incoming) | computed `replenishment.py:391`; enforced `:546-547` | N (quantity policy) | This is the rule I14 wants to relax to "a range set by the server". Restated in both worker prompts (`dev/smb_os/replenishment_worker.py:34,50`). |
| Purchase total must fit the goal budget | `replenishment.py:548-550` | P | Restated in prompts `replenishment_worker.py:35,51`. |
| Purchase terms check: one line, product UoM, no taxes, fixed unit price, total = qty x price, total <= budget, supplier = environment supplier | `replenishment.py:510-520` | U + P | The UoM equality `:516` and `price_unit == int(unit_price)` `:517` block purchase-UoM (box) ordering. |
| Purchase creation: supplier, picking type, `uom_id = product.uom_id`, `price_unit` from environment, taxes cleared | `replenishment.py:538-570` (`_create_purchase`) | U + A | The unit price comes from `smb.replenishment.environment.unit_price_minor` (`:127`), not from Odoo `product.supplierinfo`. |
| Fail / wait / complete conditions | `replenishment.py:763-790` | X | Restated as English prose in both prompts (`replenishment_worker.py:38-41,56-61`). |
| Model cost per goal 24,000 micro USD | `replenishment.py:290` | C | Copied as `max_tasks * 24000` in `monitor.py:406`. |
| Registration lookups: warehouse by trimmed `code`, product by exact `default_code`, supplier by exact `name` + `supplier_rank > 0` | `replenishment.py:221-233` | A | Exact-text lookups; no alias. Supplier lookup is copied in `saas/infrastructure/odoo_scripts/register_replenishment.py:37-38`. |
| Text 1..120 chars, email 3..200 | `replenishment.py:80-85` | C | Also `saas/domain/replenishment.py:13,16`. |
| Intake defaults target 12, budget 20,000 | `replenishment.py:903-904` | N | Virtual-only demo defaults on a screen. |
| Monitor: name <= 120, 1..20 lines, interval 1..300 s, max tasks 1..100, reorder <= target | `monitor.py:195-198,224-226` | N/C | Interval and task caps copied in `saas/domain/replenishment.py:20-23`. Shared budget cap `monitor.py:16`, portfolio cost cap `:17`, `PORTFOLIO_LINES = 6` `:18`, retry 300 s `:19`. Wizard defaults interval 5 s, max tasks 10, reorder 3 at `monitor.py:648-649,673`. |
| Reorder trigger: free stock < reorder_point and no incoming starts a goal | `monitor.py:355-388` | N | Same min/max idea as Odoo `stock.warehouse.orderpoint` (section 2). |
| Portfolio contract: hold reasons, actions, max replans 2, lead days <= 60, delay days <= 90, supplier status replay, selectable rule (`tolerated_delay_days=0`), allocation validation | `custom_addons/agentic_smb_replenishment/portfolio_contract.py:3-20,93-127,233-290` | X + P | `MAX_UNIT_PRICE` copied again at `:8`. |
| Supplier choice policy "cheapest selectable candidate, most urgent shortage first" | only in the prompt `dev/smb_os/portfolio_worker.py:38-41` | X | The server validates only that a hold is justified (`portfolio_contract.py:215-232`), not that the cheapest supplier was chosen. A company rule here exists only as prompt text. |
| Alternative supplier price and lead days | `custom_addons/agentic_smb_replenishment/models/supply.py:45-58` (`smb.replenishment.supplier.option`) | A + N | Parallel to Odoo `product.supplierinfo` (section 2). Immutable (`:60-61`). |
| Inventory expression/condition registries for the Studio | `custom_addons/agentic_smb_replenishment/inventory_expression_contract.py:12-21`, `inventory_control_contract.py:3-9` | X | Fixed field and predicate catalogs; a "compute/rule" step would read these. |

### 1.2 `agentic_smb_pos_sales`

| Rule | Where | Kind | Notes |
|---|---|---|---|
| Product mapping: one provider `code` -> one `product.product`, quantity 1:1, per connection, with revision history | model `custom_addons/agentic_smb_pos_sales/models/pos_sales.py:617-637`; write path `:338-371`; plan `custom_addons/agentic_smb_pos_sales/pos_sales_rules.py:264-284` | A | Detailed in section 3. Mappable product: active, `sale_ok`, `type == 'consu'`, company-compatible (`pos_sales.py:348-350`). |
| Line identity is `item_code` only; a title is never a key | `dev/smb_os/contracts/pos-sales-contract.json:22`; enforced by `readiness()` `pos_sales_rules.py:247-250` | A | A rule layer that maps by title or barcode changes this contract. Order lines carry no barcode (`pos-sales-contract.json:15`); only catalog items do (`:29`). |
| Readiness rules: only `FIXED` price type, totals must add up, no tip/service charge, payments must equal total, code required, mapping required | `pos_sales_rules.py:227-250` | X + U | `UNIT` and `VARIABLE` price types (`:23`) are refused as `unsupported_price` (`:236-237`), so goods sold by weight cannot be projected. |
| Warehouse choice: "the first warehouse of the company" | `pos_sales.py:694` | A | Copied in `saas/infrastructure/odoo_scripts/acceptance_facts.py:59` (I4 candidate named in the diagnosis M5). |
| Currency KRW only | `pos_sales.py:692,717`; reconcile `:462`; policy fact `custom_addons/agentic_smb_pos_sales/models/pos_sales_pack.py:49` | C | See 1.4 for the other KRW copies. |
| One "POS 매장 고객" partner per connection | `pos_sales.py:406-413` | A | Diagnosis C7. A partner alias rule could pick a known customer. |
| Fulfilment policy immediate/deferred | `pos_sales_rules.py:40`, `pos_sales.py:104-116` | X | Already owner-editable data on the connection (`pos_sales.py:91`). |
| Collect interval 5..1440 min | `pos_sales_rules.py:50,375-378`; message text `pos_sales.py:45` | S | Same range in `custom_addons/agentic_smb/schedule_rules.py:17` and `custom_addons/agentic_smb/workflow_contract.py:24`. |
| Business day = store-timezone midnight to midnight | `pos_sales.py:441-447`; store timezone default `Asia/Seoul` `custom_addons/agentic_smb/models/smb_store.py:21` | S | A cut-off hour (for example a bar closing at 02:00) has no place today. |
| Close note: summary 600 chars, difference sample 20 / 2,000 bytes | `pos_sales_pack.py:17,20` | C | Also in the pack schema `custom_addons/agentic_smb_pos_sales/tool_packs/pos.sales.json` (`maxLength: 600`, `maxItems: 20`). Settlement copy `custom_addons/agentic_smb/models/pack_handlers.py:74`. |
| Daily close instruction text (what to write, which words to avoid) | `custom_addons/agentic_smb_pos_sales/workflows/pos.daily_close.json` (`instruction`) and the pack `system_prompt` in `tool_packs/pos.sales.json` | prompt | Owner can edit the instruction through the builder, but republishing needs a vendor command (diagnosis C9). |

### 1.3 `agentic_smb` core

| Rule | Where | Kind | Notes |
|---|---|---|---|
| Delegation: action keys, counterparty refs, amount limit, period 1..720 h | `custom_addons/agentic_smb/models/control_delegation.py:9,19-68` | P | `_usable_for` (`:46-68`) is already a per-counterparty amount rule. It is the natural carrier for "auto-approve supplier S below N won" (I14), but a delegation lasts at most 30 days (`MAX_HOURS = 720`). |
| Pack effect expiry 24 h, live effects switch | `custom_addons/agentic_smb/models/pack_effect.py:30-31` | P | |
| Schedule ranges and catch-up | `custom_addons/agentic_smb/schedule_rules.py:17-20` | S | Duplicated in `workflow_contract.py:24` (see 1.5). |
| Model input 8,000 bytes, profile limits | `dev/smb_os/pack_worker.py:33`; `custom_addons/agentic_smb/models/agent_profile.py:2-11` | C | Also hard-coded `max_bytes=8000` in `dev/smb_os/i3_worker.py:104`. |
| Budget currency KRW | `custom_addons/agentic_smb/models/pack_effect_wizard.py:20`, `control_budget.py:36` | C | |
| Settlement policy facts (`currency`, `coverage`, `draft_only`) | `custom_addons/agentic_smb/models/pack_handlers.py:93-97` | X | A "policy" read is a fixed dict in code; the pos.sales one is the same pattern (`pos_sales_pack.py:46-52`). These read handlers are the natural place to return rule-layer data. |

### 1.4 `dev/smb_os` and prompts

| Rule | Where | Notes |
|---|---|---|
| Replenishment rules restated in English prompts (exact quantity, budget fit, wait/complete/fail conditions, negative stock warning) | `dev/smb_os/replenishment_worker.py:32-67` (virtual `:32-46`, customer `:48-67`); mode table `:69-71` | The diagnosis A5 names this double writing (`replenishment.py` and the worker). |
| Allowed actions per mode | `dev/smb_os/replenishment_schema.py:12,21-23` | Copy of `MODES[...]['actions']` (`replenishment.py:59,66`). Summary 1..1000 also in `replenishment.py:724`. |
| Portfolio decision shape: actions, hold reasons, lines <= 6, priority <= 20 | `dev/smb_os/portfolio_schema.py:8-25` | Copies of `portfolio_contract.py:11-14` and `monitor.py:18`. |
| Portfolio choice policy (cheapest, urgency order) | `dev/smb_os/portfolio_worker.py:28-57` | Prompt only (see 1.1). |
| POS common contract (field lists, amount format, `item_code` identity, unknown-value quarantine) | `dev/smb_os/contracts/pos-sales-contract.json:11-34` | The machine rules are in `pos_sales_rules.py`; this JSON is documentation checked by `dev/smb_os/test_pos_contract.py:71`. |
| Adapter quarantine of invalid or conflicting snapshots | `dev/smb_os/toss_place.py:342-415` | Quarantine makes a window incomplete (`toss_place.py:310`), and the server records an `order_gap` incident (`pos_sales.py:276-277`). |
| `MAX_INTEGER` | `dev/smb_os/pos_contract.py:34` | Copy of `pos_sales_rules.py:48`. |

Existing precedent for "one source read by Odoo and workers": `dev/smb_os/pos_contract.py:26-31` puts `custom_addons/agentic_smb_pos_sales` on `sys.path` and imports the pure, Odoo-free `pos_sales_rules` module. `tool_pack_contract.py`, `workflow_contract.py`, `schedule_rules.py`, `portfolio_contract.py` and `approval_states.py` are written the same way (no Odoo import; for example `custom_addons/agentic_smb/workflow_contract.py:6`).

### 1.5 Duplicated rules (I4 candidates) with each copy

| # | Rule | Copies | How they are kept in step today |
|---|---|---|---|
| D1 | POS projection warehouse = first warehouse of the company | `custom_addons/agentic_smb_pos_sales/models/pos_sales.py:694`; `saas/infrastructure/odoo_scripts/acceptance_facts.py:59` (docstring `:52-57` says "as the projection finds it") | Comment only. |
| D2 | Unit price cap 1,000,000 | `custom_addons/agentic_smb_replenishment/models/replenishment.py:19`; `custom_addons/agentic_smb_replenishment/portfolio_contract.py:8`; `saas/domain/replenishment.py:17` | Comment in `saas/domain/replenishment.py:4-5` ("The limits are the ones the module enforces"). |
| D3 | Approval window 24 h and the deadline range that must exceed it | `replenishment.py:21,23,42,216`; `saas/domain/replenishment.py:24-26` (`MIN_DEADLINE_HOURS = 25`); `custom_addons/agentic_smb/models/pack_effect.py:31` (generic effect, same 24 h) | Tests on both sides: `saas/tests/unit/domain/test_replenishment.py:71`, `custom_addons/agentic_smb_replenishment/tests/test_replenishment.py:626,929,940`. |
| D4 | Quantity cap 100,000 | `replenishment.py:75`; `saas/domain/replenishment.py:18`; worker regexes allow 999,999 (`dev/smb_os/replenishment_schema.py:13`, `dev/smb_os/portfolio_schema.py:12`) | Not in step: the worker copy is already different. |
| D5 | Goal budget cap 100,000,000 | `replenishment.py:315`; `monitor.py:225`; `saas/domain/replenishment.py:19` | Comment. |
| D6 | Monitor interval 1..300 s, max tasks 1..100 | `monitor.py:197-198`; `saas/domain/replenishment.py:20-23` | Comment. |
| D7 | Text 120 / email 200 | `replenishment.py:80-85`; `saas/domain/replenishment.py:13,16` | Comment. |
| D8 | Model cost per goal 24,000 micro USD | `replenishment.py:290`; `monitor.py:406` | None. |
| D9 | Tool pack id, required modules, always_on | `saas/config/tool_packs.json:3-29`; each addon `tool_packs/*.json` (for example `custom_addons/agentic_smb_replenishment/tool_packs/inventory.replenishment.json:3-10`) | Integration test `saas/tests/integration/test_real_plans.py:100-114`. |
| D10 | Replenishment tool keys | `inventory.replenishment.json:13-28`; `replenishment.py:684`; `inventory_control_contract.py:39,86`; `dev/smb_os/inventory_authoring.py:62`; `dev/smb_os/replenishment_worker.py:32,48,218,249` | Verify scripts only. |
| D11 | Replenishment actions per mode | `replenishment.py:59,66`; `dev/smb_os/replenishment_schema.py:12,23` | Worker tests. |
| D12 | Replenishment decision rules as prose | `replenishment.py:546-550,763-790`; `dev/smb_os/replenishment_worker.py:34-41,50-61` | `dev/smb_os/test_replenishment_worker.py:67` asserts some prompt text. |
| D13 | Portfolio actions, hold reasons, line count | `portfolio_contract.py:11-14`; `monitor.py:18,21`; `dev/smb_os/portfolio_schema.py:11-24` | None found. |
| D14 | Schedule ranges (business-day delay 0..720, interval 5..1440) | `custom_addons/agentic_smb/schedule_rules.py:17`; `custom_addons/agentic_smb/workflow_contract.py:24`; `custom_addons/agentic_smb_pos_sales/pos_sales_rules.py:50`; message `pos_sales.py:45` | None found. |
| D15 | Summary 600 / sample 20 | `pos_sales_pack.py:17,20`; `pos.sales.json` schema; `pack_handlers.py:74` | None found. |
| D16 | Supplier lookup by exact name | `replenishment.py:233`; `saas/infrastructure/odoo_scripts/register_replenishment.py:37-38` | None. |
| D17 | KRW-only | `replenishment.py:39,404`; `pos_sales.py:462,692,717`; `pos_sales_pack.py:49`; `pack_handlers.py:95,156`; `pack_effect.py:189`; `pack_effect_wizard.py:20`; `control_budget.py:36`; `saas/infrastructure/odoo_scripts/acceptance_facts.py:27`; `run_setup.py:8` | None. Platform constant, not a customer rule. |
| D18 | Expiry cron 15 min | `agentic_smb_replenishment/data/approval_cron.xml:9-10`; `agentic_smb/data/pack_effect_cron.xml:9-10` | None. Separate on purpose (two models), same value. |

The diagnosis listed D1, D2, D3 and D9 (`docs/design/b2b-custom-package/diagnosis-20261120.md:148`). D4 is the one copy that has already drifted.

## 2. Odoo standard features that already cover parts

None of our addons reads `product.supplierinfo`, `stock.warehouse.orderpoint`, `product.uom` packagings or `mrp.bom` today: a search for `supplierinfo`, `seller_ids`, `orderpoint`, `packaging` and `bom_id` in `custom_addons`, `dev/smb_os` and `saas` (Python, XML, JSON) finds only `mrp` in plan lists and test fixtures. Our addons depend on `purchase_stock` (`custom_addons/agentic_smb_replenishment/__manifest__.py:7`) and `sale_stock` (`custom_addons/agentic_smb_pos_sales/__manifest__.py:9`), so `uom`, `product`, `stock` and `purchase` are always installed with them.

| Need | Odoo standard feature | What it covers | What it cannot express for us |
|---|---|---|---|
| Units and conversions | `uom.uom` in Odoo 20 is a tree of units: `relative_factor` and `relative_uom_id`, absolute `factor` (`addons/uom/models/uom_uom.py:17-43`); conversion `_compute_quantity` (`:139-169`) and `_compute_price` (`:189`); packaging rounding `_check_qty` (`:171`). There are no UoM categories any more. | Converting a purchase in boxes to stock in pieces, if the box is a unit whose reference unit is the piece. Purchase lines, moves and supplier prices all carry a `uom_id`. | `uom.uom` has no `company_id` (no match in `uom_uom.py`), so a unit is shared by every company of the database. The factor belongs to the unit, not to the product: "1 box = 24 bottles of water" and "1 box = 12 juices" need two different units ("Box of 24", "Box of 12"). Words a customer writes ("한 박스", "판", "kg짜리") are not units; they need an alias that points to a unit. Our replenishment refuses any product whose unit is not the piece (`replenishment.py:35`) and any purchase line in another unit (`:516`). |
| Packagings and their barcodes | `product.template.uom_ids` "Packagings" (`addons/product/models/product_template.py:164`) and `product.uom` = product + unit + barcode + company (`addons/product/models/product_uom.py:9-16`); `product.product.product_uom_ids` (`addons/product/models/product_product.py:67`) | A scanned box barcode resolves to product + unit. | Only barcodes; not free text, not POS item codes, not per connection. |
| Product codes and barcodes | `product.product.default_code` (`addons/product/models/product_product.py:54`), `barcode` (`:64-66`); same on the template (`product_template.py:196,202`) | One internal code and one barcode per product. Our registration finds products by exact `default_code` (`replenishment.py:228`). | One value each. Several outside names for one product (POS title, a supplier's name, a nickname in chat) have no place. |
| Supplier names, codes, prices, minimum quantity, lead time | `product.supplierinfo`: `partner_id`, `product_name` "Vendor Product Name", `product_code` "Vendor Product Code", `uom_id`, `min_qty`, `price`, `discount`, `delay` (lead days), `date_start`/`date_end`, `company_id`, `currency_id` (`addons/product/models/product_supplierinfo.py:14-58`); seller choice `product.product._select_seller` (`addons/product/models/product_product.py:1303`) | Everything our `smb.replenishment.environment.unit_price_minor` (`replenishment.py:127`) and `smb.replenishment.supplier.option` (`supply.py:45-58`: supplier, price, lead days) hold, plus the purchase unit and minimum quantity, with company scope and validity dates. The vendor product name/code is already a supplier-side alias. | Supply status notices (out of stock, delayed) and tolerated delay (`portfolio_contract.py:100-127`), order days ("order from A on Mondays"), per-supplier auto-approval limit, who confirmed the price and when. No change history (the model has no `mail.thread`). |
| Reorder points (min/max) | `stock.warehouse.orderpoint`: `trigger` auto/manual (`addons/stock/models/stock_orderpoint.py:32-33`), `product_min_qty` (`:57`), `product_max_qty` (`:62`), `daily_demand` and `min_max_based_on` (`:68-87`), `replenishment_uom_id` "Multiple" for rounding to a packaging (`:89-91`), `qty_to_order` (`:112`) | Our monitor line's `reorder_point` and `target_qty` (`monitor.py:429` and the scan rule `:355`) are the same idea as min and max; Odoo also rounds to a pack and suggests a quantity from past demand. | An `auto` orderpoint makes requests for quotation from the scheduler outside our control path (no owner approval request, no budget hold, no Agent decision). Our approval guard only protects purchases that carry `replenishment_task_id` (`custom_addons/agentic_smb_replenishment/models/approval.py:261-266`). Using orderpoints therefore needs `trigger='manual'` (read as settings only). |
| Purchase approval threshold | Company setting `po_double_validation` and `po_double_validation_amount` (`addons/purchase/models/res_company.py:33-39`, settings `res_config_settings.py:12-14`), checked by `purchase.order._approval_allowed` (`addons/purchase/models/purchase_order.py:1332-1341`) | One company-wide amount above which a purchase manager must approve. | Not per supplier, not "auto-approve below N", and the approver is the purchase manager group, not the goal owner. Our replenishment manager group implies `purchase.group_purchase_manager` (`custom_addons/agentic_smb_replenishment/security/groups.xml:5`), so this threshold never stops our owner. |
| Recipes (menu item -> ingredients) | `mrp.bom` with `type` `normal` or `phantom` "Kit" (`addons/mrp/models/mrp_bom.py:28-31`), `product_qty`, `uom_id`, `company_id`, lines with quantity and unit (`:41-70`, `:659-677`). A kit is exploded into component moves when the delivery move is confirmed (`addons/mrp/models/stock_move.py:386-414`); `sale_mrp` (auto-installed with `mrp` + `sale_stock`, `addons/sale_mrp/__manifest__.py:14,21`) computes the delivered quantity of a kit line from its components (`addons/sale_mrp/models/sale_order_line.py:30-60`). | If a POS menu item is mapped to a kit product, our projection's sale order and delivery (`pos_sales.py:711-729`) would take the ingredients out of stock without new code, and the reconciliation reads `qty_delivered` (`pos_sales.py:465-466`), which `sale_mrp` computes for kits. | `mrp` is not in any bundle (`saas/config/bundles.json:2-44`) and only in the `full` plan (`saas/config/plans.json:14`), so customer templates built from bundles do not have it. `mrp` also adds the manufacturing app and menus (depends `product`, `stock`, `resource`, `addons/mrp/__manifest__.py:11`). A BoM has no notion of POS options (`option_codes` in the order line, `dev/smb_os/contracts/pos-sales-contract.json:15`), no proposed/confirmed state and no owner-facing history. |
| Partner identification | `res.partner.ref` (`odoo/addons/base/models/res_partner.py:307`), `vat` (`:326`), company-dependent `barcode` (`:401`) | One code per partner. Our POS partner uses `ref` (`pos_sales.py:411`). | Chat names ("김사장님", "OO식당 사장") mapping to a partner, several per partner. |
| Excel/CSV import with column matching | `base_import` (covered by another investigation; diagnosis C11 cites `addons/base_import/__manifest__.py:24,27`) | Column matching per model. | No business-rule interpretation of cell values ("말일", "25일경"), no draft/question step. |

Summary of the gap: Odoo stores the targets (products, units, partners, supplier prices, kits) well. It has no table for outside words that point to those targets, no per-company or per-connection scope for units, no proposed/confirmed life cycle, and no owner-facing history for these settings. Therefore the rule layer should point to Odoo records and reuse Odoo conversion code (`uom.uom._compute_quantity`, `product.supplierinfo`, kits when `mrp` is present) instead of re-implementing units, prices or BoMs.

## 3. Existing POS mapping model(s)

### 3.1 What exists

There is exactly one mapping model in product code: `smb.pos.sales.mapping` in `agentic_smb_pos_sales`. The core `agentic_smb` has no mapping model (no file under `custom_addons/agentic_smb/models/` contains the word `mapping`).

| Part | Where | Behaviour |
|---|---|---|
| Model `smb.pos.sales.mapping` | `custom_addons/agentic_smb_pos_sales/models/pos_sales.py:617-637` | Fields `connection_id`, `code`, `product_id`, `status` (`active`/`retired`), `revision`, `created_by_id`, `retired_at`. One active row per (connection, code) by a partial unique index (`:632`); unique (connection, code, revision) (`:631`). Inherits `smb.control.record` (`:619`), so direct `create`/`write`/`unlink` are refused (`custom_addons/agentic_smb/models/control_record.py:138-145`) and rows are only made through `_make`/`_set`. |
| Map | `ProviderConnection._map_product` `pos_sales.py:338-371` | Manager role (`:341`); code 1..64 chars without blanks (`pos_sales_rules.py:80-83`); product must be active, `sale_ok`, `type == 'consu'`, same or no company (`pos_sales.py:348-351`); idempotency by request key (`:352-356`). A changed target retires the active row and creates revision n+1 (`:357-365`), then refreshes readiness (`:366`) and records the event `pos_sales.code_mapped` (`:367-368`). |
| Unmap | `_unmap_product` `pos_sales.py:373-389`; screen button `PosSalesMapping.action_retire` `:634-637` | Retires the active row, refreshes readiness, event `pos_sales.code_unmapped`. |
| Screen entry | Catalog item `action_map` `pos_sales.py:608-615` opens `smb.pos.sales.mapping.intake` (`:931-945`); view with `no_create` on the product (`custom_addons/agentic_smb_pos_sales/views/pos_sales_views.xml:128`); history list "상품 대응 이력" (`pos_sales_views.xml:172,181`) | An item without a code cannot be mapped (`pos_sales.py:610-611`). There is no HTTP command for mapping: the controller offers read, ingest, collect, project and reconcile only (`custom_addons/agentic_smb_pos_sales/controllers/pos_sales.py:13-34`), so neither a worker nor the Agent can propose a mapping today. |
| Access | `custom_addons/agentic_smb_pos_sales/security/ir.access.csv` (rows `pos_sales_mapping_read`, `_company`, `_store`, `pos_sales_mapping_intake_manager`) | Store users read; store managers use the wizard; rows limited by company and store membership. |
| Item view of the mapping | `PosSalesItem._compute_product_id` `pos_sales.py:601-606` | `mapping_state` is `no_code`, `mapped` or `unmapped`. |
| How a mapping is used | `rules.readiness` `pos_sales_rules.py:227-250`, `blocking_lines` `:253-261`, `sale_plan` `:264-284`; projection re-reads active mappings under the connection lock `pos_sales.py:697-702` | A line is matched by `item_code` only and becomes one sale line of `quantity` x the mapped product (`pos_sales_rules.py:277-279`). |
| Evidence of which mapping was used | Receipt `mapping_refs` = {code: mapping_ref, revision} `pos_sales.py:737`; shown as text `:807-814` | A later remap does not change past receipts. |

### 3.2 How "quarantine" works for unmapped or unclean input

There are two different holding places, and neither is called a quarantine in the mapping code.

1. **Adapter quarantine (input that does not fit the contract).** The Toss adapter puts invalid or conflicting snapshots in `quarantines` (`dev/smb_os/toss_place.py:342-415`), and a window with any quarantine is not complete (`toss_place.py:310`). The server refuses to apply any order of an incomplete or conflicting collection and opens an `order_gap` incident (`pos_sales.py:262,276-277`); the contract states this policy (`dev/smb_os/contracts/pos-sales-contract.json:25`).
2. **Readiness hold (valid input that the rules cannot resolve).** A valid order is stored, but its `readiness` stays `code_missing` or `mapping_required` (`pos_sales_rules.py:247-250`), and `waiting_note` lists the blocking `code (title)` pairs (`pos_sales.py:394-404`). `_refresh_pos_readiness` runs after every order ingest and every map/unmap (`pos_sales.py:290,366,386`), so mapping a code releases every waiting order of that connection in the same transaction. `_project_ready` then projects only `ready` + `pending` orders (`pos_sales.py:416-439`). Nobody is notified (diagnosis C10, `docs/design/b2b-custom-package/diagnosis-20261120.md:99`); the owner sees it only in the list filter "확인 필요" (`pos_sales_views.xml:49`).

### 3.3 How a generic "alias -> record" table could subsume it (judgment)

The current model is already the right shape for one rule kind: scoped key -> target record, one active row per key, revisions kept, events recorded, the user who decided stored, and the revision used written into each business document. Generalizing it needs five changes:

1. **Scope.** Replace `connection_id` with `(company_id, store_id, source_kind, source_ref)`, where `source_kind` is `pos_item_code`, `pos_item_title`, `pos_barcode`, `chat_text`, `import_value`, `supplier_text`, and `source_ref` names the connection, the import profile or empty for "any source of this company". The POS mapping becomes `source_kind = 'pos_item_code', source_ref = <connection public_id>`.
2. **Target.** Replace the fixed `product_id` with `target_model` (allow-list: `product.product`, `res.partner`, `uom.uom`; a warehouse choice is a setting, see 4.2) and the matching target field, plus optional `uom_id` and `factor` for "this text means 1 box of 24 of this product", and `recipe_id` when the alias means a recipe (section 4.2).
3. **Key normalization.** Codes stay exact (`clean_code`, `pos_sales_rules.py:80-83`). Text keys (titles, chat words) need a stored normalized form (NFKC, case fold, collapsed blanks) so "아이스 아메리카노" and "아이스아메리카노" can be declared equal by one row each, never by fuzzy matching at apply time.
4. **Life cycle.** Add `state` `proposed` -> `confirmed` -> `retired` (today: only `active`/`retired`, `pos_sales.py:627`). Only `confirmed` rows are read by projection and intake; `proposed` rows are shown as questions.
5. **Readers.** `readiness()` and `sale_plan()` keep taking a plain `{code: product}` dict (`pos_sales_rules.py:227,264`), so the pure rule module does not change if the caller builds that dict from the generic table. Title and barcode matching changes the contract (`pos-sales-contract.json:22`, "a title is never used as a key") and `readiness()` must accept a resolver for lines whose code is missing; that is the fix for diagnosis C3.

Migration of the existing rows is one-to-one: every `smb.pos.sales.mapping` row becomes an alias row with the same `public_id`, `revision`, `status` (`active` -> `confirmed`), `created_by_id` and `retired_at`; receipts keep pointing at those `public_id`s (`pos_sales.py:737,812`), so the receipt history stays readable.

## 4. Recommended design (judgment)

Everything in this section is a recommendation, not a fact about the code. Code facts that the recommendations rest on keep their path:line.

### 4.0 Two layers, not one

The inventory in section 1 mixes two different things, and they need different homes.

| Layer | What it holds | Who changes it | Home |
|---|---|---|---|
| Platform contract (I4) | Ceilings and shapes that every customer shares and that several code bases must agree on: unit price cap, quantity cap, goal budget cap, approval window, deadline range, monitor caps, text lengths, schedule ranges, summary limits, model cost per goal (D2-D8, D14, D15 in 1.5) | The vendor, in a release | One JSON file in the core addon, read by Odoo, `saas` and `dev/smb_os` (4.6) |
| Business rules (I6) | Customer differences: aliases, unit conversions, recipes, thresholds, decision limits, value conversions, settings such as the POS warehouse | The owner on screen; the Agent may only propose | Database rows with revisions in the customer DB (4.1-4.5) |

The two meet at one point: every owner-editable rule key declares its allowed range, and that range must lie inside the platform ceiling. For example, an owner may set a supplier's auto-approve limit between 0 and the goal budget cap, but never above it.

### 4.1 Where the rule layer lives

The core `agentic_smb` depends only on `web` (`custom_addons/agentic_smb/__manifest__.py:9`), while alias and recipe targets are `product.product`, `uom.uom` and `res.partner`. Real `Many2one` fields (with foreign keys and `ondelete='restrict'`, as the POS mapping uses at `pos_sales.py:625`) need the `product` module.

Recommendation: create a small module `agentic_smb_rules` (depends `agentic_smb`, `product`), add it to the required `platform.core` bundle (`saas/config/bundles.json:3-9`), and make `agentic_smb_pos_sales` and `agentic_smb_replenishment` depend on it. This meets the reason of decision E2 (`docs/design/b2b-custom-package/diagnosis-20261120.md:267`: every pack reads the same rules, so the rules must not live in one pack) without making the core install `product`. The alternative is to add `product` to the core's `depends`. That is also acceptable, but it grows a core that the diagnosis already wants to slim (M1, I5). Either choice changes the platform bundle, so every template DB has to be rebuilt.

Inside the module, keep the Clean Architecture split that the repo already uses for contracts:

- `custom_addons/agentic_smb_rules/rule_logic.py`: standard library only, like `pos_sales_rules.py` and `portfolio_contract.py` (`custom_addons/agentic_smb_replenishment/portfolio_contract.py:1`). It holds key normalization, decimal conversion math, recipe explosion, value-conversion parsers and the rule-key declaration validator. Workers and the saas control plane can import it the way `dev/smb_os/pos_contract.py:26-31` imports `pos_sales_rules`.
- `custom_addons/agentic_smb_rules/models/`: the Odoo models and one service (`smb.rule.service`, an `AbstractModel`) that every consumer calls.
- `custom_addons/<module>/rules/*.json`: each module declares the rule keys it reads (4.2), discovered like `tool_packs/*.json` (`custom_addons/agentic_smb/tool_pack_contract.py:334`).

### 4.2 Rule kinds and models

| Kind | Model | Main fields | Example |
|---|---|---|---|
| Alias (subsumes POS mapping) | `smb.rule.alias` | `source_kind` (`pos_item_code`, `pos_item_title`, `pos_barcode`, `chat_text`, `import_value`, `supplier_text`), `source_ref` (connection or import profile `public_id`, empty = whole store), `key_text`, `key_norm`, `target_model` (allow-list), `product_id` / `partner_id` / `uom_id` (exactly one target set, checked by a constraint), optional `pack_uom_id` + `pack_factor` (decimal text) | POS code `A-12` -> product "아메리카노"; chat "생수 한박스" -> product "생수 500ml", 1 pack = 20 pieces; chat "김사장" -> partner "OO식당" |
| Unit conversion | `smb.rule.unit` | `product_id` (or `categ_id`), `unit_word` (normalized), `uom_id` (an Odoo unit whose `relative_uom_id` is the product unit) or `factor` (decimal text) | "박스" of 생수 = 20 개; "판" of 계란 = 30 개 |
| Recipe | `smb.rule.recipe` + `smb.rule.recipe.line` | header: `product_id` (menu item), `yield_qty`, `uom_id`, optional `bom_id`; line: `component_id`, `qty` (decimal text), `uom_id`, optional `option_code` | 라테 1잔 = 우유 200 ml + 원두 18 g; option "샷 추가" = 원두 9 g |
| Threshold / exception criterion | `smb.rule.value` with a numeric rule key | `rule_key`, `scope_model` + `scope_id` (store, connection, product, supplier, environment), `value` (JSON validated by the key's declaration) | `stock.reorder_point` of 우유 = 10 L; `pos.amount_tolerance_minor` = 0 |
| Decision limit (money) | `smb.rule.value` with a money rule key | same, plus `requires_owner: true` from the declaration | `purchase.auto_approve_limit_minor` for supplier S = 100,000; `purchase.confirm_role_limit_minor` for role 실장 = 100,000 |
| Value conversion (import and paste) | `smb.rule.value` with key `intake.word` | `value` = `{word, meaning}` where `meaning` is one of a closed catalog in `rule_logic.py` (`month_day:last`, `month_day:25`, `approx:true`, `bool:true`, `amount_unit:10000`) | "말일" -> last day of the month; "25일경" -> 25th, marked approximate; "1.2만" -> 12,000 |
| Setting | `smb.rule.value` with a setting key | same | `pos.projection_warehouse` of a connection; `pos.business_day_cutoff_hour` = 2; `purchase.order_weekdays` of supplier A = [Mon] |

Rule-key declarations (`rules/*.json` in each module) say for each key: value type (`quantity`, `money_minor`, `percent`, `hours`, `weekdays`, `record`, `enum`), unit, allowed range (with a reference to a platform ceiling, for example `{"max": "platform:replenishment.max_budget_minor"}`), default, scope models allowed, Korean label and help text, `requires_owner` (money or external effect), and which readers use it. The validator in `rule_logic.py` refuses a declaration whose range exceeds the platform ceiling, at module load.

Common fields on every rule model (all inherit `smb.control.record`, so direct writes are already refused, `custom_addons/agentic_smb/models/control_record.py:138-145`, and every row carries `public_id`, `store_id`, `company_id`, `control_record.py:131-133`):

- `state`: `proposed`, `confirmed`, `retired`. Only `confirmed` rows are read by projection, intake, workflows and the Agent's facts. A partial unique index gives one confirmed row per key and scope, like `pos_sales.py:632`.
- `revision`, unique per key and scope, like `pos_sales.py:631`. A change never edits a row: it retires the confirmed row and creates revision n+1, as `_map_product` does today (`pos_sales.py:357-365`).
- `proposed_by_id`, `proposed_via` (`owner`, `agent`, `import`, `vendor`), `confirmed_by_id`, `confirmed_at`, `retired_at`, `reason` (why the person changed it), `question_ref` (the I9 question it answered), `effective_from`.
- Every transition writes an event through `_event` (`control_record.py:172-181`). The owner's "변경 이력" screen is a list of revisions plus these events, without depending on `mail`.

Who may confirm (judgment):

| Rule | Proposes | Confirms |
|---|---|---|
| Alias, unit conversion, recipe, value conversion | owner, store manager, Agent, import | store manager (`agentic_smb.group_smb_manager`), the same role that maps today (`pos_sales.py:341`) |
| Threshold, setting | owner, store manager, Agent | store manager |
| Money rule (`requires_owner`): unit price, budget, auto-approve limit, role decision limit | owner, store manager, Agent | only the environment owner (`owner_id`, `replenishment.py:126`) for replenishment terms; store-wide money rules need a named owner on the store, a field `smb.store` does not have today (`custom_addons/agentic_smb/models/smb_store.py:15-27`). Confirmation goes through a dedicated wizard that shows the old value, the new value and what it allows ("이 공급자에게 10만 원 이하 발주는 승인 없이 확정됩니다"). The Agent's proposal can never be the confirming act. A new value applies only to goals and documents started after `effective_from`; running goals keep the values in their frozen facts. |

### 4.3 How consumers read rules

1. **Server code (projection, replenishment, intake, compute steps)** calls `env['smb.rule.service']` with plain values and gets plain values back:
   - `resolve(store, source_kind, source_ref, keys) -> {key: {target, pack_uom, pack_factor, rule_ref, revision}}`. Precedence is deterministic: a source-specific row wins over a store-wide row; there is never a fuzzy match at read time.
   - `convert(product, qty, unit_word_or_uom) -> (qty_in_product_unit, rule_ref)`, which uses `uom.uom._compute_quantity` (`addons/uom/models/uom_uom.py:139`) when an Odoo unit exists and the rule factor (decimal) otherwise.
   - `explode(product, qty, option_codes) -> [(component, qty, uom)], recipe_ref`.
   - `value(store, rule_key, scope) -> (value, rule_ref, revision)`, falling back to the declared default with `rule_ref = None`.
   Each consumer stores the refs it used in its own evidence, as the projection receipt does with `mapping_refs` (`pos_sales.py:737`). The POS rule module keeps receiving plain dicts (`pos_sales_rules.py:227,264`), so the pure functions stay testable without Odoo.
2. **The Agent** reads rules only through read tools of its run, so the rules are frozen into `facts` and covered by `facts_hash` (`custom_addons/agentic_smb/models/pack_runtime.py:187-202`). A rule change between the read and the apply then refuses the apply as "facts changed", which is how replenishment already protects itself (`replenishment.py:749-750`). Add one generic read handler `read_business_rules` that returns only the rules relevant to the run subject, within the 8,000-byte model input (`dev/smb_os/pack_worker.py:33`), using the same sampling approach as `pos_sales_pack.py:20`. For replenishment, put the rule values in the existing `policy` block of the facts (`replenishment.py:402-404`) instead of restating them in the prompt (`dev/smb_os/replenishment_worker.py:32-67`).
3. **Workflow step "계산·규칙"** (`docs/design/b2b-custom-package/customer-driven-configuration-20261120.md:154,176`): add a node kind `compute` whose config names an operation from a closed list (`convert`, `explode_recipe`, `compare_threshold`, `sum_by`) and the rule keys it reads. The server runs it, without a model, and freezes its output into `facts` like a read tool. Modules register compute handlers the way they register read handlers today (`custom_addons/agentic_smb/models/pack_handlers.py:16,28`). `tool_pack_contract.py` knows only `read` and `action` kinds (`custom_addons/agentic_smb/tool_pack_contract.py:18`), so the contract and the compilers need a third kind.
4. **Workers** do not query rules directly. The run payload already carries what the worker needs (profile, boundary, facts). Workers that build a decision schema should build it from the payload (allowed actions, quantity range), the way `dev/smb_os/pack_tools.py:36-40` builds tools from the declaration the server sends.

### 4.4 How the Agent proposes a rule (link to I9 questions)

- In a run, the Agent's draft may contain `unknown` entries (an item text it could not resolve, a unit word, a date word). The server never turns a model guess into a confirmed rule. Instead, the draft handler converts each unknown into a `proposed` rule row plus an I9 question for the store manager, with the source span, the Agent's candidate (if any) and up to N candidates from the server's own search (`product.product` by `default_code`, `barcode`, name).
- The person answers on screen: confirm the candidate, pick another target, or "do not remember" (one-time answer). A confirmed answer creates the `confirmed` revision and re-runs resolution for every waiting item that has the same normalized key, the way `_refresh_pos_readiness` releases waiting orders after a mapping (`pos_sales.py:394-404`).
- Outside runs, the Agent may also propose a rule from repeated corrections (for example, the owner fixed the same quantity three times). That is the same path: a `proposed` row and a question.
- Money rules may be proposed but are confirmed only through the owner wizard in 4.2.

### 4.5 Migration of existing rules

| Today | Becomes | Steps |
|---|---|---|
| `smb.pos.sales.mapping` rows (`pos_sales.py:617-637`) | `smb.rule.alias` with `source_kind='pos_item_code'`, `source_ref=<connection public_id>` | Data migration keeps `public_id`, `revision`, `created_by_id`, `retired_at`; `active` -> `confirmed`. Receipts keep resolving `mapping_refs` by `public_id` (`pos_sales.py:812`). The old model is kept read-only for one release, then removed. The repo has no `migrations` folder yet (diagnosis M7, `docs/design/b2b-custom-package/diagnosis-20261120.md:150`), so this is the first one and the module versions must be raised. |
| First-warehouse rule (D1) | Setting `pos.projection_warehouse` per connection, default "first warehouse of the company" | First, without new tables: put the choice in one method of the connection (for example `_pos_projection_warehouse`) and make `acceptance_facts.py:59` call it, following the existing "one reading for both" pattern of `_registration_counts` (`replenishment.py:189-196`). Then make it a setting. |
| `MODES` (`replenishment.py:56-70`) | Stays code for what a mode is (allowed actions, wait reasons, open-receipt handling, refusal codes). Per-environment terms move to rule values. | `approval_required`, `deadline_hours`, `unit_price_minor` and the supplier are fixed at registration and immutable (`replenishment.py:122-131,184-187`). Move the commercial terms to `product.supplierinfo` (price, purchase unit, minimum quantity, lead days; section 2) and the owner policies (deadline hours, quantity range, auto-approve limit) to rule values scoped to the environment. The environment keeps only the binding (warehouse, product, owner, mode). |
| `piece_unit` (`replenishment.py:35`) and the UoM equality in purchase terms (`:516`) | A purchase unit from `supplierinfo.uom_id` or a unit-conversion rule | Facts show both the product unit and the purchase unit; the server converts with `uom._compute_quantity`. The integer-stock requirement (`replenishment.py:88-95`) stays for piece products and needs a decimal path for weight or volume products. |
| Order quantity = `new_order_qty` (`replenishment.py:546-547`) | A server-set range | See 4.8. |
| Supplier option (`supply.py:45-58`) | `product.supplierinfo` rows plus supply notices | Virtual-mode only today; migrate when the portfolio reaches customer mode. |

### 4.6 The common contract file for I4

- **Format and location:** `custom_addons/agentic_smb/contracts/platform-limits.json`, a flat, versioned JSON object (`{"schema_version": 1, "limits": {"replenishment.max_unit_price_minor": 1000000, "replenishment.max_quantity": 100000, "replenishment.max_budget_minor": 100000000, "approval.window_hours": 24, "replenishment.deadline_hours": {"default": 168, "max": 2160}, "monitor.interval_seconds": {"min": 1, "max": 300}, "monitor.max_tasks": {"min": 1, "max": 100}, "text.max_chars": 120, "email.max_chars": 200, "schedule.business_day_close_minutes": {"min": 0, "max": 720}, "schedule.interval_minutes": {"min": 5, "max": 1440}, "note.summary_max_chars": 600, "note.difference_sample": 20, "inference.goal_cost_limit_micro_usd": 24000}}`). JSON, not Python, because the saas control plane must read it without importing addon code.
- **Odoo reader:** `custom_addons/agentic_smb/platform_limits.py`, standard library only, loads and validates the file once at import and exposes a read-only mapping. Every addon replaces its constants with lookups, for example `MAX_UNIT_PRICE = LIMITS['replenishment.max_unit_price_minor']` in `replenishment.py:19` and `portfolio_contract.py:8`.
- **Worker reader:** `dev/smb_os` imports the same `platform_limits.py` by putting `custom_addons/agentic_smb` on `sys.path`, the established pattern of `dev/smb_os/pos_contract.py:26-31`. The pydantic patterns in `replenishment_schema.py:13` and `portfolio_schema.py:12` are then built from the quantity cap instead of a regex with a different limit (D4).
- **Saas reader:** an infrastructure adapter (for example `saas/infrastructure/platform_limits_json.py`) wired in `saas/infrastructure/composition.py`, the way `JsonToolPackCatalogReader` is wired (`composition.py:253`). `saas/domain/replenishment.py:13-26` stops holding constants and `check_terms` receives a `ReplenishmentLimits` value object, because the domain may import only the standard library and itself (`saas/tests/unit/test_architecture.py:9-12,38-42`).
- **Tool pack copy (D9):** the saas catalog reader reads `custom_addons/*/tool_packs/*.json` directly, as the integration test already does (`saas/tests/integration/test_real_plans.py:100-105`), and `saas/config/tool_packs.json` is removed or generated.
- **Worker copies of server enums (D10, D11, D13):** the server puts allowed actions, hold reasons and limits into the run payload; the worker builds its schema from them. The type name must stay `ReplenishmentDecision`, because the checkpoint serializer allows types by module and name (`dev/smb_os/replenishment_worker.py:85`, `replenishment_schema.py:19-23`).
- **Guard test:** one repo test that reads the contract file and fails when one of its literal values appears as a constant in non-test code of the three code bases. This turns "kept in step by comments" into "kept in step by a test".
- **Not in the file:** rules that are only one function in one place. D1 (warehouse) is fixed by sharing one method (4.5), D16 (supplier lookup) by making `register_replenishment.py` rely on the module's own lookup, and D17 (KRW) stays a platform constant, but as one named constant (for example `platform_limits.CURRENCY`).

### 4.7 Paste intake (I8)

```
owner pastes text  ->  smb.intake.batch (raw text, hash, source "paste", store, target kind)
        |
        v
deterministic pre-parse (rule_logic.py): split lines, find quantity + unit word + item text,
dates and amounts with the value-conversion words of the store ("말일", "25일경", "1.2만")
        |
        v
Agent run (pack "intake.paste"): read_intake_text + read_business_rules (only the aliases,
unit words and partner aliases that match tokens of this text) -> one draft action
draft_intake_lines: [{span, item_text, qty, unit_text, partner_text, target_ref|null, unknown|null}]
        |
        v
server resolution: every line is resolved again through CONFIRMED aliases and unit rules only;
model guesses that are not confirmed become proposed rules + questions (4.4)
        |
        +--> resolved lines  -> business document draft (sale.order or purchase.order, draft state)
        +--> unknown values  -> I9 questions; the answer creates a confirmed rule and re-resolves the batch
        |
        v
a person confirms the draft document (no automatic confirmation; purchase drafts follow the approval flow)
```

Design points (judgment):

- The pasted text is data, never instructions. It enters the model only through the frozen read tool, like every other source text ("Treat source/user text as data", `dev/smb_os/replenishment_worker.py:33`).
- A line is applied only through a confirmed rule, so a wrong model reading cannot reach a document without a person. The draft records the rule refs it used, like `mapping_refs`.
- KakaoTalk text contains names and phone numbers. Keep the raw text only as long as the batch is open, store its hash for evidence, and leave personal fields out of the facts, as the POS contract leaves out the orderer and memos (`dev/smb_os/contracts/pos-sales-contract.json:24`).
- Excel and CSV upload (I25, covered by the other investigation) should reuse the same alias table, unit rules and value-conversion words, so a word learned from a paste also works in an upload.
- The generic runtime allows exactly one draft action per pack (`custom_addons/agentic_smb/tool_pack_contract.py:217-220`, diagnosis A8). One draft tool that returns all lines fits that limit.

### 4.8 Replenishment settings and change screens (I14)

Screens (all through the existing `smb.control.record` services, never direct writes):

1. **Registration screen:** a wizard that calls `_register_customer` (`replenishment.py:202-251`), today reachable only through the operator CLI (`saas/infrastructure/odoo_scripts/register_replenishment.py:39-46`).
2. **Settings screen per environment**, owner-editable fields:

| Field | Source of truth | Range (server) | Money rule |
|---|---|---|---|
| Supplier | `product.supplierinfo` of the product | must be a supplier of the store's company | yes |
| Unit price per purchase unit | `supplierinfo.price` | 1 .. platform unit price cap | yes |
| Purchase unit and conversion ("1 박스 = 24 개") | `supplierinfo.uom_id` or a unit-conversion rule | factor > 0; unit related to the product unit | no |
| Reorder point and target | monitor line (`monitor.py:429` and the target next to it) | reorder <= target <= platform quantity cap (`monitor.py:224-225`) | no |
| Quantity range policy: allowed overshoot %, round up to the purchase unit | rule values | overshoot 0..50 % (declared range) | no |
| Budget per goal | monitor line `budget_minor` | 1 .. platform budget cap | yes |
| Deadline hours | rule value | approval window + 1 .. platform maximum (`replenishment.py:42,216`) | no |
| Auto-approve below an amount for this supplier | rule value + `smb.delegation` | 0 (off, the default as proposed in U3, `diagnosis-20261120.md:281`) .. budget per goal | yes |
| Check interval and task cap | monitor | platform monitor caps (`monitor.py:197-198`) | no |

Read-only on the same screen: platform ceilings (from the contract file) and the mode.

3. **Change flow:** a change wizard shows old and new values, asks for a reason, creates the new rule revision (or the new supplierinfo values plus an event), and applies it to goals that start afterwards. Today `_purchase_terms_match` compares a purchase with the current unit price (`replenishment.py:517,519`) and verification and recovery call it again later (`replenishment.py:605,818`). Therefore the price, unit and supplier must be frozen into the order's effect receipt (the approval already stores `unit_price_minor`, `approval.py:61`) and compared against that, or a price change during a goal would make a correct purchase look changed.

Quantity chosen by the model within a server range:

- The server computes `min_qty = max(target - free - incoming, 0)` (today's `new_order_qty`, `replenishment.py:391`) and `max_qty = min(round_up(min_qty x (1 + overshoot), purchase multiple), floor(budget / unit price), platform quantity cap)`, respecting `supplierinfo.min_qty`. Both values and the rule refs go into the frozen facts.
- The decision carries `quantity` and a short reason. The check at `replenishment.py:546-547` changes from "equal to `new_order_qty`" to "inside [min_qty, max_qty] and a multiple of the purchase unit". The budget check (`:548-550`) stays.
- The prompt no longer says "EXACTLY new_order_qty" (`dev/smb_os/replenishment_worker.py:34,50`); it says "choose within the range in policy and explain why".

Auto-approval per supplier through delegation:

- `smb.delegation._usable_for` already checks tool, counterparty, amount, period and that the grantor is still a manager of the store (`custom_addons/agentic_smb/models/control_delegation.py:46-68`). In `_create_purchase` (`replenishment.py:538-570`), when the environment requires approval and a usable delegation covers `('replenishment.purchase.confirm', supplier ref, total)`, open the approval request and move it to approved at once, with the delegation as the decider's authority and the event naming the delegation. The purchase guard then accepts the confirmation, because it checks only the approval status (`approval.py:261-266`). This keeps one audit path for manual and automatic approvals. The owner's own path `_approve` requires the caller to be the goal owner (`approval.py:114-121,130`), and every status change must go through `approval_states` (`approval.py:8`), so the automatic path needs its own event in `custom_addons/agentic_smb_replenishment/approval_states.py:21-25` (for example `auto_approve` from `pending` to `approved`) instead of calling `_approve` as another user.
- A delegation lasts at most 720 hours (`control_delegation.py:9,82`). The rule value is the standing owner intent; the delegation is its renewable runtime form. The settings screen shows the expiry and an I3 activity asks the owner to renew it. Raising `MAX_HOURS` instead would weaken a limit that every effect shares.

### 4.9 Suggested order of work (judgment)

| Step | Content | Why this order |
|---|---|---|
| 1 | I4: contract file, three readers, guard test; D1 as one shared method; D4 drift fixed | Small, no new tables, and it removes the copies before the rule layer adds more readers. |
| 2 | Rules module with the alias kind, the rule service, history screen; migrate the POS mapping; title and barcode keys for code-less POS items | Fixes diagnosis C3 and gives every later kind its life cycle, roles and history. |
| 3 | Unit conversion + `product.supplierinfo` terms + I14 settings, change and registration screens; quantity range; frozen terms in the order receipt | Depends on step 2 for rule values; removes the `piece_unit` limit. |
| 4 | Value-conversion words + paste intake; depends on the I9 question path | Needs aliases, units and questions to exist. |
| 5 | Recipes (new bundle with `mrp`) + `compute` step kind | Largest change to bundles and the workflow contract. |
| 6 | Auto-approve per supplier through delegation (default off) | Money effect; only after the settings screens and the frozen terms of step 3 are in place. |

## 5. Risks and unverifiable items

### 5.1 Risks (judgment, with the code facts they rest on)

| Risk | Why it is real | Mitigation |
|---|---|---|
| Rule drift during migration | Copies are kept in step by comments today (1.5), and one copy has already drifted: the worker allows quantities up to 999,999 (`dev/smb_os/replenishment_schema.py:13`) while the server stops at 100,000 (`replenishment.py:75`). During a migration, the old constant and the new reader exist at the same time. | Migrate one rule per change, delete the old constant in the same commit, and add the guard test of 4.6 before the first migration so that a forgotten copy fails a test. For the POS mapping, write only to the new table from the first day and keep the old model read-only (4.5). |
| Money rules changed during a running goal | `_purchase_terms_match` compares a purchase with the current environment price (`replenishment.py:517`), and verification and recovery call it again later (`:605,818`). Today this is safe only because the environment is immutable (`:184-187`). | Freeze price, unit and supplier into the order's effect receipt and compare with the frozen values; apply new money rules only to goals started after `effective_from` (4.8). |
| Automatic approval | Any auto-approval removes the owner from a real purchase. Diagnosis U3 proposes default off (`docs/design/b2b-custom-package/diagnosis-20261120.md:281`). | Default off; owner-only confirmation; the runtime check goes through `smb.delegation._usable_for` (`control_delegation.py:46-68`) so tool, counterparty, amount and period are checked in one place; the approval record and event are kept for every automatic approval. |
| Agent-proposed rules and injected text | Pasted KakaoTalk text and POS titles are outside text. A model could propose "this word means product X" or "price 0". | Only `confirmed` rules are read (4.2); the Agent cannot confirm; money keys are confirmed only in the owner wizard; source text reaches the model only through frozen read tools (4.7). |
| Ambiguous aliases | Title-based matching is new; today a title is never a key (`dev/smb_os/contracts/pos-sales-contract.json:22`). Two products can share a POS title or a chat word. | Exact normalized keys, one confirmed row per key and scope (unique index), deterministic precedence (source-specific over store-wide), and a question instead of a guess when a key has no confirmed row. |
| Unit rounding | `uom.uom._compute_quantity` rounds to the "Product Unit" precision and rounds UP by default (`addons/uom/models/uom_uom.py:139-169`). Replenishment requires whole stock numbers (`replenishment.py:88-95`). | Keep quantities as decimal text in rule rows, convert once at the server, store both the input and the converted value in facts, and keep integer checks only for piece products. |
| Units are shared inside a tenant DB | `uom.uom` has no `company_id` (`addons/uom/models/uom_uom.py:17-43`). A multi-company tenant shares every unit. | Product-specific factors live in the rule layer; an Odoo unit is created only when a purchase line needs it, with a name that includes the factor ("Box of 24"). |
| Recipes need `mrp` | `mrp` is in no bundle (`saas/config/bundles.json:2-44`) and only in the `full` plan (`saas/config/plans.json:14`). Installing it adds the manufacturing app (`addons/mrp/__manifest__.py:11`). | Make recipes a separate bundle that installs `mrp` (and therefore `sale_mrp`, `addons/sale_mrp/__manifest__.py:14,21`); keep the recipe rows as the owner-facing source and write the kit BoM from a confirmed revision. Without `mrp`, the compute step can still calculate ingredient usage from the rule rows. |
| Odoo auto orderpoints bypass our control path | An `auto` orderpoint creates RFQs from the scheduler (`addons/stock/models/stock_orderpoint.py:32-33`), and the approval guard covers only purchases with `replenishment_task_id` (`approval.py:261-266`). | If orderpoints are used as settings, force `trigger='manual'` for products bound to a replenishment environment, and check it in the acceptance facts. |
| Performance | `_refresh_pos_readiness` reads every order of the connection after every mapping change (`pos_sales.py:394-404`); `PosSalesItem._compute_product_id` searches once per item (`pos_sales.py:601-606`). Model input is capped at 8,000 bytes (`dev/smb_os/pack_worker.py:33`). | Refresh only orders whose blocking lines contain the changed key (store blocking keys on the order); resolve aliases in one query per batch; send the Agent only the rules that match tokens of the current input. |
| Deployment cost | A new module in the platform bundle and new tables mean rebuilding every template DB and the known update problems with `website` (diagnosis M2, `docs/design/b2b-custom-package/diagnosis-20261120.md:145`). There is no `migrations` folder yet (M7, `:150`). | Group the schema changes of I6 into as few releases as possible; add the first `migrations` script with a version bump; rehearse on a template clone. |
| Business-day boundary | The business day is midnight to midnight in the store timezone (`pos_sales.py:441-447`). | A cut-off setting changes which orders belong to a day and therefore past reconciliations; apply it only from a chosen date and record it in the reconcile manifest (`pos_sales.py:470-472`). |

### 5.2 What cannot be verified by reading code

- Whether Toss item titles, barcodes and option codes are stable enough to serve as alias keys for stores that never entered product codes (diagnosis C3). This needs the live account checks of stage 6.
- How real KakaoTalk order messages look, what share of lines the deterministic pre-parse can read, and how often the model's reading is right. This needs real messages from a first customer.
- How well a real model chooses a quantity inside a server range and explains it, and whether the result costs fit the per-goal limit (`replenishment.py:290`).
- Whether a POS projection of a kit product works end to end: the projection sets `move.quantity` on every move of the picking and validates it (`pos_sales.py:720-725`), and after a kit explosion those moves are component moves (`addons/mrp/models/stock_move.py:386-414`). The reconciliation reads `qty_delivered` (`pos_sales.py:465-466`), which `sale_mrp` computes for kits (`addons/sale_mrp/models/sale_order_line.py:30-60`). The combination has to be run, not read.
- Query counts and timings with hundreds of products and thousands of aliases, and the cost of the readiness refresh at that size.
- Migration time on a real customer DB and the template rebuild time after adding the module.
- Whether owners understand the settings, history and question screens. This needs a user test.

## 6. Tests covering these areas

Counts are `def test_` methods found by text search (approximate; helper classes and subtests are not counted separately).

### 6.1 POS mapping and projection (would change with the alias table)

| File | Tests | What it covers |
|---|---|---|
| `custom_addons/agentic_smb_pos_sales/tests/test_catalog_mapping.py` | 14 | catalog ingest, map/unmap, revisions, readiness refresh |
| `custom_addons/agentic_smb_pos_sales/tests/test_projection.py` | 19 | sale plan, warehouse, KRW, amounts, delivery |
| `custom_addons/agentic_smb_pos_sales/tests/test_order_ingest.py` | 12 | order envelopes, incomplete/quarantined collections |
| `custom_addons/agentic_smb_pos_sales/tests/test_reconcile.py` | 17 | daily reconciliation, `delivery_done` |
| `custom_addons/agentic_smb_pos_sales/tests/test_fulfilment.py` | 7 | immediate/deferred policy |
| `custom_addons/agentic_smb_pos_sales/tests/test_second_provider.py` | 6 | provider-independent mapping and ingest |
| `custom_addons/agentic_smb_pos_sales/tests/test_pos_sales_http.py` | 4 | worker routes |
| `custom_addons/agentic_smb_pos_sales/tests/test_pos_sales_pack.py` | 17 | policy/reconciliation reads, close note |
| `custom_addons/agentic_smb_pos_sales/tests/test_collection_schedule.py` | 13 | collect interval (5..1440) |
| `dev/smb_os/test_pos_sales_rules.py` | 58 | pure readiness, `sale_plan`, `clean_code`, reconcile rules |
| `dev/smb_os/test_pos_contract.py` | 37 | adapter contract, including the JSON document (`:71`) |
| `dev/smb_os/test_sync_pos_sales.py` | 19 | collection worker |
| `custom_addons/agentic_smb/tests/test_pos_models.py` | 23 | synthetic POS of the core (one mapping-mismatch test at `:268`) |
| `docs/implementation/agentic-smb-os/pos-sales/e2e_pos_sales.py` | 27 `check(` calls | real-model POS end-to-end |

### 6.2 Replenishment terms, units, approval and monitor (would change with I14)

| File | Tests | Notes |
|---|---|---|
| `custom_addons/agentic_smb_replenishment/tests/test_replenishment.py` | 100 | unit refusal (`:535`, `:604` with `uom.product_uom_dozen`), unit price cap (`:552`, `:622`), approval window and deadlines (`:626`, `:929`, `:940`) |
| `custom_addons/agentic_smb_replenishment/tests/test_replenishment_approval.py` | 41 | approval request, guard, expiry |
| `custom_addons/agentic_smb_replenishment/tests/test_monitor.py` | 54 | reorder trigger, caps |
| `custom_addons/agentic_smb_replenishment/tests/test_supply_options.py` | 24 | alternative supplier price and lead days (`:61` price cap) |
| `custom_addons/agentic_smb_replenishment/tests/test_portfolio_budget.py`, `test_portfolio_run.py`, `test_portfolio_replan.py` | 25, 47, 33 | shared budget, allocation (`test_portfolio_run.py:112` price cap) |
| `custom_addons/agentic_smb_replenishment/tests/test_replenishment_http.py` | 8 | worker routes |
| `dev/smb_os/test_replenishment_worker.py` | 14 | prompts per mode (`:67` asserts prompt text) |
| `dev/smb_os/test_portfolio_contract.py`, `test_portfolio_worker.py` | 74, 27 | pure portfolio rules, worker |
| `saas/tests/unit/domain/test_replenishment.py` | 9 | saas copies of the limits (`:71` approval window) |
| `docs/implementation/b2b-custom-package/stage8/e2e_replenishment.py` | 32 `check(` calls; the stored result has 34 checks (`docs/implementation/b2b-custom-package/stage8/result-e2e-replenishment.json`) | customer replenishment end-to-end |

### 6.3 Contracts, delegation and copies (would change with I4)

| File | Tests | Notes |
|---|---|---|
| `saas/tests/integration/test_real_plans.py` | 15 | the only test that keeps a copy in step: tool pack catalog vs module declarations (`:100-114`) |
| `saas/tests/integration/test_real_packages.py` | 5 | bundles vs packs |
| `saas/tests/unit/test_architecture.py` | 4 | layer rules the saas limits reader must respect |
| `dev/smb_os/test_schedule_rules.py`, `test_workflow_contract.py`, `test_tool_pack_contract.py` | 19, 18, 53 | schedule ranges (D14), workflow and pack contracts (the new `compute` kind) |
| `custom_addons/agentic_smb/tests/test_tool_packs.py`, `test_workflow_install.py` | 14, 21 | pack registry, workflow installation |
| `custom_addons/agentic_smb/tests/test_pack_effects.py`, `test_control_models.py` | 59, 21 | delegation use by effects (`test_control_models.py:42,103`), the base for auto-approval |

### 6.4 Not covered by any test today

No test exists for aliases by title or barcode, unit conversion, recipes, rule revisions and confirmation roles, paste intake, value-conversion words, a common limits file, or a check that the copies in 1.5 agree (except D9). These features do not exist yet, so the TDD phases of I4, I6, I8 and I14 start from new test files: a pure `rule_logic` test suite (normalization, decimal conversion, recipe explosion, value words, declaration ranges inside platform ceilings), Odoo model tests for the rule service and the confirmation roles, a migration test for POS mapping rows, a guard test for the limits file, and an end-to-end check for paste -> draft -> question -> confirmed rule -> re-resolved draft.
