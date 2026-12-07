# -*- coding: utf-8 -*-
"""R02: Files on invoices (and every list using nc.attachment.mixin) filter and sort over the WHOLE result set."""
import base64

from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.tests import tagged


@tagged('post_install', '-at_install')
class TestAttachmentSortAndFilter(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.moves = cls.env['account.move']
        for n_files in (0, 1, 3, 2, 0):
            move = cls.init_invoice('out_invoice', amounts=[100.0], post=True)
            for i in range(n_files):
                cls.env['ir.attachment'].create({
                    'name': 'r02-%s-%s.txt' % (move.id, i), 'datas': base64.b64encode(b'x'),
                    'res_model': 'account.move', 'res_id': move.id})
            cls.moves |= move
        # a binary field stored as an attachment is not a "file"
        cls.env['ir.attachment'].create({'name': 'field', 'datas': base64.b64encode(b'y'), 'res_model': 'account.move',
                                         'res_id': cls.moves[0].id, 'res_field': 'message_main_attachment_id'})
        cls.scope = [('id', 'in', cls.moves.ids)]

    def counts(self, records):
        return [m.nc_attachment_count for m in records]

    def test_filters_with_and_without_files(self):
        Move = self.env['account.move']
        self.assertEqual(set(Move.search(self.scope + [('nc_attachment_count', '>', 0)]).ids),
                         set(self.moves[1:4].ids))
        self.assertEqual(set(Move.search(self.scope + [('nc_attachment_count', '=', 0)]).ids),
                         {self.moves[0].id, self.moves[4].id})
        self.assertEqual(set(Move.search(self.scope + [('nc_attachment_count', '>=', 2)]).ids),
                         {self.moves[2].id, self.moves[3].id})
        self.assertEqual(set(Move.search(self.scope + [('nc_attachment_count', '<', 2)]).ids),
                         {self.moves[0].id, self.moves[1].id, self.moves[4].id})

    def test_sort_is_done_in_the_database_across_pages(self):
        Move = self.env['account.move']
        desc = Move.search(self.scope, order='nc_attachment_count desc, id')
        self.assertEqual(self.counts(desc), [3, 2, 1, 0, 0])
        page2 = Move.search(self.scope, order='nc_attachment_count desc, id', offset=2, limit=2)
        self.assertEqual(self.counts(page2), [1, 0])                     # page 2 continues the global order
        asc = Move.search(self.scope, order='nc_attachment_count asc, id')
        self.assertEqual(self.counts(asc), [0, 0, 1, 2, 3])

    def test_the_header_is_sortable_and_combines_with_other_filters(self):
        self.assertTrue(self.env['account.move'].fields_get(
            ['nc_attachment_count'])['nc_attachment_count']['sortable'])
        partner = self.moves[2].partner_id
        found = self.env['account.move'].search(
            self.scope + [('nc_attachment_count', '>', 0), ('partner_id', '=', partner.id), ('state', '=', 'posted')],
            order='nc_attachment_count desc')
        self.assertEqual(found[:1], self.moves[2])

    def test_counts_follow_adding_and_removing_a_file(self):
        move = self.moves[0]
        attachment = self.env['ir.attachment'].create({'name': 'late.txt', 'datas': base64.b64encode(b'z'),
                                                       'res_model': 'account.move', 'res_id': move.id})
        move.invalidate_recordset(['nc_attachment_count'])
        self.assertEqual(move.nc_attachment_count, 1)
        self.assertIn(move, self.env['account.move'].search(self.scope + [('nc_attachment_count', '>', 0)]))
        attachment.unlink()
        move.invalidate_recordset(['nc_attachment_count'])
        self.assertEqual(move.nc_attachment_count, 0)
        self.assertNotIn(move, self.env['account.move'].search(self.scope + [('nc_attachment_count', '>', 0)]))

    def test_a_user_of_another_company_sees_no_document_and_no_count(self):
        other = self.setup_other_company()['company']
        user = self.env['res.users'].create({
            'name': 'R02 other', 'login': 'r02_other', 'company_id': other.id, 'company_ids': [(6, 0, [other.id])],
            'group_ids': [(6, 0, [self.env.ref('account.group_account_invoice').id])]})
        found = self.env['account.move'].with_user(user).search(self.scope + [('nc_attachment_count', '>', 0)])
        self.assertFalse(found)
