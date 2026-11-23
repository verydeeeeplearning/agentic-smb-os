import csv
import io
from pathlib import PurePath
from zipfile import BadZipFile, ZipFile

from odoo import api, models
from odoo.exceptions import UserError
from odoo.orm.fields_binary import BinaryBytes

from ..data_format_rules import MAX_COLUMNS, MAX_EXPANDED_BYTES, MAX_FILE_BYTES, MAX_ROWS

_TYPES = {'csv': 'text/csv', 'xls': 'application/vnd.ms-excel',
          'xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
          'ods': 'application/vnd.oasis.opendocument.spreadsheet'}


class ImportAdapter(models.AbstractModel):
    _name = 'smb.data.import.adapter'
    _description = '이 Odoo 버전의 파일 읽기 어댑터'

    @api.model
    def read_sheet(self, filename, raw, target):
        kind = PurePath(filename).suffix.lower().lstrip('.')
        if kind not in _TYPES or not 0 < len(raw) <= MAX_FILE_BYTES:
            raise UserError(self.env._('5 MB 이하의 CSV, XLS, XLSX, ODS 파일을 선택하세요.'))
        if kind in ('xlsx', 'ods'):
            self._check_archive(raw)
        options = {'quoting': '"'}
        # The base reader removes blank rows. The physical row reader restores their original positions.
        try:
            numbers = self._physical_rows(raw, kind, options) if kind != 'csv' else None
            reader = self.env['base_import.import'].create({'file_name': filename, 'file_type': _TYPES[kind],
                                                           'res_model': target, 'file': BinaryBytes(raw)})
            _length, rows = reader._read_file(options)
            if numbers is None:
                numbers = self._physical_rows(raw, kind, options)
        except (AttributeError, TypeError) as error:
            raise UserError(self.env._('현재 Odoo의 자료 읽기 방식과 연결되지 않습니다.')) from error
        except (ValueError, OSError, BadZipFile) as error:
            raise UserError(self.env._('파일을 읽지 못했습니다. 파일 형식과 셀 값을 확인하세요.')) from error
        if not rows or len(rows) != len(numbers):
            raise UserError(self.env._('자료에서 머리글과 원래 행 번호를 확인할 수 없습니다.'))
        width = len(rows[0])
        if width > MAX_COLUMNS or len(rows) > MAX_ROWS + 1 or any(len(row) > width and any(row[width:]) for row in rows):
            raise UserError(self.env._('머리글에 없는 열이 있습니다. 최대 5,000행과 128열까지 올릴 수 있습니다.'))
        values = [[cell.isoformat() if hasattr(cell, 'isoformat') else str(cell) for cell in row[:width]] for row in rows]
        values = [row + [''] * (width - len(row)) for row in values]
        return values[0], list(zip(numbers[1:], values[1:]))

    def _check_archive(self, raw):
        try:
            with ZipFile(io.BytesIO(raw)) as archive:
                if sum(item.file_size for item in archive.infolist()) > MAX_EXPANDED_BYTES:
                    raise ValueError
        except (ValueError, BadZipFile) as error:
            raise UserError(self.env._('압축된 스프레드시트가 너무 크거나 형식이 올바르지 않습니다.')) from error

    def _physical_rows(self, raw, kind, options):
        numbers = []
        if kind == 'csv':
            rows = csv.reader(io.StringIO(raw.decode(options['encoding'])), delimiter=options.get('separator') or ',', quotechar=options['quoting'])
            start = 1
            for cells in rows:
                if any(cell.strip() for cell in cells):
                    numbers.append(start)
                start = rows.line_num + 1
        elif kind == 'xlsx':
            from openpyxl import load_workbook

            book = load_workbook(io.BytesIO(raw), read_only=True, data_only=True, keep_links=False)
            try:
                sheet = book[book.sheetnames[0]]
                self._check_extent(sheet.max_row or 0, sheet.max_column or 0)
                numbers = [number for number, row in enumerate(sheet.values, 1) if self._nonempty(row)]
            finally:
                book.close()
        elif kind == 'xls':
            import xlrd

            book = xlrd.open_workbook(file_contents=raw)
            sheet = book.sheet_by_index(0)
            self._check_extent(sheet.nrows, sheet.ncols)
            numbers = [number for number in range(1, sheet.nrows + 1) if self._nonempty(sheet.row_values(number - 1))]
        else:
            from odoo.addons.base_import.models.odf_ods_reader import ODSReader
            from odf.table import Table, TableCell, TableRow
            from odf.teletype import extractText

            from xml.etree import ElementTree
            with ZipFile(io.BytesIO(raw)) as archive:
                elements = ElementTree.fromstring(archive.read('content.xml'))
            for element in elements.iter():
                for name, count in element.attrib.items():
                    if name.endswith('number-columns-repeated') and int(count) > MAX_COLUMNS:
                        raise ValueError('sheet is too wide')
            doc = ODSReader(file=io.BytesIO(raw))
            sheet = doc.doc.spreadsheet.getElementsByType(Table)[0]
            number = 1
            for row in sheet.getElementsByType(TableRow):
                repeat = int(row.getAttribute('numberrowsrepeated') or 1)
                cells = [extractText(cell) for cell in row.getElementsByType(TableCell)]
                if any(text.strip() and not text.startswith('#') for text in cells):
                    numbers.append(number)
                number += repeat
            self._check_extent(max(numbers, default=0), 0)
        if len(numbers) > MAX_ROWS + 1:
            raise UserError(self.env._('최대 5,000행까지 올릴 수 있습니다.'))
        return numbers

    @staticmethod
    def _nonempty(row):
        return any(value is not None and str(value).strip() for value in row)

    def _check_extent(self, rows, columns):
        if rows > MAX_ROWS + 1 or columns > MAX_COLUMNS:
            raise UserError(self.env._('최대 5,000행과 128열까지 올릴 수 있습니다.'))
