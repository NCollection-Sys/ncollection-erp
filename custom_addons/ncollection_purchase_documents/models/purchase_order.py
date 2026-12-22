# -*- coding: utf-8 -*-
"""Request for quotation / purchase order: Duplicate, Files, and View = Print.

The new record comes from the model's own ``copy()`` (a new number, the draft RFQ state, no receipts, no bills, no
chatter history) and runs as the calling user, so it needs the same right as "New".

View (and the form's Preview, which Odoo does not have for a purchase) opens the very PDF Print produces: the
"Request for Quotation" while the order is still an RFQ (Odoo's Print RFQ), the "Purchase Order" once confirmed
(the order's Print), through nc.document.print.mixin.
"""
from odoo import models
from odoo.addons.ncollection_core.models.order_line_pricing import discount_totals_fields

_RFQ_STATES = ('draft', 'sent', 'to approve')


class PurchaseOrder(models.Model):
    _inherit = ['purchase.order', 'nc.order.discount.totals.mixin', 'nc.print.title.mixin', 'nc.duplicate.mixin',
                'nc.order.form.mixin',      # Form Layout, default lines
                'nc.print.setting.host.mixin',   # this document's Print Settings
                'nc.partner.roles.mixin',   # roles: Customer / Vendor badges
                'nc.attachment.mixin', 'nc.document.print.mixin']
    _name = 'purchase.order'
    _nc_print_setting_model = 'ncollection.purchase.print.setting'
    _nc_print_setting_view = 'ncollection_purchase_documents.view_order_print_setting_form'
    locals().update(discount_totals_fields())

    def _nc_print_report(self):
        self.ensure_one()
        if self.state in _RFQ_STATES:
            return self.env.ref('purchase.report_purchase_quotation')
        return self.env.ref('purchase.action_report_purchase_order')

    def _nc_print_kind_label(self):
        self.ensure_one()
        return (self.env._("Request for Quotation") if self.state in _RFQ_STATES
                else self.env._("Purchase Order"))
