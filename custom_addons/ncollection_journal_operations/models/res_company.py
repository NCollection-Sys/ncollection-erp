"""Company accounts the journal operations need and Odoo has no field for.

* ``nc_payment_suspense_account_id``: where a Payment / Receipt posts its counterpart when the payee is not known yet
  (no Customer / Supplier chosen, or Type Account with no account). It is NOT the bank journal's Suspense account
  (Odoo's holding account for unmatched statement lines), NOT Outstanding Receipts / Payments, NOT the transfer
  clearing account, and never a receivable / payable or liquidity account: it is a reconcilable balance-sheet account
  that is cleared later by a reclassification entry reconciled against it.
* ``nc_bank_fee_account_id``: the expense account an Internal Transfer posts its bank charge to (Request 13), apart
  from Odoo's exchange gain / loss accounts.
"""
from odoo import api, fields, models
from odoo.exceptions import ValidationError

SUSPENSE_TYPES = ('asset_current', 'liability_current')
SUSPENSE_FIELDS = ('nc_payment_suspense_account_id', 'nc_customer_suspense_account_id',
                   'nc_supplier_suspense_account_id', 'nc_account_suspense_account_id')
_SUSPENSE_DOMAIN = "[('account_type', 'in', %s), ('reconcile', '=', True)]" % (list(SUSPENSE_TYPES),)
FEE_TYPES = ('expense', 'expense_direct_cost')


class ResCompany(models.Model):
    _inherit = 'res.company'

    nc_payment_suspense_account_id = fields.Many2one(
        'account.account', string='General Suspense Account', check_company=True, domain=_SUSPENSE_DOMAIN,
        help="Counterpart of a payment or receipt whose payee is not known yet, when no Type is chosen or the Type "
             "has no suspense account of its own. Clear it later with a reclassification entry reconciled against "
             "the suspense line. Not the bank journal's Suspense account.")
    nc_customer_suspense_account_id = fields.Many2one(
        'account.account', string='Customer Suspense Account', check_company=True, domain=_SUSPENSE_DOMAIN,
        help="Used instead of the General one for a Customer-type payment or receipt with no customer chosen yet.")
    nc_supplier_suspense_account_id = fields.Many2one(
        'account.account', string='Supplier Suspense Account', check_company=True, domain=_SUSPENSE_DOMAIN,
        help="Used instead of the General one for a Supplier-type payment or receipt with no supplier chosen yet.")
    nc_account_suspense_account_id = fields.Many2one(
        'account.account', string='Account Suspense Account', check_company=True, domain=_SUSPENSE_DOMAIN,
        help="Used instead of the General one for an Account-type payment or receipt with no account chosen yet.")
    nc_bank_fee_account_id = fields.Many2one(
        'account.account', string='Bank Fees', check_company=True,
        domain="[('account_type', 'in', %s)]" % (list(FEE_TYPES),),
        help="Expense account for bank charges entered on an internal transfer.")

    @api.model
    def _nc_tenant_admin_company_fields(self):
        # Settings > Accounting Defaults shows the four suspense accounts: the Owner saves them through the delegation
        return super()._nc_tenant_admin_company_fields() | set(SUSPENSE_FIELDS)

    @api.constrains(*SUSPENSE_FIELDS, 'nc_bank_fee_account_id', 'transfer_account_id',
                    'account_journal_suspense_account_id')
    def _nc_check_operation_accounts(self):
        for company in self:
            for suspense in (company[name] for name in SUSPENSE_FIELDS):
                if not suspense:
                    continue
                if suspense.company_ids and company not in suspense.company_ids:
                    raise ValidationError(self.env._("%(account)s belongs to another company.",
                                                     account=suspense.display_name))
                if not suspense.active:
                    raise ValidationError(self.env._("%(account)s is archived.", account=suspense.display_name))
                if suspense.account_type not in SUSPENSE_TYPES or not suspense.reconcile:
                    raise ValidationError(self.env._(
                        "%(account)s cannot hold unidentified payments: use a reconcilable current asset or current "
                        "liability account (never a receivable, payable or bank account).",
                        account=suspense.display_name))
                journals = self.env['account.journal'].sudo().search([('company_id', '=', company.id),
                                                                      ('type', 'in', ('bank', 'cash'))])
                methods = journals.inbound_payment_method_line_ids | journals.outbound_payment_method_line_ids
                forbidden = (company.transfer_account_id | company.account_journal_suspense_account_id
                             | journals.default_account_id | journals.suspense_account_id
                             | methods.payment_account_id)
                if suspense in forbidden:
                    raise ValidationError(self.env._(
                        "A suspense account for payments must differ from the transfer account, the bank "
                        "Suspense accounts, the Outstanding Receipts / Payments accounts and the bank / cash "
                        "accounts."))
            fee = company.nc_bank_fee_account_id
            if fee and fee.account_type not in FEE_TYPES:
                raise ValidationError(self.env._("%(account)s is not an expense account.", account=fee.display_name))


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    nc_payment_suspense_account_id = fields.Many2one(
        related='company_id.nc_payment_suspense_account_id', readonly=False)
    nc_customer_suspense_account_id = fields.Many2one(
        related='company_id.nc_customer_suspense_account_id', readonly=False)
    nc_supplier_suspense_account_id = fields.Many2one(
        related='company_id.nc_supplier_suspense_account_id', readonly=False)
    nc_account_suspense_account_id = fields.Many2one(
        related='company_id.nc_account_suspense_account_id', readonly=False)
    nc_bank_fee_account_id = fields.Many2one(related='company_id.nc_bank_fee_account_id', readonly=False)
