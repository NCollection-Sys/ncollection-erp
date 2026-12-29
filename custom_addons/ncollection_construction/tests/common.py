# -*- coding: utf-8 -*-
"""A contracting company with one person per role. Every figure used in the tests is synthetic."""
from odoo import Command, fields
from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.tests import new_test_user

M = 'ncollection.construction.%s'
G = 'ncollection_construction.group_%s'
ROLES = ('reader', 'site_engineer', 'quality', 'storekeeper', 'procurement', 'surveyor', 'cost_controller',
         'accountant',
         'approver', 'project_manager', 'manager', 'admin')


class ConstructionCommon(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data['company']
        cls.company.nc_construction_segregation = True      # the strict choice, off by default
        cls.env.user.group_ids += cls.env.ref(G % 'admin')
        cls.users = {}
        for role in ROLES:
            groups = 'base.group_user,%s' % (G % role)
            if role in ('accountant', 'admin'):
                groups += ',account.group_account_manager'
            cls.users[role] = new_test_user(cls.env, login='nc_constr_%s' % role, groups=groups,
                                            company_id=cls.company.id,
                                            company_ids=[Command.set(cls.company.ids)])
        cls.team = cls.env['res.users'].browse([u.id for u in cls.users.values()])
        cls.accounts = cls._make_accounts(cls.company)
        cls.policy = cls._make_policy(cls.company, cls.accounts)
        cls.owner = cls.env['res.partner'].create({'name': 'NC Test Owner', 'is_company': True})
        cls.sub = cls.env['res.partner'].create({'name': 'NC Test Subcontractor', 'is_company': True})
        cls.holder = cls.env['res.partner'].create({'name': 'NC Test Site Engineer'})
        cls.unit = cls.env.ref('uom.product_uom_unit')
        cls.bank = cls.company_data['default_journal_bank']
        cls.project = cls._make_project('NC Test Tower')

    # ------------------------------------------------------------------ builders
    @classmethod
    def _make_accounts(cls, company):
        kinds = {
            'revenue': 'income', 'contract_asset': 'asset_current', 'contract_liability': 'liability_current',
            'retention_receivable': 'asset_current', 'advance_received': 'liability_current',
            'subcontract': 'expense_direct_cost',
            'retention_payable': 'liability_current', 'advance_paid': 'asset_current',
            'deduction_income': 'income_other',
            'deduction_expense': 'expense', 'custody': 'asset_receivable', 'site_cost': 'expense',
            'material_cost': 'expense'}
        return {name: cls.env['account.account'].with_company(company).create({
            'name': 'NC %s' % name, 'code': 'NC%s%02d' % (company.id, index), 'account_type': kind,
            'reconcile': kind == 'asset_receivable', 'company_ids': [Command.set(company.ids)]})
            for index, (name, kind) in enumerate(kinds.items())}

    @classmethod
    def _make_policy(cls, company, accounts, method='invoice', date='2020-01-01'):
        journal = cls.env['account.journal'].search([('type', '=', 'general'), ('company_id', '=', company.id)],
                                                    limit=1)
        policy = cls.env[M % 'policy'].sudo().create({
            'company_id': company.id, 'effective_date': date, 'recognition_method': method, 'journal_id': journal.id,
            **{'%s_account_id' % name: account.id for name, account in accounts.items()}})
        policy.write({'state': 'approved'})
        return policy

    @classmethod
    def _make_project(cls, name, company=None, **values):
        company = company or cls.company
        return cls.env['project.project'].with_company(company).create({
            'name': name, 'is_construction': True, 'company_id': company.id,
            'user_id': cls.users['project_manager'].id,
            'nc_member_ids': [Command.set(cls.team.ids)], 'date_start': '2026-01-01', 'date': '2026-12-31', **values})

    @classmethod
    def _make_tax(cls, amount, use='sale', **values):
        account = cls.env['account.account'].create({'name': 'NC tax %s' % use,
                                                     'code': 'NCT%s%s' % (use[0].upper(), int(amount * 100)),
                                                     'account_type': 'liability_current'})
        lines = [Command.create({'repartition_type': 'base'}),
                 Command.create({'repartition_type': 'tax', 'account_id': account.id})]
        return cls.env['account.tax'].create({
            'name': 'NC %s%% %s' % (amount, use), 'amount': amount, 'type_tax_use': use, 'company_id': cls.company.id,
            'invoice_repartition_line_ids': lines, 'refund_repartition_line_ids': lines, **values})

    @classmethod
    def approve(cls, document, submit='surveyor'):
        """Through the real steps: one person submits, each step is signed by a different one who holds its role."""
        document = document.sudo(False)
        document.with_user(cls.users[submit]).action_submit()
        used = {cls.users[submit], document.create_uid}
        order = ('project_manager', 'approver', 'accountant', 'manager', 'admin', 'quality', 'site_engineer')
        while document.state == 'submitted':
            step = document._approval_steps()[document.approval_step:document.approval_step + 1]
            user = next(cls.users[r] for r in order if cls.users[r] not in used
                        and step.group_id in cls.users[r].all_group_ids)
            used.add(user)
            document.with_user(user).action_approve()
        return document

    @classmethod
    def _make_contract(cls, lines, direction='owner', approve=True, **values):
        """lines: (code, quantity, price[, cost])"""
        contract = cls.env[M % 'contract'].with_user(cls.users['surveyor']).create({
            'title': 'NC %s works' % direction, 'direction': direction, 'project_id': cls.project.id,
            'date': '2026-01-01',
            'partner_id': (cls.owner if direction == 'owner' else cls.sub).id,
            'currency_id': cls.company.currency_id.id, **values})
        cls.env[M % 'boq'].with_user(cls.users['surveyor']).create({
            'contract_id': contract.id, 'name': 'BOQ', 'line_ids': [Command.create({
                'code': line[0], 'name': 'Work %s' % line[0], 'uom_id': cls.unit.id, 'quantity': line[1],
                'manual_price': line[2],
                **({'manual_cost': line[3]} if len(line) > 3 else {}),
                **({'source_item_id': line[4].id} if len(line) > 4 else {})}) for line in lines]})
        return cls.approve(contract) if approve else contract

    def item(self, contract, code='A'):
        return contract.sudo(False).with_env(self.env).item_ids.filtered(lambda i: i.code == code)

    def measure(self, contract, quantity, code='A', subcontract=None, accept=None, date='2026-03-01', approve=True):
        doc = self.env[M % 'measurement'].with_user(self.users['site_engineer']).create({
            'contract_id': contract.id, 'subcontract_id': subcontract and subcontract.id, 'date': date,
            'line_ids': [Command.create({'item_id': self.item(contract, code).id, 'quantity': quantity})]})
        if not approve:
            return doc
        doc.action_submit()
        reviewer = doc.with_user(self.users['project_manager'])
        if accept is not None:
            reviewer.line_ids.accepted_qty = accept
        reviewer.action_approve()
        return doc.with_env(self.env)

    def certify(self, contract, quantity=None, code='A', date='2026-03-31', approve=True, invoice=False, **values):
        doc = self.env[M % 'certificate'].with_user(self.users['surveyor']).create({
            'contract_id': contract.id, 'date': date,
            **({'line_ids': [Command.create({'item_id': self.item(contract, code).id, 'quantity': quantity})]}
               if quantity is not None else {}), **values})
        if approve:
            self.approve(doc)
            if invoice:
                self.invoice(doc)
        return doc.with_env(self.env)

    def invoice(self, certificate, pay=False):
        certificate.with_user(self.users['accountant']).action_create_invoice()
        move = certificate.with_env(self.env).move_id
        move.action_post()
        if pay:
            self.pay(move)
        return move

    def pay(self, move, amount=None, date='2026-04-30'):
        Register = self.env['account.payment.register'].with_context(active_model='account.move', active_ids=move.ids)
        return Register.create({
            'payment_date': date, 'journal_id': self.bank.id,
            **({'amount': amount} if amount else {})})._create_payments()

    def ledger(self, name, project=None):
        """Posted balance (debit - credit) of one of the policy's accounts."""
        lines = self.env['account.move.line'].search([('account_id', '=', self.accounts[name].id),
                                                      ('parent_state', '=', 'posted')])
        return sum(lines.mapped('balance'))

    def today(self):
        return fields.Date.context_today(self.env.user)
