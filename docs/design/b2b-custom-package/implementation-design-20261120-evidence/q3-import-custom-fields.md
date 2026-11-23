# Q3. Reuse of Odoo import and custom-field machinery for 'data format adjustment'

Question: Which parts of Odoo's import and custom-field machinery can we reuse for this feature, how exactly, and what must we build ourselves?

Method: code reading only (no Odoo run, no tests). Every factual claim carries `path:line` relative to `C:\Users\aquap\Desktop\odoo`. Statements marked **[inference]** are not verified by running code. Statements marked **[judgment]** are recommendations.

Sections:
1. `base_import` internals (done)
2. Creating custom fields and models at runtime (done)
3. Target models in this repo's installed addons (done)
4. Undo per batch (done)
5. Existing intake code in our addons (done)
6. Recommendation (judgment) (done)

### Summary

- **Reuse from base_import:** file reading for xlsx, xls, csv and ods, sheet handling, encoding and separator detection, preview, header type and date/float format guessing, the first-pass field suggestion, and `_parse_import_data`. Write records through `BaseModel.load()`.
- **Do not reuse:** `base_import.mapping` as format memory, because it keeps only (model, column) → field. Do not use `execute_import` as the only test either: `load()` stops listing database errors after more than 10, Excel row numbers shift because empty rows are dropped, and records created through `name_create` are not returned.
- **Reuse from base for custom fields:** the `ir.model`, `ir.model.fields`, `ir.model.fields.selection`, `ir.access` and `ir.ui.view` create APIs. New `x_` models get no access rows automatically, and their generated list and search views show only the name. Non-admin requests must avoid x2many commands on these models. Runtime records must never carry a module xml id, or an upgrade deletes them.
- **Build ourselves:** format, column, rule, batch, line and schema-change records (on `smb.control.record`). Also: pure Korean conversion rules, an Agent draft tool pack, a full-row test, a two-step 'schema then import' commit, undo with reference checks and archive fallback, and a new Owl client action that reuses base_import components.
- **Not available everywhere:** `hr` is only in the growth and full plans. Bundle-built package databases and starter do not have `hr.employee`.

---

## 1. `base_import` internals

### 1.1 Module facts

- `base_import` depends only on `web` and is `auto_install: True` (`addons/base_import/__manifest__.py:24,27`). Its JS/XML/SCSS go into `web.assets_backend` with a `**` glob (`addons/base_import/__manifest__.py:32-36`), so every component below is loaded in the backend and can be imported by our own assets as `@base_import/...` (the module's own JS tests do this: `addons/base_import/static/tests/import_action.test.js:31`, `addons/base_import/static/tests/import_records.test.js:1`).
- Access (Odoo 20 CSV format with `operation` and `domain` columns): `base_import.mapping` gives `crud` to `base.group_user`; `base_import.import` gives `cru` to `base.group_user` restricted to `create_uid = user.id` (`addons/base_import/security/ir.access.csv:2-3`).
- No Community addon in this repo patches or imports the import action components (a grep for `@base_import/` in `addons/**/*.js` finds only the two test files above). So there is no in-tree precedent for extending the import screen; we would be the first.

### 1.2 Models

| Model | Kind | Fields | Where |
|---|---|---|---|
| `base_import.mapping` | regular | `res_model` (indexed), `column_name`, `field_name` | `addons/base_import/models/base_import.py:109-114` |
| `base_import.import` | transient, kept 12 h (`_transient_max_hours = 12.0`) | `res_model`, `file` (Binary, `attachment=False`), `file_name`, `file_type` | `addons/base_import/models/base_import.py:177-189` |
| `base` (abstract) | hook | `get_import_templates()` returns `[]`; models override it to list downloadable templates | `addons/base_import/models/base_import.py:83-94`; example override `addons/account/models/account_move.py:8332` |
| `res.users` | hook | `_can_import_remote_urls()` returns `True` | `addons/base_import/models/base_import.py:117-127` |

`base_import.mapping` is the only memory: one row per (model, lower-cased column name) → field path. It has no notion of file shape, sheet, conversion rule, value mapping, or original header text. The lookup is `mapping_fields.get(header.lower())` (`addons/base_import/models/base_import.py:899`), filled from a `search_read` on `res_model` (`:1037-1038`). It is written only after a successful non-empty import with headers (`:1598-1621`). The JS sends lower-cased trimmed column names (`addons/base_import/static/src/import_model.js:265`). This confirms decision E19: we need our own format records.

### 1.3 File upload and reading

- Upload route: `POST /base_import/set_file` writes `file`, `file_name`, `file_type` on an existing `base_import.import` record (`addons/base_import/controllers/main.py:16-24`). The client creates that record first with `orm.call("base_import.import", "create", [{res_model}])` (`addons/base_import/static/src/import_model.js:238-246`).
- Server tests skip the route and create the record with `file` bytes directly (`addons/product/tests/test_import_files.py:17-23`). We can do the same from our own controller or from an Agent tool.
- Dispatch: `_read_file(options)` tries, in order, the content-sniffed mimetype, the user-provided `file_type`, then the file extension, and calls `_read_<ext>` (`addons/base_import/models/base_import.py:376-419`). Mimetype table: csv, xls, xlsx, ods (`:44-49`).
- Readers. All of them drop fully empty rows and return `(file_length, rows)`:
  - `_read_xls` uses `xlrd`, returns sheet names into `options['sheets']`, picks `options['sheet']` or the first sheet (`:421-426`). Numbers become strings (int when integral), date cells become `datetime`/`date` objects, booleans become `'True'/'False'`, error cells raise `ValueError` with row/col (`:428-471`).
  - `_read_xlsx` uses `openpyxl` with `data_only=True` (formula results, not formulas) (`:474-480`). Same sheet handling (`:481-483`). Floats become strings, date cells become objects depending on number format, error cells raise (`:486-510`). Rich text becomes HTML only for columns mapped to HTML fields (`:512-526`, `:573-591`).
  - `_read_ods` uses the bundled `odf_ods_reader` (`:593-607`; `addons/base_import/models/odf_ods_reader.py`).
  - `_read_csv`: encoding from `options['encoding']` or `chardet` guess (written back to options) (`:618-629`); separator from options or auto-detected among `, ; \t space | unit-separator` by checking equal row width (`:640-658`); `quoting` must be one character (`:660-661`).
- Consequence for row numbers **[inference from the code above]**: because empty rows are dropped by every reader (`:467`, `:528`, `:603`, `:670`), the row index that base_import reports is not always the Excel row number. Our error list must keep its own mapping to the original sheet row if we want to show 'row 57 in Excel'.

### 1.4 Preview and header extraction: `parse_preview(options, count=10)`

`addons/base_import/models/base_import.py:1081-1221`. Steps:
1. `fields_tree = get_fields_tree(res_model)` (`:1097`).
2. Read file, take first `count` rows (`:1099-1104`).
3. If `has_headers`, pop the first row as headers; `header@lang` suffixes become language hints (`:1107-1116`, separator `@` at `:51`).
4. Header types from preview values: `_extract_headers_types` (`:800-831`) → `_extract_header_types` heuristics (`:676-767`): all `__export__` → id/relational; all digits → integer/float/monetary (+boolean for 0/1); true/false → boolean; floats with currency symbols and thousand/decimal separators (and it writes the guessed separators back into options) → float/monetary; date/datetime patterns (`_try_match_date_time`, `:769-798`, user language date format first, then `DATE_PATTERNS` `:1830-1858`) → date/datetime and the matched `date_format` is written back into options; otherwise text-like types.
5. Mapping suggestions (`_get_mapping_suggestions`, `:993-1044`), unless `keep_matches` keeps the client's mapping (`:1124-1127`).
6. Up to 5 example values per column, truncated to 50 chars (`:1162-1178`).
7. Batch flag from `options['limit']` (`:1180-1190`).
8. Return dict: `fields, matches, languages, headers, header_types, preview, options, advanced_mode, debug, batch, num_rows` (`:1192-1204`). On any exception it returns `{'error', 'preview'}` instead of raising (`:1205-1221`).

Note: `preview` only contains the first 10 rows (9 data rows). The 'sample values' column of our screen can use it, but value-level questions ('말일', '박과장') need a scan of the whole column, which base_import does not do **[fact: `count=10` default at `:1081`, slice at `:1104`]**.

### 1.5 Field tree and suggestion

- `get_fields_tree(model, depth=3)` (`:191-354`): starts with the External ID pseudo-field (`:258-267`), reads `fields_get` with `string, required, type, readonly, relation, translate, definition_record...` (`:271-274`), expands properties definitions (`:277-319`), skips `MAGIC_COLUMNS` and readonly fields (`:321-325`), adds `id`/`.id` subfields for many2one/many2many (`:338-343`) and recurses into one2many (`:344-350`).
  - Consequence: runtime-created `x_` fields appear in this tree automatically, because they are normal registry fields visible to `fields_get` **[inference; manual fields are loaded into the registry, see section 2]**. They appear only after the registry reloads, i.e. after the transaction that created them commits and the client calls `parse_preview` again.
- `_get_mapping_suggestion(header, fields_tree, header_types, mapping_fields)` (`:833-982`): (1) saved mapping wins with distance `-1` (`:898-904`); (2) exact case-insensitive match on technical name, current-language label or English label (`:906-926`); (3) fuzzy match restricted to type-compatible fields (`_filter_fields_by_types`, `:356-374`) with `difflib.SequenceMatcher` distance (`_get_distance`, `:984-991`), accepted only below `FUZZY_MATCH_DISTANCE = 0.2` (`:184`, `:957`); (4) `a/b` headers walk relational subfields (`:965-982`).
- `_deduplicate_mapping_suggestions` keeps only the closest column per field (`:1046-1079`).
- Limitation for Korean files **[inference]**: fuzzy matching is character-sequence distance on labels. A header like '거래처명' only matches if a field label or translation is close to it. With the Korean translation loaded, '거래처' vs field label '이름' will not match. This is exactly where the Agent proposal adds value; base_import's matcher is still useful as the cheap first pass that yields our 'auto-matched' status.

### 1.6 Import execution: `execute_import(fields, columns, options, dryrun=False)`

`addons/base_import/models/base_import.py:1534-1641`.
- Opens a savepoint (`:1561`). `_convert_import_data` re-reads the whole file, removes the header row, drops rows that are empty in mapped columns, and applies `options['skip']` (`:1223-1307`). It raises `ImportValidationError` if no field is mapped (`:1260-1261`) or row width differs (`:1265-1272`).
- `_parse_import_data` (`:1390-1443`) converts dates with `date_format`/`datetime_format` (`_parse_date_from_data`, `:1445-1475`), floats with thousand/decimal separators and currency symbols (`_parse_float_from_data`, `:1338-1359`; `_infer_separators`, `:1361-1388`; `_remove_currency_symbol`, `:1309-1336`), and binary/image URLs (`:1415-1441`).
- Pre-validation errors return immediately as `{'messages': [error.__dict__]}` (`:1567-1568`); `ImportValidationError` sets `type`, `message`, `record=False`, `not_matching_error=True`, `field_path`, `field_type` (`:61-80`). These errors stop at the first bad column; they are not per-row lists.
- `_handle_multi_mapping` concatenates several columns mapped to one char/text/html/many2many field (`:1667-1759`, separators `:53-58`).
- `_handle_fallback_values` replaces unmatched boolean/selection values with a chosen fallback or `skip` (`:1761-1828`).
- Calls `model.with_context(import_file=True, name_create_enabled_fields=..., import_set_empty_fields=..., import_skip_records=..., _import_limit=limit).load(import_fields, merged_data)` (`:1579-1587`).
- Dry run: `import_savepoint.close(rollback=dryrun)` (`:1590`), and the `finally` always rolls back if not closed (`:1591-1593`). So 'Test' runs the full ORM create path (constraints, onchange-free create, SQL constraints) and rolls back. This is the mechanism we want for our 'Test' button.
- Return value (`:1641`): the `load()` dict `{ids, messages, nextrow}` plus `name` (the `name` column values for display, `:1622-1632`) and optional `binary_filenames` (`:1638-1639`). `nextrow` is shifted by `skip` (`:1634-1637`).

### 1.7 `BaseModel.load()` and the message structure

`odoo/orm/models.py:943-1119`.
- `ids` are the ids of records created **or updated**, in file order (`:949-951`, `:1020-1021`, `:1040`). Rows with `id` (external id) or `.id` update existing records (`odoo/orm/models.py:4655-4686`).
- All-or-nothing per call: if any message has `type == 'error'`, the whole savepoint is rolled back and `ids = False` (`odoo/orm/models.py:1107-1109`). There is no 'import the good rows, skip the bad ones' mode in `load()` itself. Base_import's only row-skip mechanisms are `import_skip_records` (skip rows whose given field converted to `None`, `odoo/orm/models.py:1096-1098`) and `options['skip']`/`limit` windows.
- After a batch create fails, it retries record by record and logs every failing record (`odoo/orm/models.py:1034-1077`), but stops after more than 10 errors when errors exceed 1 in 10 rows (`:1072-1077`). **Consequence: a test run of 128 rows will not always list all error rows.** Our 'Test checks all 128 rows' requirement needs our own row-by-row validation pass (or repeated calls), not one `execute_import(dryrun=True)`.
- Message shape. From conversion: `{type, record (0-based index of the extracted record), field (technical), field_name (label), message, rows: {from, to}, moreinfo?, value?, field_type?, error_message?}` (`odoo/orm/models.py:1258-1274`, `:1237-1240`, `:1297`; `odoo/addons/base/models/ir_fields.py:595-606`). From database errors: `{rows, record, type, message, field?}` (`odoo/orm/models.py:1045-1053`). `moreinfo` is either a list of allowed selection labels (`odoo/addons/base/models/ir_fields.py:487`) or an `ir.actions.act_window` 'Possible Values' action (`:515-521`, `:595`).
- Converter details that matter to us (`odoo/addons/base/models/ir_fields.py`): selection matches case-insensitively on key, label or translated label (`:460-488`); many2one by name uses `name_search(name=value, operator='=')`, warns on multiple matches, and, if `name_create_enabled_fields[field]` is set, calls `name_create` for an unknown name (`:553-575`); otherwise raises 'No matching record found ...' with `value` (`:589-606`). Records created by `name_create` here are **not** included in `load()`'s `ids` **[inference: they are created inside conversion at `:571`, while `ids` is filled only from `_load_records`, `odoo/orm/models.py:1020-1040`]**. This matters for undo (section 4).

### 1.8 Options accepted (client default values)

From `addons/base_import/static/src/import_model.js:101-130` and `:829-922`, and the server test `addons/product/tests/test_import_files.py:35-53`:
`encoding`, `separator`, `quoting`, `float_thousand_separator`, `float_decimal_separator`, `date_format`, `datetime_format` (client converts human format to strftime, `:46-64`, `:169-174`), `advanced`, `has_headers`, `keep_matches`, `limit` (default 2000), `sheets`, `sheet`, `skip`, `tracking_disable`, plus per-field `import_skip_records`, `import_set_empty_fields`, `fallback_values`, `name_create_enabled_fields` (`:176-204`).

### 1.9 JS import action structure (Owl 3 style: `proxy`, `signal`, `useProps`)

- Client action `ImportAction`, registered as `registry.category("actions").add("import", ImportAction)` (`addons/base_import/static/src/import_action/import_action.js:309`). Opened with `{type: 'ir.actions.client', tag: 'import', params: {active_model, context}}` (`addons/base_import/static/src/import_records/import_records.js:28-35`). It reads `params.model || params.active_model` (`import_action.js:99-108`).
- The 'Import records' cog-menu entry is shown only for list/kanban/grid act_window views whose arch has `import` and `create` not false (`addons/base_import/static/src/import_records/import_records.js:41-49`, registered at `:53`). **So our views with `create="0"` (section 3) hide Odoo's own import entry.** We must open the action ourselves.
- `ImportAction` state: `filename, numRows, importMessages, importProgress, isPaused, isTested, previewError` (`import_action.js:42-53`). Handlers: `handleFilesUpload` (`:207-232`), `handleImport(isTest)` (`:234-282`, opens imported records afterwards via `openRecords`, `:127-142`), `onOptionChanged` (`:188-201`), `onFieldChanged` (`:292-294`). Batched mode when more than 100 rows (`:184-186`).
- Template `ImportAction` (`addons/base_import/static/src/import_action/import_action.xml:3-79`): control-panel buttons Test / Import / Resume / Upload (`:6-29`), then `ImportDataSidepanel` (`:31-41`) and `ImportDataContent` (`:42-52`).
- `ImportDataSidepanel` (`addons/base_import/static/src/import_data_sidepanel/import_data_sidepanel.js:7-79`, template `import_data_sidepanel.xml`): file name, sheet, header checkbox, formatting options, batch limit, tracking, binary files.
- `ImportDataContent` (`addons/base_import/static/src/import_data_content/import_data_content.js:8-118`, template `import_data_content.xml:3-115`): a table with columns 'File Column' (name + first preview value, tooltip with 5 values, `:45-61`), 'Odoo Field' (`SelectMenu` with groups basic/required/suggested/additional/relational, `:62-90`, groups built at `.js:33-48`), optional Language (`:91-102`), and a comments/errors cell with `ImportDataColumnError` and `ImportDataOptions` (`:103-109`).
- `ImportDataColumnError` (`addons/base_import/static/src/import_data_column_error/import_data_column_error.js:4-38`, `.xml:3-41`) shows grouped errors with 'at row N' and 'See possible values'.
- `ImportDataOptions` (`addons/base_import/static/src/import_data_options/import_data_options.js:5-77`) offers per-field 'Prevent import', 'Set value as empty', 'Skip record', 'Create new values' (many2one/many2many), or a selection fallback.
- `BaseImportModel` (`addons/base_import/static/src/import_model.js:83-924`), created by `useImportModel` (`:929-932`): `init` (`:238-246`), `updateData` → `parse_preview` (`:327-346`), `executeImport` loops batches calling `execute_import` (`:256-321`, `:410-453`, `:498-515`), error grouping (`:517-589`), column building (`:628-758`), comment rules (`:760-827`). The class and the hook are exported, so a subclass is possible.
- Extension points that exist: (a) `patch()` from `@web/core/utils/patch` works on class prototypes (`addons/web/static/src/core/utils/patch.js:1-40`, used widely, for example `addons/account/static/src/components/product_catalog/kanban_controller.js:2`); (b) Owl template extension with `t-inherit-mode="extension"` is used in this tree (for example `addons/calendar/static/src/core/web/activity_patch.xml`); (c) all components and `BaseImportModel` are exported ES modules, so a new client action can reuse them as children. There is no dedicated registry for import columns, statuses or side-panel blocks.
- What does not exist in the JS: a status column, an inline 'unknown value' question, value conversion rules, per-row error list with inline fix, 'create a new field' control, 'remember this format', or undo. Those must be ours.

### 1.10 Reuse verdict for section 1

| Need | Reuse from base_import | Build ourselves |
|---|---|---|
| Read xlsx/xls/csv/ods, sheets, encoding, separators | `base_import.import._read_file` and readers (`:376-674`) via a transient record | Keep original sheet row numbers (readers drop empty rows) |
| Header + preview | `parse_preview` (`:1081-1221`) | Full-column distinct-value scan for unknown values |
| Type guess, date/float formats | `_extract_header_types`, `_try_match_date_time` (`:676-798`) | Korean formats ('말일', '2024년 3월', '1,200원') as our conversion rules |
| Field suggestion | `get_fields_tree` + `_get_mapping_suggestions` as the first pass (`:191-354`, `:993-1044`) | Agent proposal, status per column, our format memory keyed by file shape |
| Test run | `execute_import(..., dryrun=True)` savepoint (`:1561-1593`) | Full row list (load stops after 10+ errors, `odoo/orm/models.py:1072-1077`), skip-bad-rows import |
| Real import | `execute_import` → `load()` | Batch record, created-vs-updated ids, ids of records created by `name_create`, undo |
| UI | `ImportDataContent`, `ImportDataColumnError`, `BaseImportModel` as building blocks | Status/memo column, inline questions, new-field panel, format memory panel |

---

## 2. Creating custom fields and models at runtime

### 2.1 Manual models (`ir.model`, `state='manual'`)

Facts from code:
- `ir.model.state` is `manual` by default (`odoo/addons/base/models/ir_model.py:248`). A manual model name must start with `x_` (`_check_model_name` → `_check_manual_name`, `:290-296`, `:559-566`) and contain only lowercase letters, digits, underscores and dots (`:295-296`).
- On create without `install_mode`, the default `field_id` adds one char field `x_name` labelled 'Name' (`:233-236`, `:244-245`). The ORM then uses `x_name` as `_rec_name` for custom models (`odoo/orm/model_classes.py:466-473`), and `x_active` is picked up as the active field when present (`:475-485`).
- `ir.model.create` flushes, re-runs `_setup_models__` and `init_models(... update_custom_fields=True)`, so the table exists in the same transaction (`odoo/addons/base/models/ir_model.py:454-470`). `name_create('My Model')` builds `x_my_model` (`:472-479`).
- The class is built from the `ir_model` row by `_add_manual_models` with `_custom=True`, `_module=False` (`odoo/orm/model_classes.py:567-609`; attributes from `odoo/addons/base/models/ir_model.py:542-557`).
- `model`, `state`, `abstract`, `transient` cannot be changed after create (`:433-436`).
- **Access rights are not created automatically.** `ir.model.create` creates no `ir.access` row (`:454-470`). In Odoo 20 access is `ir.access` (model `ir.access`, fields `model_id`, `group_id`, `operation` in `crud` subsets, `domain`; `odoo/addons/base/models/ir_access.py:64-81`, operations `:16-32`); `ir.model.access_ids` points to it (`odoo/addons/base/models/ir_model.py:249`). The model-level check is `_access_domain`: OR of group permissions AND all group-less restrictions (`odoo/orm/models.py:3601-3647`). With no permission row, `Domain.OR([])` is false, so only superuser/sudo can use the model **[inference from `:3647`]**. We must create at least: one `ir.access` for `agentic_smb.group_smb_user` (for example `r` or `cru`) and one for `agentic_smb.group_smb_manager` (`crud`), plus a group-less company restriction if the model has `x_company_id`. Our existing CSVs show the pattern (`custom_addons/agentic_smb/security/ir.access.csv:1-5`).
- Unlinking a manual model deletes fields pointing to it, its crons, its `ir.model.data`, drops the table and reloads the registry (`odoo/addons/base/models/ir_model.py:402-431`). Base models cannot be removed (`:366-373`).

### 2.2 Manual fields (`ir.model.fields`, `state='manual'`)

Facts from code:
- `state='manual'` by default (`odoo/addons/base/models/ir_model.py:629`); SQL check `state != 'manual' OR name LIKE 'x\_%'` (`:772-775`); `(model, name)` unique (`:770`); names must be valid PostgreSQL identifiers up to 63 chars (`:761-768`). `ttype` is any framework field type (`:570`, `:600`).
- Create flushes, re-runs `_setup_models__` for the model and its `_inherits` descendants and updates the schema (`:1162-1215`). So a field created on `res.partner` also appears on `res.users` (which `_inherits` `res.partner`) **[inference from `self.pool.descendants(models, '_inherits')` at `:1212`]**.
- Field attributes rebuilt at registry load by `_instanciate_attrs` (`:1511-1583`), loaded by `_add_manual_fields` (`odoo/orm/model_classes.py:612-622`; a broken manual field is logged and skipped, not fatal, `:620-622`).
- Per type, what we need to pass:

| Type | Required values | Notes and code |
|---|---|---|
| char | `name`, `model_id`, `ttype='char'`, `field_description` | `size`, `translate` (`odoo/addons/base/models/ir_model.py:1525-1533`) |
| integer, float, date, datetime, boolean, text | same | `index` allowed types per `_get_allowed_index_types` (`:702-714`) |
| monetary | same + `currency_field` | Without `currency_field` the model needs `currency_id` or `x_currency_id`, and it must be a many2one to `res.currency` (`_check_currency_field`, `:910-926`). `res.partner` has no `currency_id` field in base (no match in `odoo/addons/base/models/res_partner.py`), `product.template` has one (`addons/product/models/product_template.py:103`). So a monetary `x_` field on `res.partner` needs an extra `x_currency_id` first. **[judgment: prefer float with a unit label for '월 거래한도' on partners]** |
| selection | same + `selection_ids` (`ir.model.fields.selection` rows with `value`, `name`, `sequence`) or the deprecated `selection` string | `:601-604`, `:684-695`; selection rows unique per field (`:1748-1751`); creating rows on a base field is refused (`:1895-1902`); registry reload after create (`:1907-1914`) |
| many2one | same + `relation` (existing model) + `on_delete` (`set null` default, `restrict`, `cascade`) + optional `domain` | `relation` must exist (`:1191-1193`); required many2one cannot be `set null` (`:970-977`); `_instanciate_attrs` sets `comodel_name`, `ondelete`, `domain` (`:1548-1554`) |
| many2many | + `relation`; table/columns default `x_<t1>_<t2>_rel` | `:928-937`, `:1565-1573` |
| one2many | + `relation`, `relation_field` (an existing many2one) | `:1195-1205` |

- Changing `ttype` of an existing field is refused ('Changing the type of a field is not yet supported. Please drop it and create it again!', `:1242-1244`). Renaming is allowed one field at a time and renames the column (`:1249-1258`, `:1287-1302`). Changing the model is refused (`:1239-1240`). This supports decision E20: a type change must be planned as 'new field + converted copy + hide old field', with a conversion preview.
- Deleting a manual field drops its column (`_drop_column`, `:992-1025`) and is refused while a view still contains it, unless `force_delete` (`_prepare_update`, `:1089-1102`). This is a second reason to hide instead of delete.

### 2.3 Security on the metadata models (who may create fields)

- `ir.model`, `ir.model.fields`, `ir.model.fields.selection`, `ir.access` are `crud` for `base.group_erp_manager` only; `ir.ui.view` is `crud` for `base.group_system` only (`odoo/addons/base/security/ir.access.csv:3,12,16-17,30`). An office worker in `agentic_smb.group_smb_user` cannot create them directly.
- `ir.model`, `ir.model.fields`, `ir.model.fields.selection`, `ir.access` set `_allow_sudo_commands = False` (`odoo/addons/base/models/ir_model.py:231,584,1740`; `odoo/addons/base/models/ir_access.py:69`). For such comodels, one2many/many2many commands written from a sudo environment are re-run with `sudo(False).with_user(transaction.default_env.uid)` (`odoo/orm/fields_relational.py:834-839`, applied in `write_batch` at `:1029-1037`). The transaction's `default_env` is the first environment with a real uid (`odoo/orm/environments.py:704-705`), normally the request user.
- Consequence **[inference, untested]**: `env['ir.model'].sudo().create({...})` called in a request of a non-admin user will try to create the default `x_name` field through a command (`odoo/addons/base/models/ir_model.py:236`) as that user and fail with an access error. Our schema service must therefore create `ir.model`, then `ir.model.fields`, `ir.model.fields.selection` and `ir.access` with direct `create()` calls (no x2many commands), or run the schema step in a separate cursor whose first environment is the superuser. This must be covered by a test with a non-admin user.

### 2.4 Adding new fields to existing views at runtime

Facts from code:
- Community has no view-designer. The only runtime field UI is the debug menu 'Manage fields', which opens `ir.model.fields` filtered on the model (`addons/web/static/src/webclient/actions/debug_items.js:44-56`).
- The in-tree precedent for a runtime extension view is website's `save_oe_structure`: it builds `<data><xpath expr=... position=.../></data>` and creates `ir.ui.view` with `inherit_id`, `mode='extension'`, `arch` (`addons/website/models/ir_ui_view.py:539-568`). The same `ir.ui.view.create` call works for backend form/list views **[inference]**; `mode` defaults to `extension` when `inherit_id` is set (`odoo/addons/base/models/ir_ui_view.py:582`). `_check_xml` validates inheritance and the combined arch on create (`odoo/addons/base/models/ir_ui_view.py:441-470`).
- Anchors available in standard views: partner form notebook and pages `contact_addresses`, `sales_purchases`, `internal_notes` (`odoo/addons/base/views/res_partner_views.xml:184-185,293,308`); partner list `view_partner_tree` (`:13-18`); product template form notebook and `general_information` page (`addons/product/views/product_views.xml:35,84-85`); product list `product_template_tree_view` (`addons/product/views/product_template_views.xml:3`).
- Manual models without views fall back to generated views (`odoo/addons/base/models/ir_ui_view.py:3108-3113`): the default form shows all fields (`:2848-2889`), the default list and search show only `_rec_name` (`:2891-2909`). So for a new `x_` model we must generate at least a list view and a search view; the form can be generated by Odoo or by us.
- Recommended safe pattern **[judgment]**: one runtime extension view per (data format, target view), arch = `<xpath expr="//notebook" position="inside"><page name="x_smb_fmt_<id>" string="추가 항목"><group>...fields...</group></page></xpath>` for forms and `<xpath expr="//list" position="inside"><field name="x_..." optional="show"/></xpath>` for lists. Hiding = `active=False` on that view (keeps column and data). Avoid xpaths on fields that a module upgrade may move.

### 2.5 What happens on upgrade, duplication, backup and restore

| Event | Manual models and fields | Runtime views and `ir.access` rows | Source |
|---|---|---|---|
| Module upgrade (`-u`, including `-u base`) | Kept. `_process_end` only removes records that have an `ir.model.data` row of an updated module and were not reloaded (`odoo/addons/base/models/ir_model.py:2723-2750`). Manual fields are re-checked with `update_custom_fields=True` for every model that has manual fields (`odoo/modules/loading.py:565-572`). | Kept if they have no xml id of a module. Custom views (no module xml id) are validated at the end; a failure is only logged as a warning (`odoo/modules/loading.py:574-581`, `odoo/addons/base/models/ir_ui_view.py:2634-2648`). | fact |
| Same, but records created with an xml id prefixed by our module name (for example `agentic_smb_data_format.x_field_1`) | Would be deleted at the next upgrade of that module, because they are not in `loaded_xmlids` (`odoo/addons/base/models/ir_model.py:2736-2750`). base_import itself refuses such prefixes for imported records (`odoo/orm/models.py:4700-4709`). **Use no xml id or a non-module prefix such as `__smb_format__`.** `ir.access.is_standard` treats `__export__`, `__custom__`, `studio_customization` as non-standard (`odoo/addons/base/models/ir_access.py:139-156`). | same | fact + judgment |
| Uninstall of our module | If a manual many2one points to a model of our module, the field is deleted when that model goes (`odoo/addons/base/models/ir_model.py:408-409`). Manual fields on standard models stay. | Views without xml id stay. | fact + **[inference for the views]** |
| Parent view changes in an upgrade | A runtime view whose xpath target disappeared fails validation; Odoo logs a warning and continues (`odoo/modules/loading.py:576-581`). Rendering that form may then fail **[inference]**. | | fact + inference |
| Template clone (control plane `CREATE DATABASE ... TEMPLATE`) | Everything in PostgreSQL is copied, including `ir_model`, `ir_model_fields`, `x_` columns and tables, views, `ir_access` (`saas/infrastructure/postgres_tenant_database.py:59-80`), plus the filestore copy (`:93-96`). | same | fact (PostgreSQL template copy) |
| Backup / restore (`pg_dump -Fc` with exported snapshot, plus filestore archive) | Same as clone: schema and metadata travel together (`saas/infrastructure/pg_dump_backup.py:1-4,50-79`). | same | fact |
| Customer formats copied to another tenant | Not automatic. A new tenant is cloned from a template (`saas/tests/wiring.py:36`), not from another customer, so a customer's `x_` fields exist only in that customer's database. Sharing a format between customers needs an export/import of our format records plus re-creation of fields. | | fact + judgment |
| Multi-worker servers | Field creation marks the registry changed (`odoo/orm/environments.py:806-811`); on commit the change is signalled (`odoo/orm/environments.py:935-976`, `names.add('registry')` at `:955`, `_signal_changes` at `:976`) so other workers reload the registry. | | fact |

### 2.6 Reuse verdict for section 2

- Reuse as is: `ir.model` / `ir.model.fields` / `ir.model.fields.selection` create APIs, registry reload, schema update, `ir.ui.view` extension views, generated default form view.
- Build ourselves: a schema service that (a) validates and names fields (`x_smb_<slug>`, ASCII only, at most 63 chars, collision check), (b) creates `ir.access` rows for our groups, (c) creates the runtime views with stable anchors and records their ids, (d) hides by deactivating views (not deleting fields), (e) avoids x2many commands on the protected metadata models, (f) never assigns module xml ids, (g) records every created schema object in our own 'schema change' rows so undo and audit are possible.

---

## 3. Target models in this repo's installed addons

### 3.1 Which apps exist where

- Bundles (the B2B package unit): `platform.core` = `agentic_smb`; `sales.orders` = `sale_management`, `contacts`; `inventory.stock` = `stock`; `purchase.orders` = `purchase`; `pos.toss_sales` = `agentic_smb_pos_sales`; `inventory.replenishment` = `agentic_smb_replenishment` (`saas/config/bundles.json:3-47`). **No bundle installs `hr`.**
- Plans are cumulative (`saas/domain/plan.py:3`, `:44`): `starter` apps include `contacts, mail, calendar, project_todo, project, sale_management, purchase, stock, account, point_of_sale, agentic_smb, agentic_smb_replenishment` (`saas/config/plans.json:5`); `growth` adds `hr`, `hr_attendance`, `hr_holidays`, `hr_expense`, `hr_skills`, `crm`, `website`, ... (`saas/config/plans.json:10`); `full` adds more (`:14`).
- Templates used for copying: `smb_os_tpl_core`, `smb_os_tpl_starter`, `smb_os_tpl_growth` in the wiring (`saas/tests/wiring.py:36`); `smb_os_tpl_full` also exists per the stage 8 record (`docs/implementation/b2b-custom-package/08-customer-replenishment.md:837`). `smb_os_tpl_core` is built from `--bundles platform.core` only (`docs/implementation/b2b-custom-package/01-package-model.md:200`).
- Our manifests: `agentic_smb` depends only on `web` (`custom_addons/agentic_smb/__manifest__.py:9`); `agentic_smb_pos_sales` on `agentic_smb`, `sale_stock` (`custom_addons/agentic_smb_pos_sales/__manifest__.py:9`); `agentic_smb_replenishment` on `agentic_smb`, `purchase_stock` (`custom_addons/agentic_smb_replenishment/__manifest__.py:7`). None depends on `hr`.
- Conclusion (fact): `hr.employee` exists only in growth/full plan databases, never in a bundle-built package database and never in starter. The '박과장 not in the employee list' case must therefore target something that exists everywhere, or the data-format module must not hard-depend on `hr`.
- Person-like targets that exist without `hr` **[judgment on which to use]**: `res.users` (internal user); `res.partner.buyer_id` ('Buyer', many2one `res.users`, `addons/purchase/models/res_partner.py:46`, used to default `purchase.order.user_id`, `addons/purchase/models/purchase_order.py:174,516-517`); a supplier's contact person as a child partner (`parent_id`, `child_ids`, `function` 'Job Position', `odoo/addons/base/models/res_partner.py:303,306,347`); `res.partner.user_id` (salesperson, `:320`). For a supplier list, '담당자 박과장' most likely means the supplier's own contact (child partner with `function='과장'`), or our buyer (`buyer_id`). The inline question should offer both, plus 'create employee' only when `hr.employee` is in the registry.

### 3.2 `res.partner` fields useful for Korean supplier and customer lists

| Korean column (typical) | Field | Fact |
|---|---|---|
| 상호, 거래처명 | `name` | `odoo/addons/base/models/res_partner.py:301` |
| 사업자등록번호 | `vat` ('Tax ID') | `:326`; inverse `_inverse_vat` → `_check_vat` (`:1409-1416`); validation needs a country (`_run_vat_checks` returns unchecked when no country, `:1436-1437`); per-country check through `stdnum` (`:1509-1512`); the Korean hint is '123-45-67890 or 1234567890' (`:96`); `stdnum.kr` maps `vat` to `brn` (business registration number) (`.venv-smb/Lib/site-packages/stdnum/kr/__init__.py:24`). So with `country_id = KR`, an invalid 사업자등록번호 raises a validation error during import and shows up as an error row **[inference: import path calls the inverse on create]**. |
| 거래처 코드 | `ref` ('Reference', indexed) | `:307` |
| 대표자, 담당자 | child partner (`parent_id`, `function`) | `:303,306,347` |
| 전화, 이메일 | `phone`, `email` | `:370`, `:366` |
| 주소 | `street`, `zip`, `city`, `country_id` | `:357-362`; `country_id` also triggers VAT check (`inverse='_inverse_vat'`, `:362`) |
| 메모 | `comment` (HTML 'Notes') | `:341` |
| 업종 | `industry_id` | `:374` |
| 태그 | `category_id` (many2many tags) | `:343` |
| 결제 조건 ('말일', '익월 말일') | `property_supplier_payment_term_id` / `property_payment_term_id` (company dependent many2one `account.payment.term`) | `addons/account/models/partner.py:597,601`; payment term lines support `days_after_end_of_month`, `days_after_end_of_next_month`, `days_end_of_month_on_the` (`addons/account/models/account_payment_term.py:287-291`). So '말일' can be a value-mapping rule to an existing or new payment term, not necessarily a new `x_` field **[judgment]**. |
| 은행 계좌 | `bank_ids` (`res.partner.bank`) | `:339`. Sensitive data; **[judgment]** keep out of the first version. |
| 공급자 여부 | `supplier_rank` | `addons/account/models/partner.py:652` |

### 3.3 Product fields

- `product.template`: `name`, `type` (`addons/product/models/product_template.py:67`), `categ_id` (`:94`), `currency_id` (`:103`), `list_price` (`:117`), `standard_price` (`:123`), `is_storable` (`:131`), `uom_id` (`:160`), `seller_ids` → `product.supplierinfo` (`:168`), `barcode` (`:196`), `default_code` (`:202`). `product.product.default_code` (indexed) (`addons/product/models/product_product.py:54`).
- `product.supplierinfo` (vendor price list rows): `partner_id` (required, `ondelete='cascade'`), `product_name`, `product_code`, `uom_id`, `min_qty`, `price`, `currency_id`, `date_start`, `date_end`, `product_tmpl_id`, `delay` (`addons/product/models/product_supplierinfo.py:14-52`). A 'supplier price list' file maps here, not onto `product.template`.
- Units: the file's unit ('박스', 'kg') needs a value mapping to `uom.uom` (many2one by name, converter `name_search`, `odoo/addons/base/models/ir_fields.py:553-566`). Note that our replenishment checks refuse non-unit UoM in some paths (`custom_addons/agentic_smb_replenishment/models/replenishment.py:35`, test `custom_addons/agentic_smb_replenishment/tests/test_replenishment.py:535`), so a product import that sets 'dozen' or a box UoM can make a product unusable for replenishment.

### 3.4 Where extra fields can be shown

- Our addons add **no** inherited view on `res.partner`, `product.template` or `product.product` (no `inherit_id` to those models in `custom_addons/**/views/*.xml`; the only inherited views are on our own models, for example `custom_addons/agentic_smb_pos_sales/views/pos_sales_views.xml:112`, `custom_addons/agentic_smb_replenishment/views/monitor_views.xml:187,199`). So runtime extension views on partner/product forms do not collide with our own views.
- Standard anchors: partner form notebook (`odoo/addons/base/views/res_partner_views.xml:184`), partner list (`:18`), product form notebook (`addons/product/views/product_views.xml:84`), product list (`addons/product/views/product_template_views.xml:3`). l10n_kr adds only `l10n_kr_default_issuance_type` into `invoice_send_settings` (`addons/l10n_kr/views/res_partner_views.xml:3-10`).
- Our own models use `create="0" edit="0" delete="0"` widely (91 matches of `create="0"`, `edit="0"` or `import="0"` in `custom_addons/**/*.xml`; for example `custom_addons/agentic_smb_pos_sales/views/pos_sales_views.xml:5,20`). The base_import cog-menu entry hides itself when `create` is false (`addons/base_import/static/src/import_records/import_records.js:47-48`). This is intended: our control records are created only through services (`custom_addons/agentic_smb/models/control_record.py:137-145`). The data-format feature should target standard models (partner, product, supplierinfo) and new `x_` models, never our `smb.*` control models.

---

## 4. Undo per batch

### 4.1 What the import returns, and what it does not

- `execute_import` returns `load()`'s `ids` (`addons/base_import/models/base_import.py:1587`, `:1641`). These are the ids of records **created or updated**, in file order (`odoo/orm/models.py:949-951`, `:1020-1021`, `:1040`). The return value does not say which ids were created and which were updated; update happens when the row carries an external id that already exists or a `.id` (`odoo/orm/models.py:4655-4686`).
- On any error the whole call is rolled back and `ids` is `False` (`odoo/orm/models.py:1107-1109`). So a successful call is all-or-nothing for its window; there is no partial success to undo.
- Records created indirectly are not in `ids`: many2one values created by `name_create` when 'Create new values' is chosen (`odoo/addons/base/models/ir_fields.py:568-575`), one2many sub-records created through `a/b` columns (handled inside `_extract_records`/`_load_records`, `odoo/orm/models.py:1207-1228`), and anything created by `create()` overrides of the target model (for example the product template creates its variant) **[inference for the last case]**.
- No before-values are kept for updated records. base_import writes nothing to the chatter by default either, because the client sends `tracking_disable: true` (`addons/base_import/static/src/import_model.js:127-129`, `:500-506`).
- The only thing base_import persists after an import is `base_import.mapping` rows (`addons/base_import/models/base_import.py:1597-1621`). The `base_import.import` record itself is transient (`:177-181`).

So undo needs our own batch record. Nothing in base_import or `load()` can be reused for it except the `ids` list.

### 4.2 Side effects of deleting imported records

Facts from code:
- A required many2one without explicit `ondelete` defaults to `restrict` (`odoo/orm/fields_relational.py:269-279`). So `purchase.order.partner_id` (required, `addons/purchase/models/purchase_order.py:94-96`) and `sale.order.partner_id` (required, `addons/sale/models/sale_order.py:76-83`) block deleting a partner that has orders. `account.move.partner_id` is not required (`addons/account/models/account_move.py:429-436`), so the database alone would not block it **[inference: accounting has its own checks, not read here]**.
- Partners linked to users cannot be deleted (`odoo/addons/base/models/res_partner.py:1074-1083`).
- `product.supplierinfo.partner_id` is `ondelete='cascade'` (`addons/product/models/product_supplierinfo.py:14-16`): deleting an imported supplier silently deletes its vendor prices.
- Products: purchase and sale lines restrict (`addons/purchase/models/purchase_order_line.py:50`, `addons/sale/models/sale_order_line.py:98-102`), quants restrict (`addons/stock/models/stock_quant.py:47-50`), but `stock.move.product_id` is `ondelete='cascade'` (`addons/stock/models/stock_move.py:40-43`). Deleting a product can therefore cascade-delete draft stock moves. **Undo must check references itself, not rely on foreign keys.**
- Our own records restrict too: `smb.pos.sales.mapping.product_id` (`custom_addons/agentic_smb_pos_sales/models/pos_sales.py:625`) and `smb.replenishment.supplier.option.supplier_id` (`custom_addons/agentic_smb_replenishment/models/supply.py:54-55`) are `ondelete='restrict'`, and control records cannot be deleted at all (`custom_addons/agentic_smb/models/control_record.py:144-145`).
- Odoo's own 'delete if unused, otherwise archive' helper: `product.product._unlink_or_archive` tries `unlink` in a savepoint and archives on failure, splitting the set in halves (`addons/product/models/product_product.py:970-1003`). It is a usable precedent, but it catches every exception and archives, which hides the reason **[judgment: we want the reason per record, so we check references first and only then delete or archive]**.

### 4.3 Recommended design **[judgment]**

Records (names in section 6):
- `smb.data.import.batch`: one per real import. Keeps format revision, file hash, target model, actor, store, company, counts (created, updated, skipped rows, error rows), state (`imported`, `undone`, `partially_undone`), and the schema changes made for it.
- `smb.data.import.line`: one per touched record: `res_model`, `res_id`, `action` (`created`, `updated`, `created_reference` for records created to resolve a value such as a new contact or payment term), source row number (Excel row), and for `updated` a JSON of the old values of only the written fields.

Flow:
1. Before writing, our service resolves matching itself (for example by `vat` or `ref` or `default_code`), so it knows which rows are updates. It reads and stores the current values of the fields it will write.
2. Records needed to resolve values ('박과장' → new contact, '말일' → payment term) are created by our service before `load()`, not through `name_create_enabled_fields`, so each is recorded as `created_reference`.
3. It calls `load()` once for the accepted rows (rows the user chose to skip are removed from the matrix first), inside one savepoint, then writes the batch and lines in the same transaction. Created ids = returned ids minus the known update ids.
4. Undo runs in reverse order: restore old values on `updated` lines (refusing a line whose current value no longer equals what the import wrote, to avoid overwriting later edits, and listing it); for `created` and `created_reference` lines, check references (orders, moves, quants, POS mappings, supplier options, users, other batches) and delete when unused, otherwise archive (`active=False`) when the model has `active`, otherwise leave and report. New `x_` fields are not dropped; their runtime views are deactivated (decision E20).
5. Undo itself is a recorded, idempotent operation (same request-key pattern as `lookup`/`remember`, `custom_addons/agentic_smb/models/control_record.py:105-122`), and a second undo of the same batch returns the first result.

Limits to state in the UI: undo cannot restore records that other users changed after the import, and cannot remove a partner that is already used in an order (it is archived instead).

---

## 5. Existing intake code in our addons

### 5.1 What does not exist

- No spreadsheet or CSV reading in our addons: a search for `openpyxl`, `xlrd`, `import csv`, `csv.reader`, `base_import`, `.xlsx` in `custom_addons/**/*.py` and `*.js` finds nothing. Outside the addons, CSV/XLSX appear only in a usage-export test (`saas/tests/unit/application/test_usage_export.py`) and in one e2e script (`docs/implementation/saas-agent-platform/phase6/e2e_operations.py`). There is no paste intake, no alias table, no unit conversion table and no recipe/BOM code in our addons (no matches for `alias`, `glossary`, `synonym`, `recipe`, `bom`, `unit_factor`, `conversion` in `custom_addons/**/models`).
- The `*.intake` models are transient wizards for one service call each (for example `smb.pos.sales.mapping.intake`, `custom_addons/agentic_smb_pos_sales/models/pos_sales.py:931-945`; `smb.replenishment.supplier.option.intake`, `custom_addons/agentic_smb_replenishment/models/supply.py:147`), not file intake.

So the feature has no in-house parser to reuse; base_import is the only parser in the tree.

### 5.2 What can be reused as patterns or code

| Need | Existing code | How to reuse |
|---|---|---|
| Protected, store-scoped records that only services may write (format, rule, batch) | `smb.control.record`: `public_id`, `store_id`, `company_id`; `create`/`write`/`unlink` raise; `_make`, `_set`, `_scope`, `_lock` (`custom_addons/agentic_smb/models/control_record.py:125-166`) | Inherit it for `smb.data.format`, `smb.data.format.rule`, `smb.data.import.batch`, `smb.data.import.line` |
| Role check, savepoint, idempotency | `role` (`:69-72`), `atomic` (`:90-102`), `lookup` and `remember` with `smb.control.request` (`:105-122`) | Every user action (save format, test, import, undo, create field) takes a `request_key` like the intakes do (`custom_addons/agentic_smb_pos_sales/models/pos_sales.py:940`) |
| Revisioned 'external value → Odoo record' mapping with history | `smb.pos.sales.mapping`: `code` → `product_id`, `status` active/retired, `revision`, `created_by_id`, unique active index (`custom_addons/agentic_smb_pos_sales/models/pos_sales.py:617-638`); service `_map_product` / `_unmap_product` with manager role, scope, lock, idempotency, event (`:338-387`) | Same shape for value-mapping rules ('말일' → payment term, '박과장' → contact) and for format revisions. Retire instead of delete |
| Status per row shown as a badge | `smb.pos.sales.item.mapping_state` = mapped / unmapped / no_code, computed from the active mapping (`custom_addons/agentic_smb_pos_sales/models/pos_sales.py:597-606`), shown with `widget="badge"` (`custom_addons/agentic_smb_pos_sales/views/pos_sales_views.xml:7`) | Same idea for column status 'auto-matched', 'proposed', 'needs check', 'checked' |
| Storing an uploaded original file with hash, size and type limits | `smb.knowledge.document._register_source`: role, store membership, name/filename checks, extension whitelist, size limit, UTF-8 check, `raw_hash` (`custom_addons/agentic_smb/models/knowledge.py:44-70`); `raw_bytes` binary restricted to managers (`:36`); upload wizard `file_data` (`custom_addons/agentic_smb/models/knowledge_authoring.py:10-16`) | Keep the uploaded workbook on the batch with its hash; the hash plus header signature identifies 'same file shape' |
| Pure rule modules without Odoo (Clean Architecture domain layer) | `agentic_smb_pos_sales/pos_sales_rules.py` ('No Odoo is needed', `custom_addons/agentic_smb_pos_sales/pos_sales_rules.py:1-6`); bounded expression evaluation without Python execution (`custom_addons/agentic_smb_replenishment/inventory_expression_contract.py:1-30`) | Put conversion rules ('말일' → last day of month, '1,200원' → 1200, '3월 5일' with a year) and header signatures in a pure module, for example `data_format_rules.py`, tested without Odoo |
| Owl client action calling server methods with keys | Replenishment studio: Owl 3 component registered as an action (`custom_addons/agentic_smb_replenishment/static/src/studio/studio.js:1-5`, `:813`), `rpc()` wrapper over `orm.call` (`:150`), calls with a request key (`:160`), server endpoints `studio_bootstrap`, `studio_open`, `studio_validate_expression` (`custom_addons/agentic_smb_replenishment/models/studio.py:140,166`, `custom_addons/agentic_smb_replenishment/models/studio_expression.py:231-237`), assets declared in the manifest (`custom_addons/agentic_smb_replenishment/__manifest__.py:10-14`) | The mapping screen can follow this structure |
| Agent proposal as a draft, never a write | Tool packs declare tools with `kind` read/action and `effect` none/draft (`custom_addons/agentic_smb_pos_sales/tool_packs/pos.sales.json`; allowed effects `custom_addons/agentic_smb/tool_pack_contract.py:21`, `:86`) | A `data.format` pack with a read tool (file preview and existing fields) and one draft action (proposed data kind and mapping). The worker confirms in the screen; only our service writes |
| Reference checks before delete | POS mapping and supplier option restrict deletes (`custom_addons/agentic_smb_pos_sales/models/pos_sales.py:625`, `custom_addons/agentic_smb_replenishment/models/supply.py:54-55`) | Undo must check these explicitly (section 4.2) |

---

## 6. Recommendation **[judgment unless a path:line is given]**

### 6.1 Short answer to the question

| Part | Reuse | How |
|---|---|---|
| File reading (xlsx, xls, csv, ods), sheets, encoding, separators | Yes, as is | Create a `base_import.import` record for the user, write `file` with `BinaryBytes` (as `addons/base_import/controllers/main.py:20-24` and `addons/test_import_export/tests/test_security.py:15-20` do), call `parse_preview` and `_read_file` |
| Header types, date/float format guess | Yes | Use `parse_preview`'s `header_types` and the `date_format`/float separators it writes into `options` (`addons/base_import/models/base_import.py:676-798`) |
| First-pass field matching | Yes | `get_fields_tree` + `_get_mapping_suggestions` (`:191-354`, `:993-1044`); an exact match (distance 0) becomes 'auto-matched', a fuzzy match becomes 'proposed' |
| Column → field memory | No | `base_import.mapping` has only (model, column, field) (`:109-114`); keep our own format records (E19) |
| Date/float parsing of the final matrix | Yes | `_parse_import_data` (`:1390-1443`) after our own conversion rules |
| Writing records | Yes, but call `BaseModel.load()` directly | `load()` gives full ORM validation, savepoint and per-row messages (`odoo/orm/models.py:943-1119`). Calling it from our service (instead of `execute_import`) lets us remove skipped rows, apply our conversions, know which rows are updates, and avoid `name_create` side effects |
| Test run | Partly | Conversion errors are reported for every row (`odoo/orm/models.py:1258-1297`), but database/constraint errors stop after more than 10 (`:1072-1077`). Our test must run our own row checks first, then `load()` in a rolled-back savepoint, re-running in smaller windows when the cap message appears, so all 128 rows are covered |
| Custom fields and models | Yes | `ir.model`, `ir.model.fields`, `ir.model.fields.selection`, `ir.access`, `ir.ui.view` creates (section 2) through one schema service |
| Views for new fields | Yes, mechanism only | Runtime extension views (`addons/website/models/ir_ui_view.py:539-568` as precedent); Odoo's generated form for new models (`odoo/addons/base/models/ir_ui_view.py:2848-2889`); our own list/search views |
| Undo | No | Nothing reusable except `load()`'s `ids`; build batch and line records (section 4) |
| UI | Components yes, action no | Reuse `BaseImportModel`, `ImportDataContent`/`ImportDataColumnError` pieces and styles; build a new client action (6.4) |

### 6.2 Module and model names

- New addon `agentic_smb_data_format`, `depends: ['agentic_smb', 'base_import']`. Target models (`product.template`, `product.supplierinfo`, `hr.employee`, `account.payment.term`) are detected at runtime with `model in env`, because package databases may lack `product` or `hr` (section 3.1). It goes into a new bundle `data.format` in `saas/config/bundles.json` and is added to `starter` if the feature is part of every plan.
- Pure modules (no Odoo import, tested without a database, like `custom_addons/agentic_smb_pos_sales/pos_sales_rules.py:1-6`):
  - `data_format_rules.py`: header normalization and header signature (sheet name + normalized ordered headers → sha256), Korean value parsers ('말일' → last day of the month, '익월 말일', '1,200원', '3월 5일' with a reference year, '10%'), status rules for a column, x-field name builder (`x_smb_` + ASCII slug, at most 63 chars, `odoo/addons/base/models/ir_model.py:761-768`).
  - `data_format_contract.py`: the shape of an Agent proposal (data kind, columns, new field specs, questions) and its server-side validation, like the POS contracts.
- Models (all inheriting `smb.control.record`, `custom_addons/agentic_smb/models/control_record.py:125-166`):
  - `smb.data.format` ('data format'): name, target kind (`existing_model`, `new_model`), `res_model`, header signature, sheet name, header row, match key field (for example `vat`), revision, status (`active`, `retired`), `created_by_id`, `last_used_at`. Revisions as in `smb.pos.sales.mapping` (`custom_addons/agentic_smb_pos_sales/models/pos_sales.py:617-638`).
  - `smb.data.format.column` ('column mapping'): format, position, original header text, target field path or 'ignore', new-field spec (type, label, selection values, relation), value format (date pattern, unit, separators), memo, status (`auto_matched`, `proposed`, `needs_check`, `checked`), proposal source (`saved`, `odoo_match`, `agent`, `user`).
  - `smb.data.format.rule` ('conversion rule'): scope (format column, or store-wide for words like '말일'), kind (`value_map`, `date_keyword`, `number_unit`, `reference_link`), source value, target value (JSON), revision, status, created by.
  - `smb.data.import.batch` and `smb.data.import.line` ('import batch', section 4.3).
  - `smb.data.schema.change`: kind (`model`, `field`, `selection`, `access`, `view`), target metadata id, technical name, state (`shown`, `hidden`), batch or format that caused it.
  - Transient `smb.data.import.session` (working copy for one upload): link to the `base_import.import` record, file hash, chosen sheet, draft column rows, test result. 12-hour lifetime like base_import (`addons/base_import/models/base_import.py:181`).

### 6.3 Server flow

All steps are `@atomic` service methods with `role(...)`, store scope and a request key (`custom_addons/agentic_smb/models/control_record.py:69-122`).

1. **Open** (user): store the upload, create the `base_import.import`, `parse_preview(has_headers=True)`, read all rows once with `_read_file` keeping the original sheet row numbers, collect up to N distinct values per column, compute the header signature. If an active format with the same signature and target exists and every column is `checked`, return 'known format' so the screen can skip mapping (still show the test result).
2. **Propose** (user, Agent draft): layer (a) saved format, (b) base_import matches, (c) Agent draft for the remaining columns, the data kind, new-field specs and questions about unknown values. The Agent runs through a tool pack with one read tool and one `draft` action (`custom_addons/agentic_smb/tool_pack_contract.py:21`); the draft is validated by `data_format_contract` and stored only in the session.
3. **Answer** (user): each inline answer ('말일' = last day; '박과장' = new contact under the supplier, or link to user X) becomes a draft rule and sets the column to `checked`.
4. **Test** (user): our conversion over all rows → row errors with Excel row numbers; then `load()` of the converted rows in a savepoint that is always rolled back, re-run in windows when the 10-error cap appears. Columns that target fields not created yet are checked only by our type rules and left out of `load()`. **Do not create fields during a test**: a savepoint rollback after a registry change forces `_reset_registry_change()` (`odoo/orm/environments.py:1076-1077`), and registry changes are not thread-safe (`:806-809`).
5. **Create schema** (manager, separate transaction before the import): new `x_` fields/models, selections, `ir.access` rows, runtime views; each recorded as `smb.data.schema.change`. Direct `create()` calls only (section 2.3). Committing first lets the registry change be signalled (`odoo/orm/environments.py:955`, `:976`) before data is written, and a failed import afterwards leaves only hidden-able fields, not a half-built registry.
6. **Import** (user with create rights on the target): create reference records, then one `load()` of the accepted rows (rows the user chose to skip are removed), then batch and lines, then (if 'remember this format' is on) a new format revision with its columns and rules. Run `load()` as the user, not sudo, so `ir.access` domains and company restrictions apply (`odoo/orm/models.py:3601-3647`). Note the rights the user needs: `res.partner` create/delete needs `base.group_partner_manager` and update needs it too (`odoo/addons/base/security/ir.access.csv:56-57`); `product.template` needs `product.group_product_manager` (`addons/product/security/ir.access.csv:8`). The service should check these before the test and say which right is missing.
7. **Undo** (manager or the importer, decision for the user): section 4.3.

### 6.4 UI approach

Recommendation: **a new client action** (for example tag `agentic_smb_data_format.mapping`) that reuses base_import pieces, not a patch of `ImportAction`.

Reasons:
- The screen needs a different flow (propose → answer → test → create fields → import → undo), a status/memo column, inline questions, a new-field panel and a per-row error list. `ImportAction` hard-wires its own buttons and batch logic (`addons/base_import/static/src/import_action/import_action.xml:6-29`, `addons/base_import/static/src/import_action/import_action.js:234-282`), and `ImportDataContent` has a fixed three-column table (`addons/base_import/static/src/import_data_content/import_data_content.xml:33-113`). Patching both would touch almost every method and template, and every Odoo update of those files would need a re-check.
- A patch would also change Odoo's own import screen for every model and every user. A separate action leaves Odoo's import untouched as a fallback.
- What to reuse: `BaseImportModel` for options and formatting helpers (`addons/base_import/static/src/import_model.js:83-924`, exported), `ImportDataColumnError` for grouped errors (`addons/base_import/static/src/import_data_column_error/import_data_column_error.js:4-38`), the `SelectMenu` field picker groups logic (`addons/base_import/static/src/import_data_content/import_data_content.js:33-56`), the base_import SCSS classes, `FileInput` with the `/base_import/set_file` route (`addons/base_import/static/src/import_action/import_action.xml:19-28`). Structure the component like our replenishment studio (`custom_addons/agentic_smb_replenishment/static/src/studio/studio.js:150-160`, `:813`).
- Entry points: a menu 'Excel로 자료 올리기' in our app, and a cog-menu item registered in `registry.category("cogMenu")` next to Odoo's (`addons/base_import/static/src/import_records/import_records.js:53`) for partner and product lists.

### 6.5 Security groups

- `agentic_smb.group_smb_user`: upload, propose, answer, test; import into existing fields with an existing or new format, if the user also has the target model's create rights.
- `agentic_smb.group_smb_manager`: create new fields/models (schema step), retire formats and rules, undo any batch of the store.
- Optionally route the schema step through the existing owner approval flow (memory: owner approval screen plan) instead of a direct manager action. This is a user decision.
- Metadata writes (`ir.model*`, `ir.access`, `ir.ui.view`) happen only inside the schema service in sudo, after `role(..., 'manager')`, with direct creates (section 2.3).

### 6.6 Risks

| Risk | Where it comes from | Mitigation |
|---|---|---|
| Test misses rows after 10+ database errors | `odoo/orm/models.py:1072-1077` | Own row checks plus windowed `load()` re-runs |
| Excel row numbers differ from base_import row indexes | Empty rows dropped (`addons/base_import/models/base_import.py:467,528,603,670`) | Keep our own row map from the read |
| Private base_import methods change in an Odoo update | We call `_read_file`, `_get_mapping_suggestions`, `_parse_import_data` | Wrap them in one adapter class in our addon and cover it with a test that runs on every upgrade |
| Field creation fails for non-admin users through x2many commands | `odoo/orm/fields_relational.py:834-839` | Direct creates; test with a non-admin manager |
| Runtime records deleted at upgrade | Module xml ids (`odoo/addons/base/models/ir_model.py:2736-2750`) | Never give runtime records a module xml id |
| Runtime view breaks after an upgrade moves its anchor | `odoo/modules/loading.py:576-581` only warns | Anchor on `//notebook` and `//list`; after `upgrade-cell`, check every active runtime view with `_check_xml` and report |
| Type change of a created field | Refused (`odoo/addons/base/models/ir_model.py:1242-1244`) | New field + converted copy + hide old (E20) |
| Undo deletes dependent data | `product.supplierinfo` cascade, `stock.move` cascade (`addons/product/models/product_supplierinfo.py:14-16`, `addons/stock/models/stock_move.py:40-43`) | Reference checks first; archive when used |
| Korean header fuzzy matching is weak | Character-sequence distance (`addons/base_import/models/base_import.py:984-991`, threshold `:184`) | Agent proposal and saved formats carry most of the matching |
| `hr` missing in most databases | `saas/config/bundles.json`, `saas/config/plans.json:5,10` | Offer contact/user links by default; 'create employee' only when `hr.employee` exists |
| Monetary `x_` field on partner fails without a currency field | `odoo/addons/base/models/ir_model.py:910-926` | Use float with unit, or create `x_currency_id` first |

### 6.7 Existing tests to mirror

- Server-side import through `base_import.import` without HTTP: `addons/product/tests/test_import_files.py:14-55` (create record with file, `parse_preview`, `execute_import` with the full options dict).
- Parsing options (encoding, separator, float formats): `addons/test_import_export/tests/test_import_csv_magic.py` (for example `test_autodetect_encoding` at `:48`, `test_parse_float` at `:140`).
- Import privacy between users: `addons/test_import_export/tests/test_security.py:14-25`.
- Custom fields with registry reset: `TestCommonCustomFields` calls `self.env.transaction.will_change_registry()` in `setUp` and checks the registry is restored (`odoo/addons/base/tests/test_ir_model.py:440-475`); create/rename/remove with and without views (`:542-599`). Our schema tests should use the same base. The memory note on threaded tests and the Registry lock applies.
- Our service patterns: `custom_addons/agentic_smb_pos_sales/tests/test_catalog_mapping.py` (store-scoped mapping service, worker-only ingest at `:72`), `custom_addons/agentic_smb_replenishment/tests/test_studio_expression.py` (pure contract plus server validation), `custom_addons/agentic_smb_pos_sales/tests/test_pos_sales_http.py` (HTTP layer).
- UI: `addons/base_import/static/tests/import_action.test.js` (29 tests on the import action with mocked models, `:41`, `:79`) as the template for Hoot tests of the new client action.
