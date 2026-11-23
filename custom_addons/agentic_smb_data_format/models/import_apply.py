from calendar import monthrange
from datetime import date

from odoo import fields, models
from odoo.exceptions import UserError

from odoo.addons.agentic_smb.api.records import atomic

from .. import data_format_rules as rules

_TRIAL_BLOCK = 10


class ImportApply(models.TransientModel):
    _inherit = 'smb.data.import.session'

    status = fields.Selection(selection_add=[('trialed', '행 시험을 마침'), ('imported', '가져옴')],
                              ondelete={'trialed': 'set default', 'imported': 'set default'})
    error_rows = fields.Json(readonly=True)
    error_summary = fields.Text(readonly=True, string='확인할 행')
    tested_rows = fields.Integer(readonly=True, string='시험한 행 수')
    batch_id = fields.Many2one('smb.data.import.batch', readonly=True, string='가져온 자료 묶음')
    skip_errors = fields.Boolean(string='고치지 않은 오류 행은 빼고 가져오기')

    def write(self, values):
        if set(values) == {'skip_errors'} and self._scope().status == 'trialed':
            return self._update(values)
        return super().write(values)

    def _target(self):
        target = super()._target()
        return target.with_context(allowed_company_ids=[self.store_id.company_id.id], default_company_id=self.store_id.company_id.id,
                                   default_x_company_id=self.store_id.company_id.id,
                                   mail_create_nosubscribe=True, mail_notify_force_send=False, tracking_disable=True, import_file=True)

    def _conversion_columns(self, *, trial):
        candidates = self._candidate_fields()
        choices = self.env['smb.data.schema.change'].sudo().search([('store_id', '=', self.store_id.id),
            ('target_model', '=', self.target_model), ('registry_model', '=', 'ir.model.fields.selection'), ('state', '=', 'hidden')])
        hidden = {}
        for item in self.env['ir.model.fields.selection'].sudo().browse(choices.mapped('registry_record_id')).exists():
            hidden.setdefault(item.field_id.name, set()).update((item.value, item.name))
        seen = set()
        columns = []
        for column in self.column_ids:
            if column.ignored:
                continue
            name = column.field_name
            if column.new_field_type and not name and trial:
                columns.append((column, None, {'type': column.new_field_type}))
                continue
            if column.status not in ('auto_matched', 'checked') or name not in candidates or name in seen:
                raise UserError(self.env._('각 열이 연결됐는지 확인하세요. 새 항목을 만들 계획이면 먼저 항목을 만드세요.'))
            seen.add(name)
            columns.append((column, name, {**candidates[name], 'hidden_choices': hidden.get(name, ())}))
        if not columns:
            raise UserError(self.env._('가져올 열을 하나 이상 선택하세요.'))
        return columns

    def _known_value(self, column, text, info, today):
        kind = info['type']
        if kind == 'selection' and text in info.get('hidden_choices', ()):
            raise ValueError(self.env._('이 선택 값은 숨겨져 있습니다.'))
        local = (column.confirmed_values or {}).get(text)
        service = self.env['smb.rule.service']
        if kind == 'many2one':
            if not text:
                return ''
            related = self.env[info['relation']].with_context(allowed_company_ids=[self.store_id.company_id.id])
            if info['relation'] == 'res.partner':
                if local and local.get('kind') == 'partner':
                    partner = related.browse(local['id']).exists()
                    if partner and partner.has_access('read'):
                        return str(partner.id)
                alias = service.resolve(self.store_id, 'import_value', text)['value']
                if alias and alias['model'] == 'res.partner':
                    return str(alias['id'])
            found = related.name_search(text, operator='=', limit=2)
            if len(found) != 1:
                raise ValueError(self.env._('이 이름에 맞는 기존 기록을 하나 고르세요.'))
            return str(found[0][0])
        if kind == 'datetime' and text:
            return fields.Datetime.to_string(fields.Datetime.to_datetime(text.replace('T', ' ')))
        if kind == 'date' or kind in ('float', 'monetary', 'integer'):
            try:
                return rules.interpret(text, kind, year=today.year)
            except ValueError:
                hint = local or service.interpret(self.store_id, text)['value']
                if hint:
                    if kind == 'date' and hint['kind'] in ('month_end', 'approximate_day'):
                        last = monthrange(today.year, today.month)[1]
                        day = last if hint['kind'] == 'month_end' else hint['day']
                        return date(today.year, today.month, day).isoformat()
                    if kind != 'date' and hint['kind'] == 'won':
                        return str(hint['amount_minor'])
                raise
        return rules.interpret(text, kind, year=today.year)

    def _existing(self, target, values):
        existing = target.browse()
        for key in rules.KEY_FIELDS:
            if not values.get(key):
                continue
            domain = [(key, '=', values[key])]
            if 'company_id' in target._fields:
                domain += [('company_id', 'in', (False, self.store_id.company_id.id))]
            existing |= target.search(domain, limit=2)
        if len(existing) > 1:
            raise ValueError(self.env._('기준값이 여러 기록과 일치합니다.'))
        return existing

    def _prepare_rows(self, *, trial, skipped=()):
        target = None if trial and self.target_model == 'new' else self._target()
        columns = self._conversion_columns(trial=trial)
        row_map = [(number, cells) for number, cells in self.row_map if number not in skipped]
        today = fields.Datetime.context_timestamp(self.with_context(tz=self.store_id.timezone), self.create_date).date()
        errors, pending_rows = [], []
        for column, name, _info in columns:
            if name in rules.KEY_FIELDS:
                for number in sorted(rules.duplicate_rows(row_map, column.position)):
                    errors.append({'row': number, 'field': column.heading, 'value': '', 'message': '파일 안에서 기준값이 반복됩니다.'})
        rejected = {row['row'] for row in errors}
        for number, cells in row_map:
            converted = {}
            for column, name, info in columns:
                raw = cells[column.position].strip()
                try:
                    if name is None:
                        rules.interpret(raw, info['type'], year=today.year)
                        continue
                    converted[name] = self._known_value(column, raw, info, today)
                except (TypeError, ValueError):
                    errors.append({'row': number, 'field': column.heading, 'value': raw, 'message': '연결한 항목의 형식에 맞지 않습니다.'})
                    rejected.add(number)
            if number in rejected:
                continue
            try:
                previous = self._existing(target, converted) if target is not None else None
            except ValueError as error:
                errors.append({'row': number, 'field': '', 'value': '', 'message': str(error)})
                continue
            pending_rows.append((number, previous, converted))
        names = [name for _column, name, _type in columns if name]
        paths = ['.id', *(f'{name}/.id' if info['type'] == 'many2one' else name for _column, name, info in columns if name)]
        return target, names, paths, pending_rows, errors

    @staticmethod
    def _load_rows(target, names, paths, entries):
        return target.load(paths, [[str(old.id) if old else '', *(values[name] for name in names)] for _row, old, values in entries])

    @staticmethod
    def _load_errors(result, entries):
        errors = []
        for message in result['messages']:
            if message.get('type') != 'error':
                continue
            offsets = message.get('rows') or {}
            index = offsets.get('from', 0)
            number = entries[index][0] if 0 <= index < len(entries) else entries[0][0]
            errors.append({'row': number, 'field': message.get('field') or '', 'value': '', 'message': message['message']})
        return errors

    @atomic
    def _trial(self):
        self._scope()
        self._lock()
        if self.status not in ('checked', 'mapping', 'trialed'):
            raise UserError(self.env._('파일을 열고 열 연결을 확인하세요.'))
        target, names, paths, rows, errors = self._prepare_rows(trial=True)
        if names and target is not None:
            for start in range(0, len(rows), _TRIAL_BLOCK):
                block = rows[start:start + _TRIAL_BLOCK]
                point = self.env.cr.savepoint()
                try:
                    result = self._load_rows(target, names, paths, block)
                    errors.extend(self._load_errors(result, block))
                finally:
                    point.close(rollback=True)
        errors.sort(key=lambda row: (row['row'], row['field']))
        self._update({'status': 'trialed', 'error_rows': errors, 'tested_rows': self.row_count,
                      'error_summary': '\n'.join(f'{row["row"]}행 {row["field"]} {row["message"]}' for row in errors)})
        return self

    @atomic
    def _import(self):
        self._scope()
        self._lock()
        if self.batch_id:
            return self.batch_id
        if self.status != 'trialed':
            raise UserError(self.env._('모든 행을 시험한 뒤 가져오세요.'))
        if self.error_rows and not self.skip_errors:
            raise UserError(self.env._('오류를 고치거나 해당 행을 빼고 가져오도록 선택하세요.'))
        target, names, paths, rows, errors = self._prepare_rows(trial=False, skipped={row['row'] for row in self.error_rows or []})
        if errors or not rows or not names:
            raise UserError(self.env._('가져올 행과 연결을 다시 확인하세요.'))
        old_rows = target.browse(sorted({item.id for _number, item, _choices in rows if item}))
        if old_rows:
            old_rows.lock_for_update(allow_referencing=True)
        before = [self._snapshot(old, names) if old else {} for _number, old, _values in rows]
        result = self._load_rows(target, names, paths, rows)
        if not result['ids'] or len(result['ids']) != len(rows) or self._load_errors(result, rows):
            raise UserError(self.env._('자료가 달라져 가져오지 못했습니다. 다시 시험하세요.'))
        values = []
        for (number, old, _raw), original, assigned in zip(rows, before, result['ids']):
            record = target.browse(assigned)
            current = self._snapshot(record, names)
            changed = {name: value for name, value in original.items() if current[name] != value}
            values.append({'row_number': number, 'record_id': assigned, 'operation': 'updated' if old else 'created',
                           'previous': changed, 'written': {name: current[name] for name in changed} if old else current,
                           'record_updated_at': record.write_date.isoformat() if record.write_date else False})
        batch = self.env['smb.data.import.batch']._record(self, values)
        self._update({'status': 'imported', 'batch_id': batch.id})
        return batch

    @staticmethod
    def _snapshot(record, names):
        result = {}
        for name in names:
            value = record[name]
            if record._fields[name].type == 'many2one':
                value = value.id or False
            elif hasattr(value, 'isoformat'):
                value = value.isoformat()
            result[name] = value
        return result

    def action_trial(self):
        return self._trial()._form()

    @atomic
    def action_reopen_mapping(self):
        self._scope()
        self._lock()
        if self.status != 'trialed':
            raise UserError(self.env._('행 시험을 마친 기록에서 연결을 다시 고를 수 있습니다.'))
        self._update({'status': 'mapping', 'skip_errors': False})
        return self._form()

    def action_import(self):
        self._import()
        return self._form()

    def action_download_errors(self):
        self._scope()
        if not self.error_rows:
            raise UserError(self.env._('내려받을 오류 행이 없습니다.'))
        return {'type': 'ir.actions.act_url', 'url': f'/smb/v1/data_import/{self.id}/errors', 'target': 'download'}
