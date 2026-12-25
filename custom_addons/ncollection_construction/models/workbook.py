# -*- coding: utf-8 -*-
import io

import xlsxwriter

from odoo import api, models


class ConstructionWorkbook(models.AbstractModel):
    """The Excel side of the shared descriptions. Text is always written as text: a description that starts with "="
    stays a description and never becomes a formula."""
    _name = 'ncollection.construction.workbook'
    _description = 'Construction Excel files'

    @api.model
    def _open(self):
        stream = io.BytesIO()
        book = xlsxwriter.Workbook(stream, {'in_memory': True, 'strings_to_formulas': False, 'strings_to_urls': False,
                                            'strings_to_numbers': False})
        sheet = book.add_worksheet()
        if self.env['ncollection.construction.printable']._rtl():
            sheet.right_to_left()
        return stream, book, sheet

    @api.model
    def _formats(self, book, digits):
        number = '#,##0' + ('.' + '0' * digits if digits else '')
        styles = {'text': {}, 'money': {'num_format': number}, 'qty': {'num_format': '#,##0.00'},
                  'percent': {'num_format': '0.00"%"'},
                  'date': {'num_format': 'yyyy-mm-dd'}, 'int': {'num_format': '0'}}
        return {(kind, bold): book.add_format({**style, 'bold': bold, 'valign': 'top', 'text_wrap': kind == 'text'})
                for kind, style in styles.items() for bold in (False, True)}

    @api.model
    def _write(self, sheet, row, column, value, kind, formats, bold=False):
        style = formats[kind, bold]
        if value is None or value is False or value == '':
            sheet.write_blank(row, column, None, style)
        elif kind == 'date' and hasattr(value, 'year'):
            sheet.write_datetime(row, column, value, style)
        elif kind in ('money', 'qty', 'percent', 'int') and isinstance(value, (int, float)):
            sheet.write_number(row, column, value, style)
        else:
            sheet.write_string(row, column, str(value), formats['text', bold])

    @api.model
    def _rows_of(self, book, sheet, row, columns, rows, formats, bold=()):
        head = book.add_format({'bold': True, 'bg_color': '#E9EEF3', 'border': 1, 'text_wrap': True, 'valign': 'top'})
        for index, column in enumerate(columns):
            sheet.write_string(row, index, column['label'], head)
        for number, cells in enumerate(rows):
            row += 1
            for index, (value, column) in enumerate(zip(cells, columns)):
                self._write(sheet, row, index, value, column['type'], formats, number in bold)
        return row + 2

    @api.model
    def _document(self, payload):
        stream, book, sheet = self._open()
        formats = self._formats(book, payload['currency'].decimal_places)
        title = book.add_format({'bold': True, 'font_size': 14})
        sheet.write_string(0, 0, '%s %s' % (payload['title'], payload['number']), title)
        row = 2
        for label, value in payload['meta']:
            sheet.write_string(row, 0, label, formats['text', True])
            sheet.write_string(row, 1, str(value), formats['text', False])
            row += 1
        sheet.write_string(row, 0, self.env._("Currency"), formats['text', True])
        sheet.write_string(row, 1, payload['currency'].name)
        row += 2
        for section in payload['sections']:
            row = self._rows_of(book, sheet, row, section['columns'], section['rows'], formats,
                                section.get('bold', ()))
        for label, value in payload['totals']:
            sheet.write_string(row, 0, label, formats['text', True])
            self._write(sheet, row, 1, value, 'money', formats, True)
            row += 1
        sheet.set_column(0, 0, 24)
        sheet.set_column(1, 1, 44)
        sheet.set_column(2, 12, 15)
        book.close()
        return stream.getvalue()

    @api.model
    def _report(self, data):
        stream, book, sheet = self._open()
        formats = self._formats(book, max([c['digits'] for c in data['currencies'].values()] or [2]))
        sheet.write_string(0, 0, data['title'], book.add_format({'bold': True, 'font_size': 14}))
        sheet.write_string(1, 0,
                           ' - '.join(filter(None, [data['date_from'], data['date_to'], ', '.join(data['projects'])])))
        sheet.write_string(2, 0, data['help'])
        row = 4
        for card in data.get('kpis', []):
            sheet.write_string(row, 0, card['label'], formats['text', True])
            self._write(sheet, row, 1, card['value'], 'money', formats)
            sheet.write_string(row, 2, card['symbol'])
            row += 1
        row += 1 if data.get('kpis') else 0
        columns = data['columns'] + [{'label': self.env._("Currency"),
                                      'type': 'text'}] if data['currencies'] else data['columns']

        def cells(entry):
            return entry['cells'] + ([data['currencies'].get(entry['currency'], {}).get('name', '')]
                                     if data['currencies'] else [])
        row = self._rows_of(book, sheet, row, columns, [cells(r) for r in data['rows']], formats)
        for total in data['totals']:
            for index, (value, column) in enumerate(zip(cells(total), columns)):
                self._write(sheet, row - 1, index,
                            value if value is not None else (self.env._("Total") if not index else None),
                            column['type'] if value is not None else 'text', formats, True)
            row += 1
        sheet.set_column(0, len(columns), 18)
        sheet.freeze_panes(5, 0) if not data.get('kpis') else None
        book.close()
        return stream.getvalue()
