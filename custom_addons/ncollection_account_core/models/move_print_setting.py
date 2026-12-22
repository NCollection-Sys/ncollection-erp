# -*- coding: utf-8 -*-
"""Request 06: Print Settings of ONE invoice / bill / credit note.

The Print Template of the document's kind (``ncollection.document.type``, ncollection_branding) and the company's
Configure Document Layout stay the DEFAULTS. A document may override some of them in its own
``ncollection.move.print.setting`` (one row per move, created on first save, deleted by Reset to Company Defaults).
Nothing here writes ``res.company``, ``base.document.layout`` or a document type: one invoice's settings never reach
another invoice or the company.

How it reaches the PDF: the one print pipeline asks ``ncollection.document.type._nc_print_options(record)``; for an
``account.move`` that answer is overlaid with this row (``_nc_apply``). The page (paper / orientation) travels in
the print context (``account.move._nc_print_context``), which ``ir.actions.report.get_paperformat`` honours, so
Preview, View and Print are still the same render. "Paid on" lines are Odoo's own (``print_with_payments`` of
``account.report_invoice_document``) from the invoice's real reconciled payments; the switch only shows or hides that
section, it never changes a payment or a state.

Who may change it: whoever may write the document (checked on every create / write / unlink). The Document Stamp
switch keeps its own stricter rule (``nc.document.stamp.mixin``): it is written through to the move.
"""
from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.addons.ncollection_core.models.document_print_setting import TRI


class MovePrintSetting(models.Model):
    """The shared settings (title, texts, colours, font, paper, columns, language...) and their rules live in
    ``nc.print.setting.mixin`` (ncollection_core); only what is particular to an accounting document is here."""
    _name = 'ncollection.move.print.setting'
    _inherit = ['nc.print.setting.mixin']
    _description = 'Print Settings of one accounting document'
    _check_company_auto = True
    _nc_document_field = 'move_id'

    move_id = fields.Many2one('account.move', required=True, ondelete='cascade', index=True, readonly=True)
    company_id = fields.Many2one(related='move_id.company_id', store=True, index=True)
    # ---- layout (empty = the document type / company default)
    template_id = fields.Many2one(
        'ncollection.document.type', string='Print Template', domain="[('report_ids.model', '=', 'account.move')]",
        help="Print this document with another Print Template of invoices (its colours, sections and columns).")
    show_payment_reference = fields.Selection(TRI, string='Payment reference', default='default', required=True)
    show_bank_details = fields.Selection(
        TRI, string='Bank details', default='default', required=True,
        help="The receiving bank account and the payment QR code printed with the payment communication.")
    stamp_mode = fields.Selection(related='move_id.nc_stamp_mode', readonly=False, string='Document Stamp')
    stamp_editable = fields.Boolean(related='move_id.nc_stamp_mode_editable')
    stamp_default_on = fields.Boolean(related='move_id.nc_stamp_default_on')
    move_type = fields.Selection(related='move_id.move_type')
    # ---- payment details
    show_payment_history = fields.Selection(
        TRI, string='Payment history', default='default', required=True,
        help="'Paid on <date> - <amount>' lines from the invoice's reconciled payments (Odoo's own). Default: as "
             "the report prints them. Hiding them changes nothing in the accounting.")

    _move_unique = models.Constraint('UNIQUE(move_id)', 'An accounting document has one set of Print Settings.')

    @api.constrains('template_id')
    def _check_template(self):
        for rec in self.filtered('template_id'):
            if 'account.move' not in rec.template_id.sudo().report_ids.mapped('model'):
                raise ValidationError(self.env._("%s is not a Print Template of invoices.",
                                                 rec.template_id.display_name))

    def _nc_apply(self, options):
        opts = super()._nc_apply(options)
        if self.show_payment_reference != 'default':
            opts['show_payment_reference'] = self.show_payment_reference == 'show'
        return opts
