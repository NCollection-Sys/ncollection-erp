# -*- coding: utf-8 -*-
"""Quotation / sales order: Duplicate, and Preview that shows the document Print produces.

Odoo's Preview opens the customer-portal page of the order, which is a DIFFERENT template from the printed
quotation (``sale.report_saleorder``): what the user previewed was never what the PDF contained. Here Preview opens
the same report with the same context as Print (served inline by ncollection_core's ``/ncollection/document/view``
endpoint), so the two cannot differ.
"""
from odoo import models
from odoo.addons.ncollection_core.models.order_line_pricing import discount_totals_fields


class SaleOrder(models.Model):
    _inherit = ['sale.order', 'nc.order.discount.totals.mixin', 'nc.print.title.mixin', 'nc.duplicate.mixin',
                'nc.order.form.mixin',      # Form Layout, default lines
                'nc.print.setting.host.mixin',   # this document's Print Settings
                'nc.partner.roles.mixin',   # roles: Customer / Vendor badges
                'nc.document.print.mixin']
    _name = 'sale.order'
    _nc_print_setting_model = 'ncollection.sale.print.setting'
    _nc_print_setting_view = 'ncollection_sale_documents.view_order_print_setting_form'
    locals().update(discount_totals_fields())

    def _nc_print_report(self):
        """The report action Print uses for a quotation / order."""
        return self.env.ref('sale.action_report_saleorder')

    def _nc_print_kind_label(self):
        """A quotation until it is confirmed, then a sales order (the two titles the printed document carries)."""
        self.ensure_one()
        return self.env._("Quotation") if self.state in ('draft', 'sent') else self.env._("Sales Order")

    def action_preview_sale_order(self):
        """Preview = the printed quotation / order (nc.document.print.mixin), not the customer portal page."""
        return self.action_nc_view()
