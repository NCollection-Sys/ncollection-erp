# -*- coding: utf-8 -*-
"""The Excel files, and the PDF of a report. Every figure is read again AS THE USER when the file is made: the browser
sends what to print (a document, or a report with its filters), never the numbers."""
import json

from werkzeug.exceptions import Forbidden, NotFound

from odoo import http
from odoo.exceptions import AccessError
from odoo.http import content_disposition, request

XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'


class ConstructionFiles(http.Controller):

    def _file(self, content, name, mimetype):
        return request.make_response(content, headers=[
            ('Content-Type', mimetype), ('Content-Length', len(content)),
            ('Content-Disposition', content_disposition(name)), ('Cache-Control', 'no-store'),
            ('X-Content-Type-Options', 'nosniff')])

    def _may_export(self):
        if not request.env.user.has_group('base.group_allow_export') \
                or not request.env.user.has_group('ncollection_construction.group_reader'):
            raise Forbidden()

    @http.route('/ncollection/construction/document/<string:model>/<int:record_id>/xlsx', type='http', auth='user',
                methods=['GET'], sitemap=False)
    def document(self, model, record_id, **_ignored):
        self._may_export()
        Model = request.env.get(model)
        ours = Model is not None and model.startswith('ncollection.construction.')
        if not ours or not hasattr(Model, '_construction_payload'):
            raise NotFound()
        record = Model.browse(record_id).exists()
        if not record:
            raise NotFound()
        try:
            record.check_access('read')
            payload = record._construction_payload()
        except AccessError:
            raise Forbidden() from None
        content = request.env['ncollection.construction.workbook']._document(payload)
        return self._file(content, record._nc_print_filename() + '.xlsx', XLSX)

    @http.route('/ncollection/construction/report/<string:kind>/<string:fmt>', type='http', auth='user',
                methods=['GET'], sitemap=False, readonly=False)
    def report(self, kind, fmt, filters='{}', **_ignored):
        self._may_export()
        try:
            filters = json.loads(filters)
        except ValueError:
            raise NotFound() from None
        Report = request.env['ncollection.construction.report']
        if fmt not in ('pdf', 'xlsx') or kind not in Report._catalogue():
            raise NotFound()
        try:
            data = Report.run(kind, filters)
        except AccessError:
            raise Forbidden() from None
        name = '%s %s' % (data['title'], data['date_to'])
        if fmt == 'xlsx':
            return self._file(request.env['ncollection.construction.workbook']._report(data), name + '.xlsx', XLSX)
        printout = request.env['ncollection.construction.report.print'].create({'kind': kind, 'filters': filters})
        action = request.env.ref('ncollection_construction.report_report')
        return self._file(action._render_qweb_pdf(action.report_name, printout.ids)[0], name + '.pdf',
                          'application/pdf')

    @http.route('/ncollection/construction/import/template/<string:kind>', type='http', auth='user', methods=['GET'],
                sitemap=False)
    def import_template(self, kind, **_ignored):
        Batch = request.env['ncollection.construction.import']
        if not Batch.has_access('create'):
            raise Forbidden()
        if kind not in Batch._specs():
            raise NotFound()
        return self._file(Batch._template_file(kind), 'construction-%s.xlsx' % kind.replace('_', '-'), XLSX)
