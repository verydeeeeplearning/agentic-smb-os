import io

from openpyxl import Workbook

from odoo import http
from odoo.exceptions import AccessError, MissingError
from odoo.http import request


class ImportErrorDownload(http.Controller):
    @http.route('/smb/v1/data_import/<int:session_id>/errors', type='http', auth='user', methods=['GET'], readonly=True)
    def errors(self, session_id, **params):
        session = request.env['smb.data.import.session'].browse(session_id)
        try:
            session._scope()
            if params or not session.error_rows:
                return request.not_found()
        except (AccessError, MissingError):
            return request.not_found()
        book = Workbook()
        sheet = book.active
        sheet.title = '오류 행'
        sheet.append(['원래 행', '열', '값', '문제'])
        for item in session.error_rows:
            self._row(sheet, [item['row'], item['field'], item['value'], item['message']])
        return self._download(book, 'import-errors.xlsx')

    @http.route('/smb/v1/data_format/<int:format_id>/spreadsheet', type='http', auth='user', methods=['GET'], readonly=True)
    def format_spreadsheet(self, format_id, **params):
        try:
            fmt = request.env['smb.data.format'].browse(format_id)._scope()
            if params:
                return request.not_found()
            revisions = fmt.search([('store_id', '=', fmt.store_id.id), ('target_model', '=', fmt.target_model), ('signature', '=', fmt.signature)])
            batch = request.env['smb.data.import.batch'].search([('format_id', 'in', revisions.ids), ('status', '=', 'imported')], limit=1)
            target = request.env[fmt.target_model].with_context(allowed_company_ids=[fmt.company_id.id])
            visible = target.search([('id', 'in', batch.sudo().line_ids.mapped('record_id'))])
        except (AccessError, MissingError, KeyError):
            return request.not_found()
        book = Workbook()
        sheet = book.active
        sheet.title = '기억한 형식'
        columns = fmt.column_ids
        self._row(sheet, columns.mapped('heading'))
        for record in visible:
            row = []
            for column in columns:
                name = column.field_name
                value = record[name] if name and not column.ignored and name in target._fields else None
                row.append(value.display_name if hasattr(value, 'display_name') else value)
            self._row(sheet, row)
        return self._download(book, 'saved-format.xlsx')

    @staticmethod
    def _row(sheet, values):
        sheet.append(values)
        for cell in sheet[sheet.max_row]:
            if isinstance(cell.value, str):
                cell.data_type = 's'

    @staticmethod
    def _download(book, filename):
        buffer = io.BytesIO()
        book.save(buffer)
        return request.make_response(buffer.getvalue(), headers=[
            ('Content-Type', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'),
            ('Content-Disposition', f'attachment; filename="{filename}"'),
            ('X-Content-Type-Options', 'nosniff'), ('Cache-Control', 'no-store')])
