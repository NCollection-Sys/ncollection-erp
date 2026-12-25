# -*- coding: utf-8 -*-
"""What two independent reviews broke, kept broken-proof: figures that leaked, and books that could part company with
their documents."""
from odoo import Command, fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .common import G, M, ConstructionCommon


@tagged('post_install', '-at_install', 'nc_construction')
class TestIntegrity(ConstructionCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.contract = cls._make_contract([('A', 100, 100, 70)], tax_ids=False, retention_percent=10,
                                          advance_amount=1000, advance_recovery_percent=10)

    def reverse(self, doc, approve=True):
        new = doc.browse(doc.with_user(self.users['manager']).action_reverse()['res_id'])
        return self.approve(new) if approve else new

    # ------------------------------------------------------------------ who sees and links what
    def test_cost_centre_of_a_construction_project_is_its_own(self):
        manager = self.users['project_manager']
        other = self._make_project('Their site', user_id=self.users['manager'].id, nc_member_ids=[Command.clear()])
        with self.assertRaises(UserError):
            self.project.with_user(manager).write({'account_id': other.account_id.id})
        with self.assertRaises(UserError):
            self.project.sudo().write({'account_id': other.account_id.id})
        made = self.env['project.project'].with_user(self.users['manager']).create({
            'name': 'Third', 'is_construction': True, 'account_id': other.account_id.id})
        self.assertNotEqual(made.sudo().account_id, other.account_id)
        plan = self.env['account.analytic.plan'].sudo().search([], limit=1)
        general = self.env['account.analytic.account'].sudo().create({'name': 'Head office', 'plan_id': plan.id})
        for account in (general, other.account_id):
            with self.assertRaises(AccessError):
                account.with_user(manager).write({'name': 'Mine'})
        self.project.with_user(manager).write({'name': 'NC Test Tower 2'})

    def test_a_custody_balance_is_the_accountants(self):
        custody = self.env[M % 'custody'].sudo().create({
            'project_id': self.project.id, 'partner_id': self.holder.id, 'amount': 5, 'purpose': 'x'})
        for call in ('action_return', 'action_disburse'):
            with self.assertRaises(AccessError):
                getattr(custody.with_user(self.users['reader']), call)()

    def test_a_link_needs_access_to_what_it_names(self):
        hidden = self._make_project('Hidden', user_id=self.users['manager'].id, nc_member_ids=[Command.clear()])
        secret = self.env[M % 'custody'].sudo().create({
            'project_id': hidden.id, 'partner_id': self.holder.id, 'amount': 5, 'purpose': 'x'})
        bill = self.init_invoice('in_invoice', partner=self.sub, amounts=[77], post=True)
        Request = self.env[M % 'payment.request'].with_user(self.users['procurement'])
        base = {'project_id': self.project.id, 'partner_id': self.sub.id, 'amount': 1, 'purpose': 'x'}
        with self.assertRaises(AccessError):
            Request.create({**base, 'kind': 'supplier', 'move_id': bill.id})
        for disguised in (str(bill.id), float(bill.id)):
            with self.assertRaises(AccessError):
                Request.create({**base, 'kind': 'supplier', 'move_id': disguised})
        with self.assertRaises(AccessError):
            Request.create({**base, 'kind': 'site', 'custody_id': secret.id})
        # the same links, as a default of the call, as the user's own default, and in a form nobody saved
        Default = self.env['ir.default'].with_user(self.users['procurement'])
        with self.assertRaises(AccessError):
            Request.with_context(default_move_id=bill.id).create({**base, 'kind': 'supplier'})
        with self.assertRaises(AccessError):
            Request.onchange({**base, 'kind': 'supplier', 'move_id': bill.id}, ['move_id'], {'residual_amount': {}})
        Default.set(M % 'payment.request', 'move_id', bill.id, user_id=True)
        with self.assertRaises(AccessError):
            Request.create({**base, 'kind': 'supplier'})
        engineer = self.users['site_engineer']
        ncr = self.env[M % 'ncr'].with_user(engineer).create({'name': 'Crack', 'project_id': self.project.id})
        with self.assertRaises(AccessError):
            ncr.write({'project_id': hidden.id})

    def test_zero_is_a_value_too(self):
        self.measure(self.contract, 10)
        with self.assertRaises(AccessError):
            self.env[M % 'certificate'].with_user(self.users['surveyor']).create({
                'contract_id': self.contract.id, 'retention_amount': 0})
        with self.assertRaises(AccessError):
            self.env[M % 'certificate'].with_user(self.users['surveyor']).create({
                'contract_id': self.contract.id, 'line_ids': [Command.create({
                    'item_id': self.item(self.contract).id, 'quantity': 1, 'amount': 0})]})

    def test_a_users_own_default_decides_nothing(self):
        user = self.users['site_engineer']
        Default = self.env['ir.default'].with_user(user)
        for name, value in (('is_opening', True), ('state', 'approved'), ('amount_total', 5)):
            Default.set(M % 'expense', name, value, user_id=True)
        doc = self.env[M % 'expense'].with_user(user).create({
            'title': 'Fuel', 'project_id': self.project.id, 'funding': 'vendor',
            'partner_id': self.sub.id, 'line_ids': [
                Command.create({'name': 'Fuel', 'amount': 40})]}).sudo()
        self.assertEqual((doc.is_opening, doc.state, doc.amount_total), (False, 'draft', 40))

    def test_approval_steps_stay_in_their_company(self):
        other = self.env['res.company'].create({'name': 'NC Other Co'})
        theirs = self.env['project.project'].sudo().with_company(other).create({
            'name': 'Theirs', 'is_construction': True, 'company_id': other.id})
        admin = self.users['admin']
        Rule = self.env[M % 'approval.rule'].with_user(admin)
        values = {'name': 'Mine', 'document': M % 'contract', 'group_id': self.env.ref(G % 'reader').id}
        with self.assertRaises(AccessError):
            Rule.create({**values, 'project_id': theirs.id})
        own = Rule.create({**values, 'project_id': self.project.id})
        self.assertEqual(own.company_id, self.company)
        with self.assertRaises(AccessError):
            own.write({'company_id': other.id, 'project_id': False})

    def test_approval_history_hides_what_the_document_hides(self):
        budget = self.env[M % 'budget'].sudo().create({'contract_id': self.contract.id, 'line_ids': [
            Command.create({'name': 'All', 'amount': 7000})]})
        budget._log('submitted')
        Log = self.env[M % 'approval.log']
        domain = [('res_model', '=', M % 'budget')]
        self.assertFalse(Log.with_user(self.users['surveyor']).search(domain))
        self.assertTrue(Log.with_user(self.users['cost_controller']).search(domain))
        self.assertTrue(Log.with_user(self.users['surveyor']).search([('res_model', '=', M % 'contract')]))

    def test_whoever_prepared_it_does_not_approve_it(self):
        doc = self.env[M % 'measurement'].with_user(self.users['project_manager']).create({
            'contract_id': self.contract.id, 'line_ids': [Command.create({
                'item_id': self.item(self.contract).id, 'quantity': 1})]})
        doc.with_user(self.users['site_engineer']).action_submit()
        with self.assertRaises(AccessError):
            doc.action_approve()

    def test_a_document_with_lines_keeps_its_contract(self):
        other = self._make_contract([('A', 5, 5)], title='Other', tax_ids=False)
        doc = self.measure(self.contract, 1, approve=False)
        with self.assertRaises(UserError):
            doc.write({'contract_id': other.id})

    # ------------------------------------------------------------------ reversals
    def test_a_reversal_is_a_mirror(self):
        self.measure(self.contract, 50)
        doc = self.certify(self.contract, 10, deduction_ids=[Command.create({'name': 'Late', 'amount': 20})])
        self.invoice(doc)
        new = self.reverse(doc, approve=False).with_user(self.users['surveyor'])
        for call in (lambda: new.line_ids.write({'quantity': -20}), lambda: new.line_ids.unlink(),
                     lambda: new.deduction_ids.write({'amount': -900}), lambda: new.write({'retention_percent': 0}),
                     lambda: new.write({'line_ids': [Command.create({'item_id': new.line_ids.item_id.id,
                                                                     'quantity': 5})]})):
            with self.assertRaises(UserError):
                call()
        draft = self.env[M % 'certificate'].with_user(self.users['surveyor']).create({
            'contract_id': self.contract.id, 'line_ids': [Command.create({
                'item_id': new.line_ids.item_id.id, 'quantity': 5})]})
        with self.assertRaises(UserError):
            draft.line_ids.write({'certificate_id': new.id})
        new.write({'date': '2026-04-15'})
        self.assertEqual(new.sudo().net_amount, -doc.net_amount)

    def test_a_reversal_uses_the_accounts_of_its_original(self):
        self.measure(self.contract, 10)
        doc = self.certify(self.contract, 10)
        self.invoice(doc)
        accounts = dict(self.accounts, **{name: self.accounts[name].copy() for name in (
            'revenue', 'retention_receivable')})
        self._make_policy(self.company, accounts, date='2026-01-01')
        move = self.invoice(self.reverse(doc))
        self.assertEqual((move.move_type, self.ledger('revenue'), self.ledger('retention_receivable')),
                         ('out_refund', 0, 0))

    def test_retention_leaves_the_account_it_is_on(self):
        self.measure(self.contract, 20)
        self.invoice(self.certify(self.contract, 10))
        accounts = dict(self.accounts, retention_receivable=self.accounts['retention_receivable'].copy())
        self._make_policy(self.company, accounts, date='2026-04-01')
        self.invoice(self.certify(self.contract, 10, date='2026-04-30'))
        self.assertEqual(self.ledger('retention_receivable'), 100)
        move = self.invoice(self.certify(self.contract, kind='retention', claim_amount=150, date='2026-05-31'))
        self.assertEqual((move.amount_total, self.ledger('retention_receivable')), (150, 0))
        new = self.env['account.move.line'].search([('account_id', '=', accounts['retention_receivable'].id)])
        self.assertEqual(sum(new.mapped('balance')), 50)

    def test_what_rests_on_a_certificate_goes_first(self):
        self.measure(self.contract, 30)
        advance = self.certify(self.contract, kind='advance', claim_amount=1000)
        work = self.certify(self.contract, 10)
        with self.assertRaisesRegex(UserError, 'Post the invoice'):
            work.with_user(self.users['accountant']).action_create_invoice()
        self.invoice(advance)
        self.invoice(work)
        with self.assertRaisesRegex(UserError, 'already recovered'):
            advance.with_user(self.users['manager']).action_reverse()
        with self.assertRaisesRegex(UserError, 'already recovered'):
            advance.move_id.button_draft()
        self.invoice(self.certify(self.contract, kind='retention', claim_amount=100, date='2026-05-31'))
        with self.assertRaisesRegex(UserError, 'already released'):
            work.with_user(self.users['manager']).action_reverse()

    def test_a_cancelled_invoice_is_no_invoice(self):
        self.measure(self.contract, 10)
        doc = self.certify(self.contract, 10)
        doc.with_user(self.users['accountant']).action_create_invoice()
        new = self.reverse(doc)
        with self.assertRaises(UserError):
            new.with_user(self.users['accountant']).action_create_invoice()
        doc.move_id.button_cancel()
        self.assertTrue(doc._is_settled_without_invoice() and new._is_settled_without_invoice())
        self.assertFalse([p for p in self.contract._open_points() if 'invoice' in p])

    def test_a_reversed_deduction_frees_its_material(self):
        sub = self._make_contract([('A', 100, 25, 0, self.item(self.contract))], 'subcontract', tax_ids=False,
                                  owner_contract_id=self.contract.id)
        product = self.env['product.product'].create({'name': 'NC Sand'})
        issue = self.env[M % 'material.move'].sudo().create({
            'project_id': self.project.id, 'kind': 'consume', 'subcontract_id': sub.id, 'state': 'approved',
            'line_ids': [Command.create({'product_id': product.id, 'quantity': 1})]})
        self.measure(self.contract, 40, subcontract=sub)
        line = {'name': 'Sand', 'kind': 'material', 'amount': 100, 'material_line_id': issue.line_ids.id}
        self.reverse(self.certify(sub, 20, deduction_ids=[Command.create(line)]))
        self.assertEqual(self.certify(sub, 20, date='2026-05-01', deduction_ids=[Command.create(line)]).state,
                         'approved')

    # ------------------------------------------------------------------ the books follow the documents
    def test_an_invoice_says_what_the_certificate_says(self):
        self.measure(self.contract, 20)
        doc = self.certify(self.contract, 10)
        doc.with_user(self.users['accountant']).action_create_invoice()
        move = doc.move_id
        move.invoice_line_ids[0].price_unit += 1
        with self.assertRaisesRegex(UserError, 'no longer says'):
            move.action_post()
        move.button_cancel()
        good = self.invoice(doc)
        good.button_draft()
        good.action_post()
        with self.assertRaisesRegex(UserError, 'that document instead'):
            good._reverse_moves()
        with self.assertRaisesRegex(UserError, 'that document instead'):      # nor by a credit note that names it
            self.env['account.move'].create({'move_type': 'out_refund', 'partner_id': good.partner_id.id,
                                             'reversed_entry_id': good.id})

    def test_a_replaced_invoice_never_comes_back(self):
        """Cancelled and made again: the first one cannot be posted beside the second, with or without the buttons."""
        self.measure(self.contract, 20)
        doc = self.certify(self.contract, 10)
        accountant = self.users['accountant']
        doc.with_user(accountant).action_create_invoice()
        old = doc.move_id.with_user(accountant)
        old.button_cancel()
        new = self.invoice(doc)
        self.assertNotEqual(old.id, new.id)
        for call in (old.button_draft, lambda: old.write({'state': 'draft'}),
                     lambda: old.sudo().write({'state': 'posted'})):
            with self.assertRaises(UserError):
                call()

    def test_a_contract_does_not_close_on_a_draft_invoice(self):
        contract = self._make_contract([('A', 1, 100)], title='Small', tax_ids=False)
        self.measure(contract, 1)
        doc = self.certify(contract, 1)
        doc.with_user(self.users['accountant']).action_create_invoice()
        with self.assertRaisesRegex(UserError, 'no posted invoice'):
            contract.with_user(self.users['manager']).action_close()
        doc.move_id.action_post()
        self.pay(doc.move_id)
        contract.with_user(self.users['manager']).action_close()
        self.assertEqual(contract.state, 'closed')

    def test_entries_are_undone_from_their_document(self):
        journal = self.policy.journal_id
        source = self.env['account.move'].create({'journal_id': journal.id, 'date': '2026-03-31', 'line_ids': [
            Command.create({'name': 'Payroll', 'account_id': self.accounts['site_cost'].id, 'debit': 1000}),
            Command.create({'name': 'Due', 'account_id': self.accounts['retention_payable'].id, 'credit': 1000})]})
        source.action_post()
        doc = self.env[M % 'allocation'].with_user(self.users['accountant']).create({
            'source_line_id': source.line_ids.filtered('debit').id, 'basis': 'Hours', 'date': '2026-03-31',
            'line_ids': [Command.create({'project_id': self.project.id, 'amount': 600})]})
        self.approve(doc, 'accountant')
        entry = doc.move_id
        for call in (entry.button_draft, entry._reverse_moves, source.button_draft, source._reverse_moves,
                     lambda: entry.write({'state': 'draft'}), lambda: source.write({'state': 'cancel'})):
            with self.assertRaises(UserError):
                call()
        doc.with_user(self.users['admin']).action_cancel()
        back = entry.sudo().reversal_move_ids.with_env(entry.env)       # both halves of what was undone stay
        self.assertEqual((entry.state, back.state), ('posted', 'posted'))
        for call in (entry.button_draft, entry._reverse_moves, back.button_draft, back._reverse_moves,
                     lambda: back.write({'state': 'draft'})):
            with self.assertRaises(UserError):
                call()
        # the reversing entry is neither cut loose nor deleted: the undone one would count again
        for call in (lambda: back.write({'reversed_entry_id': False}),
                     lambda: entry.write({'reversal_move_ids': [Command.clear()]}),
                     lambda: entry.write({'reversal_move_ids': [Command.unlink(back.id)]}),
                     back.with_context(force_delete=True).unlink, entry.with_context(force_delete=True).unlink):
            with self.assertRaisesRegex(UserError, 'stays as it is'):
                call()
        self.assertEqual(back.reversed_entry_id, entry)
        source.button_draft()

    # ------------------------------------------------------------------ money
    def test_the_advance_is_taxed_once(self):
        """1000 of advance with 10% tax, 10000 of work: 1000 of tax in all, not 1100."""
        self.policy.sudo().advance_taxable = True
        tax = self._make_tax(10)
        contract = self._make_contract([('A', 100, 100)], title='Taxed advance', advance_amount=1000,
                                       advance_recovery_percent=10, tax_ids=[Command.set(tax.ids)])
        self.measure(contract, 100)
        advance = self.certify(contract, kind='advance', claim_amount=1000)
        self.assertEqual((advance.tax_amount, self.invoice(advance).amount_total), (100, 1100))
        doc = self.certify(contract, 100)
        self.assertEqual((doc.advance_amount, doc.advance_tax_ids, doc.tax_amount, doc.net_amount),
                         (1000, tax, 900, 9900))
        self.assertEqual(self.invoice(doc).amount_total, 9900)
        self.invoice(self.reverse(doc))
        self.assertEqual(contract.advance_balance, 1000)

    def test_an_entered_recovery_survives_approval(self):
        self.invoice(self.certify(self.contract, kind='advance', claim_amount=1000))
        self.measure(self.contract, 10)
        doc = self.certify(self.contract, 10, approve=False)
        self.assertEqual(doc.advance_amount, 100)
        doc.with_user(self.users['surveyor']).advance_amount = 300
        self.approve(doc)
        self.assertEqual((doc.advance_amount, self.contract.advance_balance), (300, 700))

    def test_cents_come_back_and_rates_keep_their_decimals(self):
        self.env.ref('product.decimal_price').digits = 4
        contract = self._make_contract([('A', 3, 33.3333)], title='Thirds', tax_ids=False)
        self.assertEqual(contract.revised_amount, 100)
        self.measure(contract, 3)
        docs = [self.certify(contract, 1, date='2026-0%s-28' % month) for month in (3, 4, 5)]
        self.assertEqual(sum(d.gross_amount for d in docs), 100)
        back = self.reverse(docs[2])
        self.assertEqual(back.gross_amount, -docs[2].gross_amount)

    def test_work_priced_at_its_own_date(self):
        """The price rises from April. March work certified afterwards keeps March's price, and the value agrees."""
        contract = self._make_contract([('A', 100, 100)], title='Dated', tax_ids=False)
        self.measure(contract, 100)
        self.approve(self.env[M % 'variation'].create({
            'title': 'Rise', 'contract_id': contract.id, 'effective_date': '2026-04-01', 'line_ids': [
                Command.create({'item_id': self.item(contract).id, 'change_price': True, 'unit_price': 110})]}))
        self.assertEqual(contract.revised_amount, 11000)
        march = self.certify(contract, 40, date='2026-03-31')
        self.assertEqual((march.gross_amount, contract.revised_amount), (4000, 10600))
        self.certify(contract, 60, date='2026-04-30')
        self.assertEqual((contract.certified_amount, contract.remaining_amount), (10600, 0))

    def test_value_follows_a_reversal_and_a_date(self):
        contract = self._make_contract([('A', 100, 100)], title='Undone', tax_ids=False)
        self.measure(contract, 100)
        march = self.certify(contract, 40, date='2026-03-31')
        self.approve(self.env[M % 'variation'].create({
            'title': 'Rise', 'contract_id': contract.id, 'effective_date': '2026-04-01', 'line_ids': [
                Command.create({'item_id': self.item(contract).id, 'change_price': True, 'unit_price': 110})]}))
        self.assertEqual(contract.revised_amount, 10600)
        back = self.reverse(march)
        self.assertEqual((contract.revised_amount, back.line_ids.previous_qty, back.line_ids.approved_qty,
                          back.line_ids.cumulative_qty), (11000, 40, 100, 0))
        self.certify(contract, 40, date='2026-03-31')
        self.assertEqual((contract.revised_amount, contract._value_at(march.date)), (10600, 10000))
        self.certify(contract, 60, date='2026-04-30')
        self.assertEqual(contract.remaining_amount, 0)
        summary = self.env[M % 'cost']._summary(self.project, fields.Date.to_date('2026-03-31'))
        # both March certificates and nothing of April; the reversal carries today's date
        self.assertEqual((summary['certified'], summary['variations']), (8000, 0))

    def test_an_included_tax_leaves_nothing_on_the_old_account(self):
        self.policy.sudo().advance_taxable = True
        tax = self._make_tax(10, price_include_override='tax_included')
        contract = self._make_contract([('A', 100, 110)], title='Moved advance', advance_amount=550,
                                       advance_recovery_percent=10, tax_ids=[Command.set(tax.ids)])
        self.measure(contract, 100)
        self.invoice(self.certify(contract, kind='advance', claim_amount=550))
        moved = dict(self.accounts, advance_received=self.accounts['advance_received'].copy())
        self._make_policy(self.company, moved, date='2026-04-01').sudo().advance_taxable = True
        self.invoice(self.certify(contract, 60, date='2026-04-30'))
        self.assertEqual((contract.advance_balance, self.ledger('advance_received')), (0, 0))

    def test_an_invoice_is_the_same_in_every_language(self):
        self.measure(self.contract, 20)
        doc = self.certify(self.contract, 20)
        doc.with_user(self.users['accountant']).action_create_invoice()
        self.env['res.lang'].search([('code', '=', self.env.user.lang or 'en_US')]).write(
            {'decimal_point': ',', 'thousands_sep': '.'})
        self.env.registry.clear_cache()
        doc.move_id.action_post()
        self.assertEqual(doc.move_id.state, 'posted')

    def test_a_credit_note_is_not_a_payment(self):
        contract = self._make_contract([('A', 40, 100)], title='Credited', tax_ids=False)
        self.measure(contract, 40)
        move = self.invoice(self.certify(contract, 40))
        note = self.init_invoice('out_refund', partner=move.partner_id, amounts=[1000], post=True)
        (move | note).line_ids.filtered(lambda x: x.account_id.account_type == 'asset_receivable').reconcile()
        self.pay(move)
        self.assertEqual((contract.paid_amount, contract.due_amount), (3000, 0))
        with self.assertRaisesRegex(UserError, 'without a certificate'):
            contract.with_user(self.users['manager']).action_close()

    def test_a_retention_release_carries_no_tax(self):
        self.measure(self.contract, 20)
        self.invoice(self.certify(self.contract, 20))
        with self.assertRaisesRegex(UserError, 'carries no tax'):
            self.certify(self.contract, kind='retention', claim_amount=100,
                         tax_ids=[Command.set(self._make_tax(5).ids)])

    # ------------------------------------------------------------------ revenue over time
    def recognise(self, contract, date, **values):
        doc = self.env[M % 'recognition'].with_user(self.users['accountant']).create({
            'contract_id': contract.id, 'date': date, 'basis': 'Report', **values})
        return self.approve(doc, 'accountant')

    def test_revenue_already_booked_is_not_booked_again(self):
        contract = self._make_contract([('A', 100, 100)], title='Switch', tax_ids=False)
        self.measure(contract, 50)
        self.invoice(self.certify(contract, 30, date='2026-03-31'))
        self.assertEqual(self.ledger('revenue'), -3000)
        self._make_policy(self.company, self.accounts, method='output', date='2026-04-01')
        self.invoice(self.certify(contract, 20, date='2026-04-30'))
        doc = self.recognise(contract, '2026-04-30')
        self.assertEqual((doc.earned, doc.previous, doc.revenue, doc.asset_after, doc.liability_after),
                         (5000, 3000, 2000, 0, 0))
        self.assertEqual((self.ledger('revenue'), self.ledger('contract_liability'), self.ledger('contract_asset')),
                         (-5000, 0, 0))

    def test_one_opening_figure_for_the_contract(self):
        """3000 were in the books. Two drafts were made at once: the second counts them once, and so it does after the
        first one is cancelled."""
        self._make_policy(self.company, self.accounts, method='manual', date='2026-01-01')
        contract = self._make_contract([('A', 100, 100)], title='Opening', tax_ids=False)
        make = self.env[M % 'recognition'].with_user(self.users['accountant']).create
        first, second = (make({'contract_id': contract.id, 'date': date, 'basis': 'x', 'manual_percent': percent,
                               'opening_amount': 3000})
                         for date, percent in (('2026-03-31', 40), ('2026-04-30', 50)))
        self.approve(first, 'accountant')
        self.approve(second, 'accountant')
        self.assertEqual((first.revenue, second.revenue), (1000, 1000))
        third = make({'contract_id': contract.id, 'date': '2026-05-31', 'basis': 'x', 'manual_percent': 60})
        self.assertEqual(third.opening_amount, 3000)
        for doc in (second, first):
            doc.with_user(self.users['admin']).action_cancel()
        self.approve(third, 'accountant')
        self.assertEqual(third.revenue, 3000)

    def test_billed_revenue_keeps_its_account(self):
        self._make_policy(self.company, self.accounts, method='output', date='2026-01-01')
        self.measure(self.contract, 10)
        self.invoice(self.certify(self.contract, 10))
        other = dict(self.accounts, contract_liability=self.accounts['contract_liability'].copy())
        policy = self._make_policy(self.company, other, method='output', date='2026-04-01').sudo()
        policy.state = 'draft'
        with self.assertRaisesRegex(UserError, 'keeps its account'):
            policy._before_approved()

    def test_revenue_holds_no_tax(self):
        self._make_policy(self.company, self.accounts, method='output', date='2026-01-01')
        tax = self._make_tax(10, price_include_override='tax_included')
        contract = self._make_contract([('A', 10, 110)], title='Included', tax_ids=[Command.set(tax.ids)])
        self.measure(contract, 10)
        self.invoice(self.certify(contract, 10))
        doc = self.recognise(contract, '2026-03-31')
        self.assertEqual((doc.earned, self.ledger('revenue'), self.ledger('contract_liability')), (1000, -1000, 0))

    def test_accepted_work_keeps_the_price_of_its_day(self):
        self._make_policy(self.company, self.accounts, method='accepted', date='2026-01-01')
        contract = self._make_contract([('A', 100, 100)], title='Accepted', tax_ids=False)
        self.measure(contract, 40, date='2026-03-01')
        self.approve(self.env[M % 'variation'].create({
            'title': 'Rise', 'contract_id': contract.id, 'effective_date': '2026-04-01', 'line_ids': [
                Command.create({'item_id': self.item(contract).id, 'change_price': True, 'unit_price': 200})]}))
        self.measure(contract, 10, date='2026-04-10')
        self.assertEqual(self.recognise(contract, '2026-04-30').earned, 6000)

    def test_over_time_limits_are_said_out_loud(self):
        self._make_policy(self.company, self.accounts, method='cost', date='2026-01-01')
        self._make_contract([('A', 1, 1)], title='Second owner contract', tax_ids=False)
        with self.assertRaisesRegex(UserError, 'one owner contract'):
            self.recognise(self.contract, '2026-03-31')
        currency = self.env['res.currency'].with_context(active_test=False).search([('name', '=', 'GBP')])
        currency.active = True
        abroad = self._make_contract([('A', 1, 1)], title='Abroad', tax_ids=False, currency_id=currency.id)
        with self.assertRaisesRegex(UserError, "company's currency"):
            self.recognise(abroad, '2026-03-31')

    # ------------------------------------------------------------------ paying
    def test_nothing_is_paid_on_a_reversed_certificate(self):
        sub = self._make_contract([('A', 100, 25, 0, self.item(self.contract))], 'subcontract', tax_ids=False,
                                  owner_contract_id=self.contract.id)
        self.measure(self.contract, 40, subcontract=sub)
        doc = self.certify(sub, 20, invoice=True)
        request = self.env[M % 'payment.request'].with_user(self.users['procurement']).create({
            'kind': 'subcontract', 'project_id': self.project.id, 'partner_id': self.sub.id, 'amount': 100,
            'certificate_id': doc.id, 'purpose': 'Pay'})
        self.reverse(doc)
        with self.assertRaisesRegex(UserError, 'was reversed'):
            request.action_submit()
        by_bill = self.env[M % 'payment.request'].with_user(self.users['accountant']).create({
            'kind': 'subcontract', 'project_id': self.project.id, 'partner_id': self.sub.id, 'amount': 100,
            'move_id': doc.move_id.id, 'purpose': 'Pay'})
        with self.assertRaisesRegex(UserError, 'was reversed'):
            by_bill.action_submit()

    def test_a_custody_stays_on_its_account(self):
        custody = self.env[M % 'custody'].with_user(self.users['site_engineer']).create({
            'project_id': self.project.id, 'partner_id': self.holder.id, 'amount': 500, 'purpose': 'Cash',
            'date': '2026-03-01'})
        self.approve(custody, 'site_engineer')
        Pay = self.env[M % 'pay.wizard'].with_user(self.users['accountant'])
        values = {'custody_id': custody.id, 'amount': 500, 'journal_id': self.bank.id, 'date': '2026-03-02'}
        Pay.create({**values, 'operation': 'disburse'}).action_confirm()
        self._make_policy(self.company, dict(self.accounts, custody=self.accounts['custody'].copy()),
                          date='2026-03-10')
        Pay.create({**values, 'operation': 'return', 'date': '2026-03-20'}).action_confirm()
        self.assertEqual((custody.sudo().balance, self.ledger('custody')), (0, 0))
