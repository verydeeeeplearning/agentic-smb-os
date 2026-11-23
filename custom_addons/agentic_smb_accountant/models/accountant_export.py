import hashlib
import io
import json
from collections import defaultdict
from datetime import timezone
from decimal import Decimal
from zipfile import ZIP_DEFLATED, ZipFile
from zoneinfo import ZoneInfo

import xlsxwriter

from odoo import api, fields, models
from odoo.fields import Domain

from odoo.addons.agentic_smb.api.records import ControlError, atomic, now

from ..accountant_rules import check_period, column_layout, evidence_filename, prior_period, signed, verify_totals

MOVES = {'out_invoice': '판매 청구서', 'out_refund': '판매 환불', 'in_invoice': '구매 청구서', 'in_refund': '구매 환불'}
FILES = {'application/pdf': 'pdf', 'image/png': 'png', 'image/jpeg': 'jpg', 'application/xml': 'xml', 'text/xml': 'xml'}
MAX_DOCS = 2000
MAX_EVIDENCE_BYTES = 24 * 1024 * 1024


def accountant_today(store):
    return now(store.env).replace(tzinfo=timezone.utc).astimezone(ZoneInfo(store.timezone)).date()


def check_accountant_role(store, codes):
    store.check_access('read')
    if store not in accountant_stores(store.env, codes):
        raise ControlError('accountant_role_required', 403)


def accountant_stores(env, codes):
    assignments = env['smb.role.assignment'].sudo().search([
        ('user_id', '=', env.uid), ('active', '=', True), ('template_id.active', '=', True),
        ('company_id', 'in', env.companies.ids), ('template_id.function_ids.code', 'in', codes),
    ])
    company_roles = assignments.filtered(lambda row: row.template_id.scope == 'company')
    sites = (assignments - company_roles).store_ids
    return env['smb.store'].search([('company_id', 'in', env.companies.ids), ('active', '=', True),
        ('member_ids', 'in', [env.uid]), '|', ('company_id', 'in', company_roles.company_id.ids), ('id', 'in', sites.ids)])


def accountant_export_fact(env, store):
    start, end = prior_period(accountant_today(store), 'month')
    try:
        env['smb.accountant.export']._build_archive(store, start, end, 'accounting')
    except ControlError:
        return {'accountant_export_runs': 0}
    return {'accountant_export_runs': 1}


class AccountantExport(models.Model):
    _name = 'smb.accountant.export'
    _inherit = 'smb.control.record'
    _description = '세무사 전달 자료'
    _order = 'id desc'

    name = fields.Char(required=True, readonly=True)
    requested_by_id = fields.Many2one('res.users', required=True, readonly=True, ondelete='restrict')
    start = fields.Date(required=True, readonly=True, string='시작일')
    end = fields.Date(required=True, readonly=True, string='종료일')
    checksum = fields.Char(required=True, readonly=True)
    document_count = fields.Integer(readonly=True, string='문서 수')
    attachment_id = fields.Many2one('ir.attachment', readonly=True, ondelete='restrict')
    report = fields.Json(readonly=True)

    def _access_domain(self, operation):
        domain = super()._access_domain(operation)
        if operation == 'read' and not self.env.su and not domain.is_false():
            return domain & Domain('store_id', 'in', accountant_stores(self.env, ('R1', 'R3')).ids)
        return domain

    @api.model
    @atomic
    def _build(self, store, start, end, *, scope='accounting', layout=None, store_result=True):
        store = store.with_env(self.env)
        check_accountant_role(store, ('R1', 'R3'))
        data = self._build_archive(store, start, end, scope, layout)
        if not store_result:
            return data
        row = self._make(store, {'name': data['filename'], 'start': start, 'end': end, 'checksum': data['checksum'],
            'document_count': data['report']['documents'], 'report': data['report'], 'requested_by_id': self.env.uid})
        attachment = self.env['ir.attachment'].sudo().create({'name': row.name, 'mimetype': 'application/zip',
            'raw': data['content'], 'company_id': store.company_id.id, 'res_model': self._name, 'res_id': row.id})
        row._set({'attachment_id': attachment.id})
        row._event('accountant.export_built', {'export_ref': row.public_id, 'checksum': row.checksum,
                                                'documents': row.document_count, 'scope': scope})
        return row

    @api.model
    def _build_archive(self, store, start, end, scope, layout=None):
        try:
            check_period(start, end, accountant_today(store))
            columns = column_layout(layout)
        except ValueError as error:
            raise ControlError(str(error), 422) from error
        if scope not in ('accounting', 'work', 'both'):
            raise ControlError('accountant_scope_invalid', 422)
        company = store.sudo().company_id
        if company.currency_id.name != 'KRW' or company.chart_template != 'kr':
            raise ControlError('accountant_kr_books_required', 422)
        work = scope in ('work', 'both')
        account = scope in ('accounting', 'both')
        result = io.BytesIO()
        report = {'from': start.isoformat(), 'to': end.isoformat(), 'documents': 0, 'evidence': 0, 'totals_minor': {},
                  'files': {}, 'purpose': '회계 대조용 자료'}
        with ZipFile(result, 'w', ZIP_DEFLATED) as bundle:
            def add(name, content):
                bundle.writestr(name, content)
                report['files'][name] = hashlib.sha256(content).hexdigest()

            if account:
                moves = self._account_moves(company, start, end)
                sheets, tax_groups = self._sheets(moves)
                rows = [row for sheet in sheets.values() for row in sheet]
                amounts = [row['tax'] for row in tax_groups.values()]
                try:
                    sums = verify_totals(rows, amounts)
                except ValueError as error:
                    raise ControlError(str(error)) from error
                workbook = self._workbook(columns, sheets, tax_groups)
                add('장부.xlsx', workbook)
                report.update(documents=len(rows), totals_minor={key: str(amount) for key, amount in sums.items()})
                for filename, content in self._evidence(moves):
                    add('증빙/' + filename, content)
                    report['evidence'] += 1
            if work:
                for filename, data in self._work_entries(company, start, end).items():
                    add('근무/' + filename, data)
            bundle.writestr('요약.json', json.dumps(report, ensure_ascii=False, indent=2).encode())
        raw = result.getvalue()
        return {'content': raw, 'checksum': hashlib.sha256(raw).hexdigest(),
                'filename': f'세무사자료_{start:%Y%m%d}_{end:%Y%m%d}.zip', 'report': report}

    def _account_moves(self, company, start, end):
        moves = self.env['account.move'].sudo().with_company(company).with_context(allowed_company_ids=[company.id]).search(
            [('company_id', '=', company.id), ('state', '=', 'posted'), ('move_type', 'in', tuple(MOVES)),
             ('invoice_date', '>=', start), ('invoice_date', '<=', end)], order='invoice_date,id', limit=MAX_DOCS + 1)
        if len(moves) > MAX_DOCS:
            raise ControlError('accountant_period_too_many_documents', 422)
        return moves

    def _sheets(self, moves):
        sheets = {'매출': [], '매입': []}
        taxes = defaultdict(lambda: {'base': Decimal(0), 'tax': Decimal(0)})
        for move in moves:
            partner = move.commercial_partner_id
            refund = move.move_type.endswith('_refund')
            kind = MOVES[move.move_type]
            row = {'invoice_date': move.invoice_date.isoformat(), 'number': move.name, 'kind': kind,
                   'partner': partner.display_name, 'vat': partner.vat or '',
                   'issuance': move.l10n_kr_issuance_type or '', 'electronic_ref': move.l10n_kr_edocument_number or '',
                   'untaxed': signed(move.amount_untaxed_signed, refund), 'tax': signed(move.amount_tax_signed, refund),
                   'total': signed(move.amount_total_signed, refund), 'residual': signed(move.amount_residual_signed, refund),
                   'payment_state': move.payment_state or ''}
            sheets['매출' if move.move_type.startswith('out_') else '매입'].append(row)
            for line in move.line_ids.filtered('tax_line_id'):
                key = line.tax_line_id.name, row['issuance'], kind
                taxes[key]['base'] += signed(line.tax_base_amount, refund)
                taxes[key]['tax'] += signed(line.balance, refund)
        return sheets, taxes

    def _workbook(self, columns, sheets, taxes):
        buffer = io.BytesIO()
        with xlsxwriter.Workbook(buffer, {'in_memory': True, 'strings_to_formulas': False, 'strings_to_urls': False}) as book:
            heading = book.add_format({'bold': True, 'bg_color': '#ECE8F4'})
            for name, rows in sheets.items():
                sheet = book.add_worksheet(name)
                sheet.write_row(0, 0, [label for _key, label in columns], heading)
                sheet.freeze_panes(1, 0)
                sheet.set_column(0, len(columns) - 1, 18)
                for index, row in enumerate(rows, 1):
                    sheet.write_row(index, 0, [row[key] if key is not None else '' for key, _label in columns])
            vat = book.add_worksheet('부가세 대조')
            vat.write(0, 0, '신고에 앞서 대조하는 자료입니다.')
            vat.write_row(1, 0, ['세금', '증빙 종류', '문서 종류', '공급가액', '세액', '합계'], heading)
            for index, (key, amount) in enumerate(sorted(taxes.items()), 2):
                vat.write_row(index, 0, [*key, amount['base'], amount['tax'], amount['base'] + amount['tax']])
        return buffer.getvalue()

    def _evidence(self, moves):
        columns = {move.id: move for move in moves}
        records = self.env['ir.attachment'].sudo().search([('res_model', '=', 'account.move'), ('res_id', 'in', moves.ids),
            ('mimetype', 'in', tuple(FILES)), ('type', '=', 'binary'), ('res_field', '=', False),
            ('company_id', 'in', (False, moves.env.company.id))], order='id')
        if sum(records.mapped('file_size')) > MAX_EVIDENCE_BYTES:
            raise ControlError('accountant_evidence_size_limit', 422)
        used = set()
        for attachment in records:
            move = columns[attachment.res_id]
            name = evidence_filename(move.invoice_date, MOVES[move.move_type], move.commercial_partner_id.display_name,
                                     move.name, FILES[attachment.mimetype], used)
            yield name, bytes(attachment.raw)

    def _work_entries(self, company, start, end):
        raise ControlError('accountant_work_export_unavailable', 422)

    def action_download(self):
        export = self._scope(active=True)
        check_accountant_role(export.store_id, ('R1', 'R3'))
        return {'type': 'ir.actions.act_url', 'url': f'/web/content/{export.attachment_id.id}?download=true', 'target': 'self'}
