# -*- coding: utf-8 -*-
"""QA-A (release twelve): archiving or deleting the user who made a change never makes the invoice audit look
tampered, the actor stays traceable, and real tampering is still detected."""
from odoo import Command
from odoo.tests import tagged
from odoo.addons.account.tests.common import AccountTestInvoicingCommon


@tagged('post_install', '-at_install')
class TestAuditActorDeletion(AccountTestInvoicingCommon):

    def _actor(self, login):
        return self.env['res.users'].create({
            'name': login, 'login': login, 'password': 'Actor-Pass-12345!',
            'company_id': self.env.company.id, 'company_ids': [Command.set(self.env.company.ids)],
            'group_ids': [Command.set([self.env.ref('base.group_user').id,
                                       self.env.ref('account.group_account_invoice').id])]})

    def _rows(self, invoice):
        header = self.env['ncollection.invoice.header.audit'].search([('res_id', '=', invoice.id)])
        amount = self.env['ncollection.invoice.audit'].search([('res_id', '=', invoice.id)])
        return header, amount

    def test_archive_then_delete_the_actor_keeps_every_digest_valid(self):
        actor = self._actor('qa_a_actor')
        invoice = self.init_invoice('out_invoice', amounts=[100.0], invoice_date='2026-03-01')
        invoice.with_user(actor).write({'ref': 'QA-A', 'invoice_line_ids': [
            Command.update(invoice.invoice_line_ids[0].id, {'price_unit': 140.0})]})
        header, amount = self._rows(invoice)
        mine = list(header.filtered(lambda r: r.user_id == actor))
        mine += list(amount.filtered(lambda r: r.user_id == actor))
        self.assertTrue(header.filtered(lambda r: r.user_id == actor))
        self.assertTrue(amount.filtered(lambda r: r.user_id == actor))
        self.assertTrue(all(r.actor_uid == actor.id for r in mine))
        self.assertFalse(header.nc_verify() or amount.nc_verify(), 'sealed rows verify')
        actor.action_archive()
        self.assertFalse(header.nc_verify() or amount.nc_verify(), 'archiving the actor alters nothing')
        actor_id = actor.id
        actor.unlink()
        self.env.invalidate_all()
        header, amount = self._rows(invoice)
        self.assertFalse(header.nc_verify() or amount.nc_verify(), 'deleting the actor alters nothing')
        kept = header.filtered(lambda r: r.actor_uid == actor_id)
        self.assertTrue(kept and not kept.user_id, 'the id and login stay, the link is gone')
        self.assertEqual(set(kept.mapped('user_login')), {'qa_a_actor'})

    def test_real_tampering_is_still_detected(self):
        actor = self._actor('qa_a_tamper')
        other = self._actor('qa_a_other')
        invoice = self.init_invoice('out_invoice', amounts=[100.0], invoice_date='2026-03-01')
        invoice.with_user(actor).write({'ref': 'QA-A2'})
        header, _amount = self._rows(invoice)
        row = header.filtered(lambda r: r.field_name == 'ref')
        self.assertFalse(row.nc_verify())
        cr = self.env.cr
        cr.execute("UPDATE ncollection_invoice_header_audit SET new_value = 'forged' WHERE id = %s", [row.id])
        self.env.invalidate_all()
        self.assertEqual(row.nc_verify(), row.ids, 'an altered value is reported')
        cr.execute("UPDATE ncollection_invoice_header_audit SET new_value = 'QA-A2', user_id = %s WHERE id = %s",
                   [other.id, row.id])
        self.env.invalidate_all()
        self.assertEqual(row.nc_verify(), row.ids, 're-pointing the user link at someone else is reported')
        cr.execute("UPDATE ncollection_invoice_header_audit SET user_id = %s, actor_uid = %s WHERE id = %s",
                   [other.id, other.id, row.id])
        self.env.invalidate_all()
        self.assertEqual(row.nc_verify(), row.ids, 'rewriting the actor id itself breaks the digest')
