# Q10. Base bundles (money, work, customer registry), accountant handoff, reservation and recurring billing

Status: complete (6 of 6 sections, 2026-11-20)

Scope: what the Community addons in `C:\Users\aquap\Desktop\odoo` provide for I18 (3 base bundles), I19 (tax-accountant handoff), I22 (reservation, recurring billing), and how to define them in the package system (`saas/`). Read-only code study; nothing was run. All paths are relative to the repo root unless absolute.

## Sections
1. Inventory of Community addons
2. Current bundles and templates
3. Korean specifics visible in code
4. Recommended design (judgment)
5. Risks and what cannot be verified by reading code
6. Tests needed and existing ones to mirror

## Key findings

- `l10n_kr` exists and is rich: 6-digit KR chart, VAT 10% and special purchase taxes, 4 fiscal positions, a 'proof of issuance' field that drives the VAT boxes, and an e-document number field (section 3). It cannot issue or transmit e-tax invoices, and its VAT returns are report definitions that need the Enterprise viewer `account_reports`, which is absent.
- `account` is already pulled by today's `sales.orders` and `purchase.orders` bundles (through `account_payment` and `purchase`), so 'money management' is mostly setup work: load the KR chart, install Korean, check default taxes. No code in `saas/` or `custom_addons/` loads a chart today.
- Community has two ready pieces for the handoff: the monthly work-entry export file in `hr_work_entry` (payroll-provider style, attendance-based when `hr_holidays_attendance` is present) and invoice-level monthly/quarterly/yearly recurrence (`auto_post`). There is no appointment, subscription or payroll module.
- The bundle schema has no `roles` key, setup steps and checks are closed lists in code, declared checks are judged per store, and plan templates all contain POS and stock, so a base-only package copies the core template today.
- Recommended: 7 new bundles without changing existing ones (`money.books`, `accountant.handoff`, `work.attendance`, `customers.registry`, `customers.pipeline`, `billing.recurring`, `booking.reservations`), 3 new setup steps, company-level checks, a ZIP export with a portal grant model for the accountant, and a base template.

## 1. Inventory of Community addons

Existence check (folder `addons/<name>`): present: `account`, `l10n_kr`, `l10n_kr_sale`, `hr`, `hr_attendance`, `hr_holidays`, `hr_work_entry`, `hr_holidays_attendance`, `contacts`, `crm`, `calendar`, `resource`, `sale`, `sale_management`, `sale_crm`, `portal`, `account_payment`, `account_edi`. Absent: `website_appointment`, `appointment`, `calendar_appointment`, `website_calendar`, `sale_subscription`, `sale_temporal` (rental), `account_reports`, `account_asset`, `account_accountant`, `l10n_kr_edi`, any `hr_payroll`. No model whose `_name` contains booking, appointment, reservation or rental exists in `addons/` (grep of `_name = '...booking|appointment|reservation|rental'` returned nothing). `addons/mysubscription` is NOT recurring billing: it is the Odoo Enterprise contract dashboard (`addons/mysubscription/models/mysubscription.py:7-25` reads `database.enterprise_code` and `database.expiration_date`), and it auto-installs (`addons/mysubscription/__manifest__.py:8`).

### 1.1 account (app name 'Invoicing')

- Manifest: `addons/account/__manifest__.py:3` (name 'Invoicing'), depends `base_setup, onboarding, product, analytic, portal, digest` (`:16`). So `account` pulls `portal` with it.
- Who pulls `account` already: `sale` depends on `account_payment` with the comment "-> account, payment, portal" (`addons/sale/__manifest__.py:13`); `account_payment` depends on `account, payment` (`addons/account_payment/__manifest__.py:8`); `purchase` depends on `account` (`addons/purchase/__manifest__.py:10`); `l10n_kr` depends on `account` (`addons/l10n_kr/__manifest__.py:11`). Therefore today's `sales.orders` and `purchase.orders` bundles already install `account` and, for a Korean company, `l10n_kr` (`saas/tests/integration/test_real_plans.py:48-53` asserts that a Korean company adds exactly `l10n_kr` and `l10n_kr_sale`).
- Auto-installed companions seen in the Starter template: `account_edi_ubl_cii`, `account_payment`, `account_qr_code_sepa`, `mysubscription`, `l10n_kr`, `l10n_kr_sale` (`saas/tests/fixtures/installed-starter-kr.json`, module list). `account_edi_ubl_cii` is `auto_install` (`addons/account_edi_ubl_cii/__manifest__.py:33`), `account_qr_code_sepa` too (`addons/account_qr_code_sepa/__manifest__.py:9`).
- Key models: `account.move` (invoices, bills, receipts, entries; `addons/account/models/account_move.py`), `account.move.line`, `account.tax`, `account.journal`, `account.payment`, `account.bank.statement.line`, `account.report` / `account.report.line` / `account.report.expression` (`addons/account/models/account_report.py:46-47, 406, 665`).
- Report engine gap: the report DEFINITIONS are Community models, but the viewer/export engine is the Enterprise module `account_reports`, which this repo lacks. Evidence: `addons/account/models/account_journal_dashboard.py:94` uses `env.ref('account_reports.profit_and_loss', raise_if_not_found=False)` and `:201-209` name actions `account_reports.action_account_report_pl/_ar/_ap`. Community reporting menus are 'Invoice Analysis', 'Cashflow Analysis', 'Analytic Report' (`addons/account/views/account_menuitem.xml:36-44`); 'Partner Reports' and 'Taxes & Fiscal' are empty folders there (`:37-38`).
- Recurring invoices exist in Community: `account.move.auto_post` with values `no, at_date, monthly, quarterly, yearly` (`addons/account/models/account_move.py:297-307`), `auto_post_until` (`:308-312`), `auto_post_origin_id` (`:313-317`). Posting a periodic move copies it to the next period (`:6321` calls `_copy_recurring_entries`, defined `:4950-4986`, date step `:4944-4948`, copied fields `:4988`). A daily cron posts due drafts (`addons/account/data/service_cron.xml:3-11`, method `account_move.py:7224-7254`). Form fields are shown in `addons/account/views/account_move_views.xml:1707-1726`.
- Documents from files: a journal can create draft documents from uploaded attachments (`addons/account/models/account_journal.py:1139, 1177`; mixin `addons/account/models/account_document_import_mixin.py:126-179`). No OCR/extraction module exists in `addons/` (no folder matching ocr/extract/digitiz).
- No bank statement file import module in `addons/` (no folder matching `statement`); statement lines can only be entered or imported through the generic import (`addons/base_import`).
- Portal for invoices: `/my/invoices` and `/my/invoices/<id>` (`addons/account/controllers/portal.py:74, 144`); the portal record rule limits a portal user to documents whose `partner_id` is a child of the user's commercial partner (`addons/account/security/ir.access.csv:36`, lines `:32` for move lines). This fits customers and vendors, not an accountant who must see all documents.
- Access groups: `group_account_readonly` 'Show Accounting Features - Readonly' implies only `base.group_user` (`addons/account/security/account_security.xml:49-51`); `group_account_invoice` (`:54-59`), `group_account_basic` (`:62-64`), `group_account_user` (`:67-69`, implies basic + readonly), `group_account_manager` (`:72-77`).

### 1.2 l10n_kr and l10n_kr_sale (exist)

- `addons/l10n_kr/__manifest__.py:2-26`: name 'Republic of Korea - Accounting', `countries: ['kr']` (`:4`), depends `account` (`:11`), `auto_install: ['account']` (`:12`), data: tags, KR address format, general and simplified VAT reports, partner and move views (`:13-20`).
- Chart of accounts template `kr`: 6-digit codes (`addons/l10n_kr/models/template_kr.py:9-13`); company defaults such as receivable `103100`, payable `210210`, fiscal country `base.kr`, cash/bank prefixes, anglo-saxon accounting (`:15-43`); cash journal (`:54-65`). Accounts: `addons/l10n_kr/data/template/account.account-kr.csv` (253 lines incl. header, Korean names in `name@ko_KR`).
- Taxes, fiscal positions, tax groups: see section 3.
- `addons/l10n_kr_sale/__manifest__.py:2-16`: bridge `sale` + `l10n_kr`, `auto_install: True`; shows the 'proof of issuance' on sales orders and copies it to invoices.

### 1.3 hr, hr_attendance, hr_holidays, hr_work_entry

- `hr` ('Employees', application): depends `auth_signup, base_setup, digest, phone_validation, resource_mail, web_hierarchy` (`addons/hr/__manifest__.py:13-20`). Models `hr.employee` (`addons/hr/models/hr_employee.py:44`), `hr.version` (contract versions, `addons/hr/models/hr_version.py:27`). Auto-installed companions when `hr` is present: `hr_skills` (`addons/hr_skills/__manifest__.py:15, 45`), `mail_bot_hr` (`addons/mail_bot_hr/__manifest__.py:8`), `hr_calendar` with `calendar` (`addons/hr_calendar/__manifest__.py:6-7`), `pos_hr` with `point_of_sale` (`addons/pos_hr/__manifest__.py:26`).
- `hr_attendance` ('Attendances', application): depends `hr, hr_work_entry, barcodes, base_geolocalize` (`addons/hr_attendance/__manifest__.py:18`). Model `hr.attendance` with `check_in`, `check_out`, `worked_hours`, `in_mode` (`addons/hr_attendance/models/hr_attendance.py:23, 47-57`). Kiosk mode by barcode/RFID or manual selection, camera as scanner, optional PIN (`addons/hr_attendance/models/res_company.py:16-29`).
- `hr_holidays` ('Time Off', application): depends `hr_work_entry, hr_calendar, resource` (`addons/hr_holidays/__manifest__.py:26`), so it pulls `calendar`. Models `hr.leave` with `state`, `work_entry_type_id`, `employee_id`, `number_of_days`, `request_date_from/to` (`addons/hr_holidays/models/hr_leave.py:47, 134, 143, 162, 185, 224-225`), `hr.leave.allocation` (`addons/hr_holidays/models/hr_leave_allocation.py:30`), accrual plans (`hr_leave_accrual_plan.py`).
- `hr_work_entry` (pulled by both): depends `hr` (`addons/hr_work_entry/__manifest__.py:8-10`). It has a Community export wizard `hr.export.work.entries` for one month (`addons/hr_work_entry/wizard/hr_export_work_entries.py:11-36`) that writes a semicolon-separated text file with columns Date, Company, Company External Code, work entry Name, Code, External Code, Employee Name, Employee Ext. Code, Duration in decimal hours (`:84-99`), downloaded through `/hr_work_entry/download/<company>/<export>` as `.txt` (`addons/hr_work_entry/controllers/main.py:7-18`). Values are computed on the fly by `hr.version.generate_work_entries` (`addons/hr_work_entry/models/hr_version.py:538-560`), which its docstring says is the payroll entry point.
- `hr_holidays_attendance` auto-installs when both `hr_attendance` and `hr_holidays` are present (`addons/hr_holidays_attendance/__manifest__.py:9-10`); it makes attendance-based contract versions take worked time from validated `hr.attendance` records instead of the schedule (`addons/hr_holidays_attendance/models/hr_version.py:15-35`; base rule `addons/hr_work_entry/models/hr_version.py:524-536`). So with the 'work' bundle the monthly export can reflect real clock-in data plus leave.
- No payroll module exists in `addons/` (consistent with E13).

### 1.4 contacts, crm

- `contacts` (application): depends `base_address_extended, mail, web_hierarchy` (`addons/contacts/__manifest__.py:13`). Already in today's `sales.orders` bundle (`saas/config/bundles.json:13`).
- `crm` (application): depends `base_setup, base_install_request, sales_team, mail, calendar, resource, utm, web_tour, contacts` (`addons/crm/__manifest__.py:11-20`), model `crm.lead` (`addons/crm/models/crm_lead.py:85`). Auto-installed bridges when `crm` is present: `sale_crm` with `sale` (`addons/sale_crm/__manifest__.py:17, 26`), `crm_sms` (`addons/crm_sms/__manifest__.py:13`), `iap_crm` (`addons/iap_crm/__manifest__.py:13`). Other `crm_*`/`*_crm` bridges (livechat, mass_mailing, survey, website, event) only appear with those apps (manifest scan of `auto_install` modules whose depends include `crm`).

### 1.5 calendar, resource (reservation base)

- `calendar` (application): depends `base, mail` (`addons/calendar/__manifest__.py:7`); describes 'Calendar of events' and 'Recurring events' (`:13-16`). Models: `calendar.event` (`addons/calendar/models/calendar_event.py:97`) with `calendar_id` (`:170`), organizer `user_id` (`:184`), `location` (`:187`), `privacy` (`:196`), `show_as` (`:209`), `categ_ids` (`:226`), `start/stop/allday/duration` (`:229-244`), generic link `res_model_id/res_id` (`:246-247`), `attendee_ids`, `partner_ids` (`:256-261`), `alarm_ids` (`:267`), `recurrency/recurrence_id` (`:273-274`); `calendar.recurrence` (`calendar_recurrence.py:94`), `calendar.alarm` (`calendar_alarm.py:8`, `alarm_type` `:14`), shared calendars `calendar.calendar` and memberships `calendar.user` (`calendar_calendar.py:5-57`, `calendar_user.py:7-28`). Attendee accept/decline pages by token and a public ICS route (`addons/calendar/controllers/main.py:14-44, 87`). `calendar_sms` auto-installs with `sms` (`addons/calendar_sms/__manifest__.py:9, 15`).
- `resource`: `resource.resource` with a `resource_type` selection (`addons/resource/models/resource_resource.py:19, 39`), `resource.calendar` working schedules (`addons/resource/models/resource_calendar.py:36`).
- There is no public booking page, no slot generation and no capacity check in Community (no appointment module; see the absent list above).

### 1.6 sale, sale_management (recurring billing base)

- `sale` depends `sales_team, account_payment, utm` (`addons/sale/__manifest__.py:11-15`); `sale_management` depends `sale, digest` (`addons/sale_management/__manifest__.py:38`) and adds quotation templates `sale.order.template` (`addons/sale_management/models/sale_order_template.py:9`). Invoice creation API: `sale.order._create_invoices` (`addons/sale/models/sale_order.py:2031`), `_prepare_invoice` (`:1836`), `action_confirm` (`:1619`).
- No subscription or recurring order logic in `sale`/`sale_management`: the only 'subscription' words are comments pointing to Enterprise modules `sale_subscription`, `website_sale_subscription`, `sale_subscription_timesheet` (`addons/sale/models/product_template.py:340-343`, `addons/sale/models/account_move.py:288`). The recurring mechanism available is the invoice-level `auto_post` recurrence in 1.1.

## 2. Current bundles and templates

### 2.1 What `saas/config/bundles.json` defines (6 bundles, 3 cross checks)

| id (line) | title | modules | requires | setup | checks / other |
|---|---|---|---|---|---|
| `platform.core` (`:4-9`) | Agent 개발 플랫폼 | `agentic_smb` | | | `required: true`; checks `store_ready`, `run_account_joined` |
| `sales.orders` (`:10-14`) | 판매 주문 관리 | `sale_management`, `contacts` | | | |
| `inventory.stock` (`:15-20`) | 재고 관리 | `stock` | | `warehouse` | |
| `purchase.orders` (`:21-25`) | 발주 관리 | `purchase` | | | |
| `pos.toss_sales` (`:26-36`) | 토스 POS 매출 반영 | `agentic_smb_pos_sales` | `sales.orders`, `inventory.stock` | `company_currency_krw`, `warehouse` | tool pack `pos.sales`, connector `toss_place`, workflow `pos.daily_close`, 5 checks |
| `inventory.replenishment` (`:37-44`) | 재고 보충 | `agentic_smb_replenishment` | `inventory.stock`, `purchase.orders` | | tool pack `inventory.replenishment`, 3 checks |

Cross checks across `pos.toss_sales` and `inventory.replenishment`: `pos_replenishment_same_store`, `pos_warehouse_matches_environment`, `pos_mapped_products_storable` (`saas/config/bundles.json:46-50`).

Facts about the schema that matter for new bundles:
- Allowed keys: `id, title, required, modules, tool_packs, connectors, workflows, requires, setup, checks` (`saas/infrastructure/bundle_catalog_json.py:9-10`); an unknown key is an error (`:45-46`). There is NO `roles` key. Service roles are chosen per installed module from `saas/config/service_roles.json:2-9` (`required_module`, filter `saas/application/tenant_support.py:71-74`); business roles R1 to R20 (I16) do not exist in code yet.
- Setup steps are a closed list: `SETUP_STEPS = ('company_currency_krw', 'warehouse')` (`saas/domain/package.py:29`), validated at `:77-80`. Implementations: `saas/infrastructure/odoo_scripts/run_setup.py:6-16` (KRW; fails once a company has journal items, as its docstring says), `:19-28` (warehouse), registry `:31`. The facts read for acceptance repeat the list: `saas/infrastructure/odoo_scripts/acceptance_facts.py:25-33, 109`.
- Acceptance checks are a closed list: `ACCEPTANCE_CHECKS` (`saas/domain/package.py:32-34`), cross checks `CROSS_CHECKS` (`:37`). Checks implied by every bundle (`modules_installed`, `tool_packs_enabled`, `setup_done`, per-workflow checks) are generated, not declared (`saas/domain/acceptance.py:25-26, 128-162`). Declared checks are judged per active store (`_STORE_CHECKS`, `saas/domain/acceptance.py:251-263`; `_judge` `:273-295`), so today every declared check is a store fact; a check about the company (for example "a chart of accounts is loaded") has no place yet.
- Resolution: `BundleCatalog.resolve` returns modules in catalog order, tool packs, workflows, connectors and setup steps in `SETUP_STEPS` order (`saas/domain/package.py:276-303`); `draft` adds required bundles and requirements (`:257-274`). Dependencies and country modules are added later by the closure with country `KR` (`saas/application/provision_tenant.py:33, 107`).

### 2.2 Plans and templates

- Plans are app lists (`saas/config/plans.json:3-15`): `starter` includes `contacts, mail, calendar, project_todo, project, sale_management, purchase, stock, account, point_of_sale, agentic_smb, agentic_smb_replenishment` (`:5`); `growth` adds `hr_skills, crm, hr, hr_attendance, hr_holidays, hr_expense, ...` (`:10`); `full` adds the rest (`:14`). Measured closures for a Korean company: 107 / 184 / 237 modules (`saas/tests/integration/test_real_plans.py:37-38`), and they equal what Odoo installed in the templates built 2026-11-08 (`:40-45`, fixtures `saas/tests/fixtures/installed-*-kr.json`).
- Template build: `BuildPlanTemplate` creates the DB, initialises `base`, sets the main company country by SQL, installs the plan apps or the bundle modules, verifies the installed set equals the computed closure, then warms assets (`saas/application/build_plan_template.py:25-44`; bundle mode `:46-52`). The country is written straight into `res_partner` of company 1 (`saas/infrastructure/postgres_admin.py:42-51`). Commands: `build-template --plan starter --database smb_os_tpl_starter`, `build-template --bundles platform.core --database smb_os_tpl_core` (`saas/infrastructure/cli.py:6-7`).
- Which templates a package may be copied from: the core template plus one per plan (`saas/infrastructure/composition.py:106-107, 259-262`). `choose_template` takes the largest template that holds no module the package lacks (`saas/domain/package.py:306-312`), then the provisioning installs the rest with `-i` and insists the result equals the closure (`saas/application/provision_tenant.py:101-118, 158-169`). Because every plan template contains `point_of_sale`, `stock`, `project` and more, a package with only base bundles fits only `smb_os_tpl_core` and installs everything else at provisioning time.
- No template has a bundle-defined name other than core; adding a template for the base bundles needs a change in `saas/infrastructure/composition.py:259-262` (the list is code, not config).
- Measured times: package provisioning from the minimal template with 57 modules installed 57.4 s; adding 2 bundles (6 modules) behind a backup 31.7 s; minimal template build 55 s; refreshing 4 templates with `-u base` 982 s (`docs/implementation/b2b-custom-package/01-package-model.md:140-145`). From-scratch installs: Starter 90.3 s, Growth 160.7 s, Full 217.0 s of app install; clone 8.1 s (Starter) to 18.0 s (Full) (`docs/implementation/saas-agent-platform/phase0/phase0-measurements.json:25-62`).
- Changing a package later: new modules install behind a suspend + dump, setup steps run, a failure restores the dump; removed bundles are locked, never uninstalled (`saas/application/change_package.py:1-12, 53-124`).

### 2.3 Code places to edit when adding a bundle today

1. `saas/config/bundles.json`: the bundle object (only `id` and `title` are mandatory, `saas/infrastructure/bundle_catalog_json.py:22-23`).
2. Only if it needs a new setup step: `saas/domain/package.py:29` (`SETUP_STEPS`), `saas/infrastructure/odoo_scripts/run_setup.py:31` (+ step function), `saas/infrastructure/odoo_scripts/acceptance_facts.py:109` (+ fact function).
3. Only if it needs a new declared check: `saas/domain/package.py:32-34` (`ACCEPTANCE_CHECKS`), `saas/domain/acceptance.py` (`StoreFacts`/`AcceptanceFacts` fields `:56-83`, judge table `:251-263`, or a new non-store branch in `_judge` `:273-295`), the fact reader `saas/infrastructure/odoo_scripts/acceptance_facts.py:69-118`, and the parser `saas/infrastructure/odoo_shell_admin.py:55-100`.
4. Only if it needs a new service role: `saas/config/service_roles.json`.
5. Only if it has a tool pack: `saas/config/tool_packs.json` and `custom_addons/<module>/tool_packs/<pack>.json` (checked together by `saas/tests/integration/test_real_plans.py:90-110`).
6. Tests that read the committed file and will need updates: `saas/tests/unit/test_bundle_catalog_json.py:130-196` (shipped catalog), `saas/tests/integration/test_real_packages.py:49-74` (every bundle installs, adding a bundle never removes a module).
7. Templates: rebuild or `-u base` the templates after any view or table change (project memory 'Odoo update fails with website'); a new template name also needs item 2.2's code change.

## 3. Korean specifics visible in code

### 3.1 Taxes, fiscal positions, tax reports (`l10n_kr`)

- VAT 10%: sales tax `l10n_kr_Sales_10` 10% to account `l10n_kr_210950` (`addons/l10n_kr/data/template/account.tax-kr.csv:2-5`), purchase `l10n_kr_Purchase_10` 10% to `l10n_kr_104950` (`:14-17`).
- Other sales taxes: zero rate for exports and Local L/C (`:6`), exempt (`:10`). Simplified-taxpayer sales taxes for retail/food 15%, manufacturing 20%, lodging 25%, construction 30%, rental/finance 40% value-added ratios, all inactive by default (`:53, 59, 65, 71, 77`, column `active` = 0).
- Other purchase taxes: fixed asset 10% (`:18`), non-deductible 10% (`:22`), non-deductible fixed asset (`:26`), zero rate (`:30`), customs import tax-only group (`:34`, children `:83-90`), exempt (`:35`), deemed input 4/104 (`:39`), recycled goods 3/103 (`:43`), simplified-taxpayer purchase 0.5% deduction, inactive (`:47-52`).
- Tax groups: VAT 10%, 0%, exempt, deemed, recycled, subtract base (`account.tax.group-kr.csv:2-7`). 31 tax tags (`addons/l10n_kr/data/account.account.tag.csv`, 32 lines with header).
- Fiscal positions: Domestic (auto-apply), Overseas export/import (auto-apply), Indirect export, Domestic exempt (`account.fiscal.position-kr.csv:2-5`).
- VAT returns as report definitions: 'VAT Report - General Taxpayer (Jan 2026 Rev.)' on root `account.generic_tax_report`, country KR, default period 'previous return period' (`addons/l10n_kr/data/general_tax_report.xml:3-11`); 'VAT Report - Simplified Taxpayer (Jan 2026 Rev.)', inactive by default (`addons/l10n_kr/data/simplified_tax_report.xml:3-8`). Output-tax lines are split by the proof of issuance: (1) tax invoice issued (`general_tax_report.xml:50-75`), (2) issued by purchaser (`:77-101`), (3) card or cash receipt (`:104-128`), (4) others (`:131-155`), zero-rated (5)(6) (`:160-205`); credits (57) e-filing and (58) e-tax-invoice issuance are lines too (`:1415, 1429`). These definitions need the Enterprise report engine to be shown or exported (section 1.1); Community has no screen for them.
- Depreciation model templates exist (`account.depreciation.model-kr.csv:2-5`), but no Community model `account.depreciation.model` is defined in `addons/account/models` (grep returned nothing) and no asset module is in `addons/`.

### 3.2 Proof of issuance (증빙) and e-document number

- Selection shared by partner and sales order: `tax_invoice`, `tax_exempt_invoice`, `card_payment`, `cash_receipt`, `other` (`addons/l10n_kr/models/res_partner.py:4-10`); partner default `l10n_kr_default_issuance_type` copied to the commercial entity (`:16-26`).
- `account.move.l10n_kr_issuance_type` adds `purchaser_tax_invoice`, stored, computed from the partner, tracked (`addons/l10n_kr/models/account_move.py:10-21, 28-34`); changing it re-checks the tax lock date (`:36-42`). Shown on the invoice form when the country is KR (`addons/l10n_kr/views/account_move_views.xml:8-11`).
- `account.move.l10n_kr_edocument_number`: a free `Char`, `copy=False`, help "Official HomeTax or PG approval number (24 digits for e-Tax Invoices, 9 digits for Cash Receipts)" (`addons/l10n_kr/models/account_move.py:22-26`). There is no length or format check and no code that fills it.
- `l10n_kr_sale`: sales order field, grouping invoices by proof type, copy to the invoice (`addons/l10n_kr_sale/models/sale_order.py:10-27, 29-32, 34-39`).
- Tests: lock-date protection and no copy of the e-document number (`addons/l10n_kr/tests/test_account_move.py:17, 37`).

### 3.3 Business registration number, language, currency, address

- Korea's VAT label is 'BRN' and currency KRW (`odoo/addons/base/data/res_country_data.xml:834-840`). Expected format text `'123-45-67890 or 1234567890'` (`odoo/addons/base/models/res_partner.py:96`). The check runs on save (inverse) and as a warning on change (`:1405-1418`); it calls `stdnum.util.get_cc_module(country, 'vat').is_valid` unless a `check_vat_<cc>` method exists (`:1509-1514`), and there is no `check_vat_kr` in the repo (grep). The bundled `python-stdnum` maps `kr.vat` to the business registration number module (`.venv-smb/Lib/site-packages/stdnum/kr/__init__.py:24`), which validates 10 digits with a checksum (`.venv-smb/Lib/site-packages/stdnum/kr/brn.py:60-75`). `base_vat` is not a separate module (no `addons/base_vat`); the check is in `base`. It is a syntax and checksum check only; nothing checks the business status (open, closed) with the tax office.
- Korean language row: `ko_KR`, date `%Y.%m.%d`, time `%H:%M:%S`, grouping `[3,0]`, decimal `.`, thousands `,`, week starts on day 7 (Sunday) (`odoo/addons/base/data/res.lang.csv:47`). It must be activated (installed) per database; chart and tax names have `@ko_KR` columns that `account` loads for installed languages (`addons/account/models/ir_module.py:106-115`).
- KRW: rounding 1, symbol ₩ before the amount, inactive by default (`odoo/addons/base/data/res_currency_data.xml:359-367`). Our setup step `company_currency_krw` activates KRW and sets it on every company (`saas/infrastructure/odoo_scripts/run_setup.py:6-16`).
- Korean address format and form (`addons/l10n_kr/data/res_country_data.xml:3-31`). Store timezone default `Asia/Seoul` (`custom_addons/agentic_smb/models/smb_store.py:21`).

### 3.4 Chart of accounts loading

- Installing a module that has chart templates loads the first matching template on the current company when that company has none and its country matches (`addons/account/models/ir_module.py:72-104`, executed from `_register_hook` `:117-124`; loader `addons/account/models/chart_template.py:173-204`). The templates are built with company country KR set before install (`saas/application/build_plan_template.py:34-36`). Project memory nevertheless records that the default company of `smb_os_test` has no chart of accounts (`account_account` 0 rows); reading code does not explain the difference (see section 5).
- None of our code calls `try_loading` or checks `chart_template` (grep of `saas` and `custom_addons` returned nothing), and no acceptance check reads it.

### 3.5 Gaps for tax invoices, cards and banks (only what the code shows)

- No code issues or transmits an electronic tax invoice (전자세금계산서) or cash receipt: the only 'HomeTax' text is the help string above, and the report lines mention e-tax invoices only as report labels (`general_tax_report.xml:1429, 1658`). `account_edi` and `account_edi_ubl_cii` handle UBL/CII formats (manifests), not Korean formats; there is no `l10n_kr_edi`.
- No import of card sales or card purchase data, no bank feed, no bank statement file import (section 1.1). The only card concept is the proof type `card_payment` and the journal type `credit` handled by the chart loader (`addons/account/models/chart_template.py:765`).
- No Korean public holiday data and no Korean payroll in `addons/` (no `l10n_kr_hr*` folder; folders found for Korea are `l10n_kr` and `l10n_kr_sale` only).

## 4. Recommended design (judgment)

Everything in this section is judgment unless a path is given as evidence.

### 4.1 Principles that follow from the code

1. Do not add `requires` to existing bundles and do not make the new bundles `required: true` now. `resolve` refuses a stored package that lacks a required bundle or a requirement (`saas/domain/package.py:281-288`), and acceptance resolves the stored spec first (`saas/domain/acceptance.py:135`), so either change would make every stored package revision invalid. Keep `contacts` inside `sales.orders` as it is; a module listed by two bundles is installed once (`saas/domain/package.py:300`).
2. Put one-time data preparation (chart, language, schedule) in setup steps, not in custom modules. The step mechanism already gives idempotent re-runs and acceptance facts (`saas/infrastructure/odoo_scripts/run_setup.py:1-3`, `acceptance_facts.py:109`).
3. List country modules explicitly. `compute_install_closure` adds explicitly selected modules regardless of the country filter (`saas/domain/plan.py:132-135`), so `l10n_kr` in the bundle makes the `modules_installed` check cover it.
4. Build our own modules on standard models only (account, hr_work_entry, calendar, resource), with pure Python rule files next to the Odoo models, as `custom_addons/agentic_smb_replenishment/approval_states.py` does (no imports), so the rules are testable without Odoo.
5. Roles: bundles have no `roles` key (`saas/infrastructure/bundle_catalog_json.py:9-10`). Until I16 adds role templates as data (E11), each bundle documents which Odoo groups the business roles map to; no new key is added now.

### 4.2 Bundle definitions

Proposed additions to `saas/config/bundles.json` (new setup steps and checks need the code places of section 2.3):

```json
{"id": "money.books", "title": "돈 관리",
 "modules": ["account", "l10n_kr"],
 "setup": ["company_currency_krw", "chart_of_accounts_kr", "language_ko"],
 "checks": ["chart_of_accounts_loaded", "default_taxes_kr"]},
{"id": "accountant.handoff", "title": "세무사 자료 전달",
 "modules": ["agentic_smb_accountant"], "requires": ["money.books"],
 "checks": ["accountant_export_runs"]},
{"id": "work.attendance", "title": "근무",
 "modules": ["hr", "hr_attendance", "hr_holidays"],
 "setup": ["language_ko", "work_calendar_seoul"]},
{"id": "customers.registry", "title": "고객 명부", "modules": ["contacts"]},
{"id": "customers.pipeline", "title": "영업 기회", "modules": ["crm"], "requires": ["customers.registry"]},
{"id": "billing.recurring", "title": "정기 청구",
 "modules": ["agentic_smb_billing"], "requires": ["money.books", "customers.registry"],
 "checks": ["billing_schedule_enabled"]},
{"id": "booking.reservations", "title": "예약",
 "modules": ["agentic_smb_booking"], "requires": ["customers.registry"],
 "setup": ["language_ko"], "checks": ["booking_resources_ready"]}
```

Bundle notes:

- `money.books`. Modules: `account` + `l10n_kr` (`l10n_kr_sale` follows automatically with `sale`, `addons/l10n_kr_sale/__manifest__.py:9-10`). Setup:
  - `company_currency_krw` (exists).
  - `chart_of_accounts_kr` (new): for each company whose `chart_template` is empty, call `env['account.chart.template'].try_loading('kr', company)` (`addons/account/models/chart_template.py:173-204`); return `unchanged` when it is already `kr`; raise when another chart is loaded or when the company already has journal items without a chart (an operator decides). The acceptance fact reads `company.chart_template == 'kr'` and an `account.account` count above 0.
  - `language_ko` (new): activate `ko_KR` (`odoo/addons/base/models/res_lang.py:201`) and load module terms (`odoo/addons/base/models/ir_module.py:905, 999`); set `lang` of the admin user and company partners. Loading translations for all modules is slow, so the template build should also pass `--load-language=ko_KR` (`odoo/tools/config.py:446`) and the step then only verifies and sets user languages. Nothing in `saas/` installs `ko_KR` today (grep of `saas` for `ko_KR`, `res.lang`, `load_language` returned nothing), so the same step is useful for every bundle and could later move to `platform.core`.
  - Checks (new, company level): `chart_of_accounts_loaded`; `default_taxes_kr` = the company default sale and purchase taxes are the 10% KR taxes. The loader picks the first sale and purchase tax it finds (`addons/account/models/chart_template.py:785-793`), so the result should be checked, not assumed.
  - Role mapping for I16: R1 owner -> `account.group_account_manager`; R3 bookkeeper -> `account.group_account_invoice` or `group_account_basic` (`addons/account/security/account_security.xml:54-77`); R14 accountant -> portal user + grant (4.4), not an internal read-only user.
  - Optional small additions in a thin module only if customers need them: a format check of `l10n_kr_edocument_number` (24 or 9 digits, as its help says, `addons/l10n_kr/models/account_move.py:22-26`) and a required BRN for partners whose proof type is `tax_invoice`.
- `accountant.handoff`: our module `agentic_smb_accountant` (depends `account`, `l10n_kr`, `portal`) plus an auto-install bridge `agentic_smb_accountant_work` (depends `agentic_smb_accountant`, `hr_work_entry`, `auto_install: True`) that adds the work file when the work bundle is present. The manifest reader already handles such bridges (`saas/tests/integration/test_real_plans.py:74-88`). Content in 4.3 and 4.4.
- `work.attendance`: standard modules only. The closure brings `hr_work_entry`, `hr_calendar`, `calendar`, `resource` (`addons/hr_holidays/__manifest__.py:26`, `addons/hr_attendance/__manifest__.py:18`) and auto-installs `hr_holidays_attendance`, `hr_skills`, `mail_bot_hr` (section 1.3); with POS also `pos_hr`. New setup `work_calendar_seoul`: set the timezone of company working schedules (`resource.calendar`) to `Asia/Seoul` when it is empty or UTC (the default value was not checked in this study). No payroll (E13): the monthly work file is the standard `hr.export.work.entries` text file (section 1.3), included in the accountant ZIP through the bridge above. Role mapping: R1/R11 -> `hr.group_hr_manager`, `hr_attendance.group_hr_attendance_manager`, `hr_holidays.group_hr_holidays_manager`; employees -> `hr_attendance.group_hr_attendance_own`, `hr_holidays.group_hr_holidays_employee` (`addons/hr/security/hr_security.xml:9-17`, `addons/hr_attendance/security/hr_attendance_security.xml:8-40`, `addons/hr_holidays/security/hr_holidays_security.xml:8-27`). A shared tablet can use the kiosk (`addons/hr_attendance/models/res_company.py:16-29`).
- `customers.registry` and `customers.pipeline`: the registry is `contacts` alone (tags, notes, activities through `mail`). `crm` pulls `calendar`, `sales_team`, `utm` and auto-installs `sale_crm`, `crm_sms`, `iap_crm` (section 1.4), which is heavy for a 1-person shop, so 'part of crm' in I18 becomes an optional second bundle. Role mapping: `sales_team.group_sale_salesman` / `group_sale_manager` (`addons/sales_team/security/sales_team_security.xml:8-24`).
- `billing.recurring` and `booking.reservations`: section 4.5.

Template: build `smb_os_tpl_base` with `build-template --bundles money.books,work.attendance,customers.registry` (`saas/application/build_plan_template.py:46-52`) and add it to the template list (`saas/infrastructure/composition.py:259-262`). Today a package without POS fits only the core template, because every plan template holds `point_of_sale` and `stock` (`saas/config/plans.json:5`), so construction, professional services and wholesale customers would install all base modules at provisioning time. `choose_template` picks the base template automatically when it fits (`saas/domain/package.py:306-312`).

### 4.3 Accountant export (I19)

Data to export for a period (the fields exist in code):

| Sheet | Model and filter | Fields |
|---|---|---|
| 매출 (sales) | `account.move`, `move_type` in `out_invoice, out_refund, out_receipt`, `state = posted`, `invoice_date` (or `date`) in the period | `invoice_date`, `name`, `move_type`, `partner_id.name`, `commercial_partner_id.vat` (BRN), `l10n_kr_issuance_type`, `l10n_kr_edocument_number`, `amount_untaxed_signed`, `amount_tax_signed`, `amount_total_signed`, `amount_residual_signed`, `payment_state`, `ref`, attachment count (`addons/account/models/account_move.py:126, 152, 342, 384, 440, 582-619`; `addons/l10n_kr/models/account_move.py:10, 22`) |
| 매입 (purchases) | same with `in_invoice, in_refund, in_receipt` | same columns, plus the deductible and non-deductible tax split from the tax used (`account.move.line.tax_ids`, `tax_line_id`, `tax_tag_ids`, `addons/account/models/account_move_line.py:226-267`) |
| 부가세 집계 (VAT boxes) | `account.move.line` with `parent_state = posted` (`account_move_line.py:78`) | sums by tax tag and proof type, computed with the same domains as the `domain`-engine lines of the KR VAT report. The general report has 27 `domain`, 52 `aggregation`, 78 `external`, 3 `tax_tags` and 35 `text` expressions (counted in `addons/l10n_kr/data/general_tax_report.xml`). This sheet is a cross-check for the accountant, not a VAT return. |
| 증빙 (evidence) | `ir.attachment` of the moves above (`account_move.py:342`) | files renamed `<date>_<type>_<partner>_<number>.<ext>` |
| 근무 (work, bridge only) | `hr.export.work.entries` for each month in the period | the standard semicolon text file (`addons/hr_work_entry/wizard/hr_export_work_entries.py:66-99`) |
| 요약 (manifest) | computed | counts and totals per sheet, period, company, BRN, generation time, checksum of each file |

Formats:
- Standard export without code: any list view exports XLSX or CSV (`addons/web/controllers/export.py:533, 582`), and a saved field list (`ir.exports`, `odoo/addons/base/models/ir_exports.py:10-20`) can be shipped as data for 매출 and 매입. This covers a first customer with zero code, but it is one model per file, the user must set the period filter, and evidence files are not included.
- Custom: a period wizard (`TransientModel`: company, date from, date to, scope sales/purchases/evidence/work; preset buttons for last month, last quarter, last half-year) that builds one ZIP with XLSX sheets (reusing `ExportXlsxWriter`, `addons/web/controllers/export.py:181-189`; `XlsxWriter` is a requirement, `requirements.txt:60`), the evidence folder, the work file and the manifest. The column order and names come from a data record, which matches the 'Excel export' row of `docs/design/b2b-custom-package/customer-driven-configuration-20261120.md:109`, so the format of a customer's accountant can be set without code. The accountant's own software import format is not in the code; collect a sample from the first customer's accountant before fixing the columns.
- Pure rules (no Odoo import): period validation and presets, row mapping, sign rules (refunds negative), totals reconciliation (sum of rows equals manifest totals; tax equals the sum of tax lines), file naming. Odoo side: queries, attachments, ZIP, controller.

### 4.4 Portal access for the accountant

- Why not the standard portal: the invoice portal rule shows only documents of the user's own commercial partner (`addons/account/security/ir.access.csv:32, 36`), which is right for customers and vendors and wrong for an accountant. Why not an internal read-only user: `group_account_readonly` implies `base.group_user` (`addons/account/security/account_security.xml:49-51`), so the accountant becomes an internal user with access to many other apps.
- Pattern: the accountant is a portal user invited with the standard wizard (`addons/portal/wizard/portal_wizard.py:21, 79`). Our model `smb.accountant.grant` holds partner, company, scope (accounting, work), period from/to, expiry, state (active, revoked) and the granting user. A portal controller `/my/accountant` lists the grants of the logged-in partner and serves the period export. It checks the grant on every request, reads with `sudo()` only inside the grant's company and period, and never widens record rules. Each download is logged on the grant (who, when, period, file checksum). Only R1 creates or revokes a grant (an owner decision, like the approval flow of the replenishment bundle). Expiry is enforced on read and by a cron that closes expired grants.
- A labor attorney (R15) gets the same model with scope `work` only.
- Acceptance check `accountant_export_runs`: a dry run of the export for the previous month finishes and its manifest totals reconcile (company-level fact). Whether a grant exists is customer data, not a delivery condition.

### 4.5 Reservation and recurring billing on standard models (I22)

Recurring billing (`agentic_smb_billing`, depends `account`, `l10n_kr`):
- Step 0 without code: `account.move.auto_post` monthly/quarterly/yearly with an end date already repeats an invoice (`addons/account/models/account_move.py:297-317, 4944-4986, 6321`), and the daily cron posts it (`addons/account/data/service_cron.xml:3-11`). Recurring copies do not copy `l10n_kr_edocument_number` (`copy=False`, `addons/l10n_kr/models/account_move.py:22-24`) and recompute the proof type from the partner (`:28-34`). The copy is posted without the owner looking at it, so this suits fixed fees only.
- Minimal model `smb.billing.contract`: partner, company, interval (monthly, quarterly, yearly), billing day, start, end, state (active, paused, ended), lines (product, quantity, price, taxes), proof type, next date. A daily cron creates DRAFT invoices N days before the billing day through the standard `account.move` create API, linked to the contract. Posting and sending stay with R1/R3, or with an Agent tool whose effect is a draft, following the platform's draft-then-approve pattern. Pure rules: next-date calculation (the same day-of-month rule as `_apply_delta_recurring_entries`, `account_move.py:4944-4948`), pause and resume, end handling, an idempotency key (contract, period) so a re-run never creates two invoices.
- Not in scope: proration, usage billing, automatic card or bank debit (no payment collection code for Korea exists in `addons/`).

Reservations (`agentic_smb_booking`, depends `calendar`, `resource`, `contacts`; a bridge to `sale` for deposits later):
- Own model `smb.booking` (customer partner, service, resources, start, stop, state requested/confirmed/done/no_show/cancelled, source phone/message/walk-in/external, note) shown with the standard calendar view; `smb.booking.service` (name, duration, buffer, capacity, product for the price); bookable resources are `resource.resource` records (`addons/resource/models/resource_resource.py:19, 39`) with opening hours from `resource.calendar` (`addons/resource/models/resource_calendar.py:36`).
- Reason for an own model instead of extending `calendar.event`: `calendar.event` is built for meetings with attendees, invitations and recurrence (`addons/calendar/models/calendar_event.py:256-274`, accept/decline routes `addons/calendar/controllers/main.py:14-44`). Booking states, capacity and no-shows are absent, and adding customers as attendees would send meeting mail. A booking can optionally create a `calendar.event` for the staff member's calendar through the generic link (`calendar_event.py:246-247`).
- Pure rules: slot generation from opening hours, overlap and capacity check (run under a row lock or a unique constraint on resource and slot), state transitions, reminder times.
- Not in the first version: a public booking page (no appointment or website calendar module exists in `addons/`); bookings arrive through staff or through the Agent reading a message.

### 4.6 Order of building

1. `money.books` with the two new setup steps and the company-level checks. It also closes the gap that the test company has no chart of accounts, which blocks showing real accounting entries (project memory, stage 8.3).
2. `accountant.handoff` (export wizard first, then the portal grant). It is the first need of the 1-person segment S1 (`docs/design/b2b-custom-package/smb-roles-coverage-20261120.md:108`) and belongs to stage '4. 입력과 질문 경로' (`:287-289`).
3. `work.attendance` and the work bridge of the handoff (standard modules; little code).
4. `customers.registry` and `customers.pipeline` (config only).
5. Base template `smb_os_tpl_base` and a provisioning time measurement.
6. `billing.recurring`, then `booking.reservations` (planned 'after the first customer', `smb-roles-coverage-20261120.md:292`).

For U9 (how to get Enterprise-only features): the code shows that an Enterprise contract would close the report viewer gap `account_reports` (referenced at `addons/account/models/account_journal_dashboard.py:94, 201-209`) and the subscription gap `sale_subscription` (referenced in comments, section 1.6); appointment and payroll have no reference in the code. The design above needs no Enterprise module; the choice stays with the user.

## 5. Risks and what cannot be verified by reading code

### 5.1 Accounting setup on existing customer databases

- Loading a chart deletes records. When a company gets a chart for the first time and has no journal items, the loader unlinks with `force_delete` every record of `account.move` and of the template models for that company (`addons/account/models/chart_template.py:241-255`; "existing accounting" means at least one `account.move.line`, `addons/account/models/company.py:1136-1140`). On a tenant that already has journals, taxes or fiscal positions created by other modules or by hand, these records would be removed. The `chart_of_accounts_kr` step must therefore run right after install on a fresh tenant and refuse a company that has records in those models without a chart.
- When journal items already exist, the loader keeps them and loads on top (`chart_template.py:244`), which can mix a non-Korean setup with the KR chart; the step should stop and leave the decision to an operator.
- KRW cannot be set after journal items exist; the existing step already stops there (`saas/infrastructure/odoo_scripts/run_setup.py:7`).
- The KR chart turns on anglo-saxon accounting and sets a stock valuation account (`addons/l10n_kr/models/template_kr.py:19, 37`). Stage 8 replenishment and POS flows were tested on a company without a chart (project memory), so their accounting side effects after a chart is loaded are untested.
- Only company 1 gets the country at template build (`saas/infrastructure/postgres_admin.py:46-49`); a second company made later by the customer has no chart unless the step runs again (the step is idempotent by design, so a re-run through `package-apply` would cover it).
- Changing the proof type is blocked after the tax lock date (`addons/l10n_kr/models/account_move.py:36-42`); a wrong partner default (`res_partner.py:16-26`) puts documents into wrong VAT boxes, and BRN is checked only by checksum (section 3.3).

### 5.2 Upgrade cost

- `account` is the largest dependency of the base bundles; `l10n_kr` alone loads 4091 lines of report XML (`general_tax_report.xml` 2196 + `simplified_tax_report.xml` 1895). Refreshing 4 templates with `-u base` took 982 s (`docs/implementation/b2b-custom-package/01-package-model.md:145`); every template that gains `account`, `hr` and the new modules adds to that.
- The default module list of `upgrade-cell` is code: `('agentic_smb', 'agentic_smb_replenishment')` (`saas/infrastructure/composition.py:122`, used at `saas/infrastructure/cli.py:387`). New custom modules (`agentic_smb_accountant`, `_billing`, `_booking`) must be added there or named with `--module`. `agentic_smb_pos_sales` is not in that list today either.
- Project memory records that `-u <module>` fails on databases with `website` when a view is added, and `-u base` is used instead; every new view in our modules carries that cost.

### 5.3 Template size and provisioning time

- Measured: Starter 107 modules / 76 MB, Growth 184 / 110 MB, Full 237 / 124 MB; clone 8.1 s to 18.0 s (`docs/implementation/saas-agent-platform/phase0/phase0-measurements.json:25-62`). Provisioning a package from the 17-module core with 57 modules installed took 57.4 s (`01-package-model.md:140`). The base bundles are not in any template that a non-POS package can copy (section 2.2), so without `smb_os_tpl_base` each such customer pays the install time of `account`, `hr` and their companions.
- Loading `ko_KR` translations for all installed modules adds time to the template build and to any step that installs the language; this time is not measured.

### 5.4 Design risks

- Company-level acceptance checks need a new fact shape; all declared checks today are judged per store (`saas/domain/acceptance.py:251-263, 273-295`). A fact that is not read makes the acceptance `incomplete` (`:302-308`), so a missing reader blocks delivery.
- The accountant portal reads with `sudo()` inside a controller; a missing grant check on one route would expose another company's books. Every route needs an access test.
- The work export file is UTF-8 without a byte order mark and uses `;` as separator (`addons/hr_work_entry/wizard/hr_export_work_entries.py:77, 99, 118`); whether a spreadsheet program opens Korean names correctly is not known.
- `auto_post` recurring invoices are posted without the owner's look (`addons/account/models/account_move.py:7224-7254`), which conflicts with the draft-then-approve principle if it is used for variable amounts.
- Bookings need a concurrency-safe overlap check; Odoo gives no built-in capacity rule for `resource.resource`.

### 5.5 What reading code cannot verify

- Whether the current templates (`smb_os_tpl_core/starter/growth/full`) have a chart loaded, and why the default company of `smb_os_test` has none although the auto-load path exists (`addons/account/models/ir_module.py:88-104`).
- Which taxes the loader sets as company defaults for `kr` (depends on search order at `chart_template.py:786-793`).
- The quality of the Korean translations (`ko.po` files exist for `account`, `l10n_kr`, `hr`, `hr_attendance`, `hr_holidays`, `hr_work_entry`, `calendar`, `contacts`, `crm`, `sale`, `portal`), and how our own modules look in `ko_KR`.
- The default timezone of new `resource.calendar` records and the behavior of attendance-based work entries for real shifts.
- Install time and size of `smb_os_tpl_base`, and the accounting side effects of stock and POS flows once a chart exists.
- The file format the customer's accountant actually imports, and whether a portal page is preferred over an e-mailed file.

## 6. Tests that would be needed and existing ones to mirror

### 6.1 Control plane (`saas/`, no Odoo)

| Test | Mirror |
|---|---|
| New setup steps are known and in a fixed order; unknown steps refused | `saas/tests/unit/domain/test_package.py:60-61` (pins `SETUP_STEPS`), `:29-75` |
| New company-level checks are known, in order, judged `passed/failed/unknown` from company facts; an unread fact gives `unknown` | `saas/tests/unit/domain/test_package.py:63-75`, `saas/tests/unit/domain/test_acceptance.py:57, 88, 204-209` |
| Shipped catalog: the 7 new bundles resolve, their modules exist, `money.books` lists `account` and `l10n_kr`, no existing bundle gained a requirement, `platform.core` stays the only required bundle | `saas/tests/unit/test_bundle_catalog_json.py:130-196` |
| Every new bundle installs with its requirements for a Korean company; adding a bundle never removes a module; the accountant work bridge appears only with `hr_work_entry` | `saas/tests/integration/test_real_packages.py:49-74`, `saas/tests/integration/test_real_plans.py:74-88` |
| Stored package revisions written before the change still resolve (regression for principle 4.1.1) | `saas/tests/unit/application/test_change_package.py`, `saas/tests/unit/domain/test_package.py:77-84` |
| Template choice picks `smb_os_tpl_base` for a non-POS package and never a template with an extra module | `saas/tests/unit/application/test_provision_package.py`, `saas/domain/package.py:306-312` |
| Template build from bundles verifies the exact module set | `saas/tests/unit/application/test_build_plan_template.py` |
| Real clones: `chart_of_accounts_kr` and `language_ko` change a fresh clone once, are `unchanged` on a re-run, refuse a company with journal items, and the acceptance facts read them | `saas/tests/integration/test_odoo_shell_admin.py:148-224` (KRW and warehouse steps on clones of `smb_os_tpl_core` and Starter) |

### 6.2 Odoo modules (`custom_addons/`)

| Test | Mirror |
|---|---|
| Pure rules without Odoo: export period presets and validation, row mapping and signs, manifest totals reconcile, file names; contract next dates and idempotency key; booking slots, overlap, capacity and states | the import-free rule file `custom_addons/agentic_smb_replenishment/approval_states.py` and its tests in `custom_addons/agentic_smb_replenishment/tests/test_replenishment_approval.py` |
| Export: posted sales and purchases of the period only, refunds negative, drafts and cancelled excluded, BRN and proof type and e-document number present, evidence files included, totals equal the sum of tax lines | `addons/l10n_kr/tests/test_account_move.py:10-37` (`AccountTestInvoicingCommon` with a KR company) |
| Work bridge: the ZIP holds the same file as the standard export for each month | `addons/hr_work_entry/tests/test_work_entry.py:463-534` |
| Accountant portal: a portal user sees only granted companies and periods; expired or revoked grants give 403/404; another partner's grant id gives 404; each download is logged; only the owner grants and revokes | `addons/account/tests/test_portal_invoice.py`, `addons/account/tests/test_portal_attachment.py:12-33` (`AccountTestInvoicingHttpCommon`), `custom_addons/agentic_smb_replenishment/tests/test_replenishment_http.py` |
| Recurring billing: one draft invoice per contract period even when the cron runs twice; pause, end date; drafts are not posted; the proof type follows the partner and the e-document number is empty | `addons/account/tests/test_account_move_entry.py:78-100` (`auto_post` at date and monthly) |
| Bookings: two concurrent confirmations of the same slot leave one confirmed | `custom_addons/agentic_smb_replenishment/tests/test_monitor_concurrency.py`, `custom_addons/agentic_smb/tests/test_control_concurrency.py` |
| Upgrade: each new module installs and updates on a template clone (with `website` present) | the template refresh procedure in `docs/implementation/b2b-custom-package/01-package-model.md:145` |
