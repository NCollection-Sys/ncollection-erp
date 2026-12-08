# -*- coding: utf-8 -*-
"""N08: the line money columns reserve room for large amounts (a 1,107,408,157.54 total was cut with the chatter
open). The browser proof is six_evidence/n08; this guards the arch so a later view change cannot silently drop it."""
from lxml import etree

from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestMoneyColumnWidth(TransactionCase):

    def test_invoice_line_money_columns_have_a_fixed_width(self):
        for move_type in ('out_invoice', 'in_invoice'):
            arch = etree.fromstring(self.env['account.move'].with_context(default_move_type=move_type).get_views(
                [(False, 'form')])['views']['form']['arch'])
            lines = arch.xpath("//field[@name='invoice_line_ids']/list")[0]
            for name in ('price_unit', 'price_subtotal'):
                self.assertTrue(lines.xpath(f"field[@name='{name}'][@width]"), (move_type, name))
            self.assertTrue(lines.xpath("field[@name='price_total'][@string='Total incl. Tax'][@width='150px']"))
