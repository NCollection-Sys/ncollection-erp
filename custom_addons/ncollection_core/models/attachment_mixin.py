# -*- coding: utf-8 -*-
"""The "Files" of a business document, for the list-view paperclip and its viewer.

Nothing new is stored. The files are Odoo's own ``ir.attachment`` rows of the record (``res_model`` = the model,
``res_field`` empty, so a binary field kept as an attachment is not a "file") and are read AS THE CALLING USER, so
Odoo's own rules decide what is visible: a user who cannot read the document cannot list, count or open its files,
in the same company or any other. The list only ever loads a COUNT (one grouped query for the page); the metadata is
fetched when the paperclip is clicked, and the content only when the viewer asks the standard ``/web/content`` /
``/web/image`` routes for it.

A model opts in by inheriting ``nc.attachment.mixin`` and putting ``nc_attachment_count`` with the
``nc_attachment_count`` widget in its list (ncollection_core/static/src/attachments).
"""
import operator as py_operator

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools import SQL

_OPERATORS = {'=': py_operator.eq, '!=': py_operator.ne, '>': py_operator.gt, '>=': py_operator.ge,
              '<': py_operator.lt, '<=': py_operator.le}


class NcAttachmentMixin(models.AbstractModel):
    _name = 'nc.attachment.mixin'
    _description = 'Files of a business document'

    nc_attachment_count = fields.Integer(
        string='Files', compute='_compute_nc_attachment_count', search='_search_nc_attachment_count',
        help="Number of files attached to this document (not the binary fields stored as attachments).")

    @api.depends()
    def _compute_nc_attachment_count(self):
        counts = dict(self.env['ir.attachment']._read_group(
            [('res_model', '=', self._name), ('res_id', 'in', self.ids), ('res_field', '=', False)],
            ['res_id'], ['__count']))
        for record in self:
            record.nc_attachment_count = counts.get(record.id, 0)

    def nc_get_attachments(self):
        """Metadata (never content) of this document's files, for the viewer, oldest first."""
        self.ensure_one()
        self.check_access('read')
        attachments = self.env['ir.attachment'].search([
            ('res_model', '=', self._name), ('res_id', '=', self.id), ('res_field', '=', False),
        ], order='id')
        return [{
            'id': attachment.id,
            'name': attachment.name or '',
            'mimetype': attachment.mimetype or '',
            'checksum': attachment.checksum or '',
            'type': attachment.type,
            'url': attachment.url if attachment.type == 'url' else '',
        } for attachment in attachments]

    # ------------------------------------------------------------------ filter and sort the WHOLE result set (R02)
    # Counted in the database with the same rule as the compute (this model's rows, not binary fields). Filtering
    # and sorting therefore cover every matching record, across pages, never the loaded page alone. Visibility of the
    # documents themselves is still decided by their own record rules (the domain only narrows them); a count reveals
    # no file name and no file the user could not already list on a document they can read.
    def _nc_attachment_counts_sql(self):
        return SQL("SELECT res_id, count(*) AS n FROM ir_attachment WHERE res_model = %s AND res_field IS NULL "
                   "AND res_id IS NOT NULL GROUP BY res_id", self._name)

    def _search_nc_attachment_count(self, operator, value):
        if operator not in _OPERATORS or isinstance(value, bool) or not isinstance(value, int):
            raise UserError(self.env._("Files can only be compared with a whole number (for example: more than 0)."))
        self.env['ir.attachment'].flush_model(['res_model', 'res_id', 'res_field'])
        compare = _OPERATORS[operator]
        sql_op = {'=': '=', '!=': '<>', '>': '>', '>=': '>=', '<': '<', '<=': '<='}[operator]

        # a sub-query, never a Python list of ids: the database does the work at any size (review M4)
        def ids_where(op):
            return SQL("SELECT res_id FROM ir_attachment WHERE res_model = %s AND res_field IS NULL "
                       "AND res_id IS NOT NULL GROUP BY res_id HAVING NOT (count(*) " + op + " %s)", self._name, value)
        if compare(0, value):
            # documents with NO file also match: exclude the ones whose count does not
            return [('id', 'not in', ids_where(sql_op))]
        return [('id', 'in', SQL("SELECT res_id FROM ir_attachment WHERE res_model = %s AND res_field IS NULL "
                                 "AND res_id IS NOT NULL GROUP BY res_id HAVING count(*) " + sql_op + " %s",
                                 self._name, value))]

    @api.model
    def _order_field_to_sql(self, alias, field_name, direction, nulls, query):
        if field_name != 'nc_attachment_count':
            return super()._order_field_to_sql(alias, field_name, direction, nulls, query)
        self.env['ir.attachment'].flush_model(['res_model', 'res_id', 'res_field'])
        expr = SQL("(SELECT count(*) FROM ir_attachment nc_att WHERE nc_att.res_model = %s AND nc_att.res_id = %s.id "
                   "AND nc_att.res_field IS NULL)", self._name, SQL.identifier(alias))
        return SQL("%s %s %s", expr, direction, nulls)
