# -*- coding: utf-8 -*-
"""Per-company e-invoicing configuration, the provider record, and the two explicit maps (tax, payment means).

Nothing here is seeded with a guess: the tax map and the payment map start EMPTY and are filled by an administrator,
because
Odoo's own data cannot say what a ``0% EXT`` tax or a ``manual`` payment method means in PINT-AE terms."""

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from ..lib import codelists, spec
from .guards import stays_in_reach, without_unsafe_defaults

SERVICE_GROUP = 'ncollection_uae_einvoicing.group_einvoice_service'


def _codelist_selection(name):
    def selection(self):
        rows = codelists.load(name).rows
        return [(code, '%s — %s' % (code, row.get('name', ''))) for code, row in sorted(rows.items())]

    return selection


class EInvoiceConfig(models.Model):
    _name = 'ncollection.einvoice.config'
    _description = 'UAE e-invoicing configuration (per company)'
    _rec_name = 'company_id'

    company_id = fields.Many2one(
        'res.company', required=True, default=lambda self: self.env.company, index=True, ondelete='cascade'
    )
    enabled = fields.Boolean(
        default=False,
        help="Switches e-invoicing on for THIS company. Installing the module never enables it: an administrator "
        "does, "
        "company by company.",
    )
    spec_version = fields.Char(
        string='PINT-AE release',
        compute='_compute_spec_version',
        help="The pinned official release every e-invoice of this company is built and validated "
        "against. It is stored on each e-invoice.",
    )
    default_payment_means_code = fields.Selection(
        _codelist_selection('payment_means'),
        string='Default payment means',
        help="Used only when neither the document nor a payment-method map says otherwise. There is no built-in "
        "default: "
        "an e-invoice with no payment means configured is blocked, not guessed.",
    )
    default_bank_account_id = fields.Many2one(
        'res.partner.bank',
        string='Payee bank account',
        domain="[('partner_id', '=', company_partner_id)]",
        help="The account written as the payee account of a credit transfer (payment means 30).",
    )
    company_partner_id = fields.Many2one(related='company_id.partner_id')
    effective_date = fields.Date(
        string='E-invoicing effective date',
        help="The date the UAE e-invoicing system became effective for this company (its mandatory implementation "
        "date under MD 244/2025 as amended by MR 66/2026, or its voluntary start). Used only by the 24-month airline "
        "air-waybill exclusion of MD 243/2025 Art 4(1)(d); never assumed when empty.",
    )
    vat_issue_days = fields.Integer(
        string='VAT Law issuance period (days)',
        help="MD 243/2025 Art 6(4): a Registrant issues within the timeline of the VAT Law. That period has not been "
        "confirmed from the VAT Decree-Law by this project (OCQ-23), so it is configuration: empty means the VAT-Law "
        "deadline is not computed. The 14-Business-Day deadline of Art 6(5) is computed regardless.",
    )

    unmapped_sale_tax_ids = fields.Many2many(
        'account.tax',
        string='Sales taxes without a PINT-AE category',
        compute='_compute_unmapped_sale_tax_ids',
        help="Active sales taxes of this company that no tax map classifies yet. An invoice using one of them is "
        "blocked at Prepare (NCOLLECTION:tax-unmapped); this lists them up front so a new company can be set up "
        "before its first invoice. Nothing is classified automatically: a tax's rate does not say whether it is "
        "zero rated, exempt or out of scope.",
    )

    def _compute_unmapped_sale_tax_ids(self):
        # the same rule Prepare applies (models/prepare.py ``_nc_tax_maps``): the sales taxes this company can
        # invoice with (its own and, for a branch, its parent companies'), classified by the company that owns them
        Tax = self.env['account.tax']
        Map = self.env['ncollection.einvoice.tax.map'].sudo()
        for config in self:
            company = config.company_id
            if not company:
                config.unmapped_sale_tax_ids = Tax
                continue
            chain = company.parent_ids.ids
            taxes = Tax.sudo().search([('company_id', 'in', chain), ('type_tax_use', '=', 'sale')])
            mapped = Map.search([('company_id', 'in', chain), ('tax_id', 'in', taxes.ids)]).tax_id
            config.unmapped_sale_tax_ids = (taxes - mapped).with_env(self.env)

    def write(self, vals):
        result = super().write(vals)
        stays_in_reach(self, vals)
        return result

    @api.constrains('vat_issue_days')
    def _check_vat_issue_days(self):
        for config in self:
            if config.vat_issue_days < 0:
                raise ValidationError(self.env._("The VAT Law issuance period cannot be negative."))

    @api.constrains('default_bank_account_id', 'company_id')
    def _check_bank_account_is_the_companys(self):
        for config in self:
            account = config.default_bank_account_id
            if account and account.partner_id != config.company_id.partner_id:
                raise ValidationError(self.env._("The payee bank account must belong to the company."))

    _company_unique = models.Constraint(
        'unique(company_id)', 'There is already an e-invoicing configuration for this company.'
    )

    def _compute_spec_version(self):
        for config in self:
            config.spec_version = spec.get_profile().key


class EInvoiceHoliday(models.Model):
    """An official holiday of the Federal Government: not a Business Day (MD 243/2025 Art 1, "Business Day").

    Holidays are announced every year and several follow the lunar calendar, so they are data, maintained by an
    e-invoicing manager, never a list in code. A company-less row applies to every company of the workspace."""

    _name = 'ncollection.einvoice.holiday'
    _description = 'UAE official holiday (e-invoicing business days)'
    _order = 'date'

    date = fields.Date(required=True, index=True)
    name = fields.Char(required=True)
    company_id = fields.Many2one(
        'res.company', index=True, ondelete='cascade', help="Empty: the holiday applies to every company."
    )

    _date_company_unique = models.Constraint('unique(date, company_id)', 'This holiday is already in the calendar.')

    def write(self, vals):
        result = super().write(vals)
        stays_in_reach(self, vals)
        return result

    @api.model
    def _nc_dates(self, company):
        """The holiday dates that apply to ``company``."""
        rows = self.sudo().search(['|', ('company_id', '=', False), ('company_id', '=', company.id)])
        return frozenset(rows.mapped('date'))


class EInvoiceProvider(models.Model):
    """The ASP, as the engine knows it: a name, the adapter that talks to it, and what the ASP reported back.

    The core defines NO adapter and NO transport: ``adapter`` is a selection extended by a provider module
    (``ncollection_uae_einvoicing_<asp>``). Participant registration is the ASP's act, so ``asp_participant_id`` is a
    network
    field written from the adapter's result, never typed or derived here."""

    _name = 'ncollection.einvoice.provider'
    _description = 'UAE e-invoicing provider (ASP)'

    name = fields.Char(required=True)
    company_id = fields.Many2one(
        'res.company', required=True, default=lambda self: self.env.company, index=True, ondelete='cascade'
    )
    adapter = fields.Selection([], help="Provided by an ncollection_uae_einvoicing_<asp> module.")
    asp_participant_id = fields.Char(string='Participant ID (registered by the ASP)', readonly=True, copy=False)
    state = fields.Selection(
        [('draft', 'Not configured'), ('configured', 'Configured'), ('verified', 'Credentials verified')],
        default='draft',
        readonly=True,
        copy=False,
    )

    _company_unique = models.Constraint(
        'unique(company_id)', 'A company has one ASP: it sends and receives through the same provider.'
    )

    @api.model_create_multi
    def create(self, vals_list):
        creator = self
        if not self.env.su:
            creator = without_unsafe_defaults(self, {'name', 'company_id', 'adapter'})
            for vals in vals_list:
                engine = {name for name in vals if name in ('asp_participant_id', 'state')
                          or name.startswith('nc_inbound_')}
                if engine and not self.env.user.has_group(SERVICE_GROUP):
                    raise UserError(
                        self.env._("Participant and credential state are written by the provider adapter.")
                    )
        return super(EInvoiceProvider, creator).create(vals_list)

    def write(self, vals):
        engine = {name for name in vals if name in ('asp_participant_id', 'state') or name.startswith('nc_inbound_')}
        if not self.env.su and engine:
            if not self.env.user.has_group(SERVICE_GROUP):
                raise UserError(self.env._("Participant and credential state are written by the provider adapter."))
        before = {provider: (provider.adapter, provider._nc_environment(), provider.company_id) for provider in self}
        confirmed = {provider: provider._nc_live_identity() for provider in self.sudo() if provider.nc_live_key}
        result = super().write(vals)
        stays_in_reach(self, vals)
        for provider, identity in confirmed.items():
            if provider._nc_live_identity() != identity:  # ended for good: switching back is a new confirmation
                provider.write({'nc_live_key': False, 'nc_live_confirmed_at': False, 'nc_live_confirmed_by': False})
        for provider, (adapter, environment, company) in before.items():
            if provider.company_id != company:
                provider._nc_check_company_change()
            if provider._nc_environment() != environment:
                provider._nc_check_environment_change(same_provider=provider.adapter == adapter)
                # a position in one provider's list means nothing in another's: what came before it would be skipped
                provider.sudo().write({'nc_inbound_cursor': False, 'nc_inbound_polled_at': False,
                                       'nc_inbound_next_at': False, 'nc_inbound_failures': 0,
                                       'nc_webhook_enabled': False})  # it was switched on for the other one
        return result

    def _nc_check_company_change(self):
        """What a provider received and sent belongs to the company it was received and sent for."""
        for model in ('submission', 'event', 'inbound'):
            if self.env['ncollection.einvoice.%s' % model].sudo().with_context(active_test=False).search_count(
                    [('provider_id', '=', self.id)], limit=1):
                raise UserError(self.env._(
                    "This provider already exchanged documents for its company, so the company cannot change."))

    def _nc_participant_changed(self):
        """The provider announced that this company's registration changed. An adapter that can read it extends this;
        the announcement itself is never believed."""

    def _nc_environment(self):
        """Which provider, and which of its environments, this record speaks to. An adapter with more than one
        environment extends it."""
        self.ensure_one()
        return self.adapter or ''

    def _nc_is_test(self):
        """An environment named '<adapter>:sandbox' issues nothing."""
        self.ensure_one()
        return self._nc_environment().endswith(':sandbox')

    def _nc_check_environment_change(self, same_provider):
        """A document sent to one environment is unknown in every other: switching while one is outstanding could send
        it twice, and a document accepted by a sandbox was never issued. So the environment is fixed by the first
        submission (test in a separate workspace), and the ASP changes only when nothing is outstanding."""
        submissions = self.env['ncollection.einvoice.submission'].sudo().search([('provider_id', '=', self.id)])
        if not same_provider:
            # coming back to an ASP used before (also by way of "no provider") must be to the environment used then
            now = self._nc_environment()
            submissions = submissions.filtered(
                lambda sub: sub.state in ('queued', 'in_flight', 'retry_wait', 'attention')
                or (self.adapter and sub.environment and sub.environment != now
                    and sub.environment.split(':')[0] == self.adapter))
        # a test document received from a sandbox must never sit among, or shadow as a "duplicate", the real ones
        now = self._nc_environment()
        if any(came_from != now and came_from.split(':')[0] == self.adapter
               for came_from in self._nc_inbound_environments()):
            raise UserError(self.env._(
                "E-invoices were already received through this provider, so its environment cannot change. Use a "
                "separate workspace for sandbox tests."))
        if submissions:
            raise UserError(self.env._(
                "E-invoices were already submitted through this provider, so its environment cannot change. Use a "
                "separate workspace for sandbox tests, and finish outstanding submissions before changing the ASP."))


class EInvoiceTaxMap(models.Model):
    _name = 'ncollection.einvoice.tax.map'
    _description = 'Odoo tax → PINT-AE VAT category'
    _order = 'company_id, tax_id'

    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company, index=True)
    tax_id = fields.Many2one(
        'account.tax', required=True, domain="[('company_id', '=', company_id)]", ondelete='cascade'
    )
    pint_category = fields.Selection(
        [
            ('S', 'S — Standard rate'),
            ('Z', 'Z — Zero rated'),
            ('E', 'E — Exempt'),
            ('O', 'O — Not subject to VAT'),
            ('AE', 'AE — Reverse charge'),
            ('N', 'N — Standard rate additional VAT (margin scheme)'),
        ],
        required=True,
    )
    exemption_code = fields.Char(help="Required for category E (the reason the supply is exempt).")
    rcm_goods_type = fields.Selection(
        _codelist_selection('rcm_goods_type'), string='Reverse-charge goods type', help="Required for category AE."
    )
    rc_narrative = fields.Char(
        string='Reverse-charge narrative',
        help="Why the supply is subject to the domestic reverse charge, e.g. the Cabinet Decision that applies. "
        "Required on a reverse-charge e-invoice (UAE Electronic Invoicing Guidelines V2.1 §10.5.1); written as the "
        "VAT exemption reason text (IBT-120) of the reverse-charge VAT breakdown.",
    )
    pint_rate = fields.Float(
        string='Rate shown on the line',
        digits=(16, 2),
        help="Reverse charge (AE) and the margin scheme (N) are booked at 0% in Odoo, but PINT-AE shows the rate on "
        "the line (for N the VAT amount stays 0, ibr-108-ae). Used only for categories AE and N.",
    )

    _tax_unique = models.Constraint('unique(company_id, tax_id)', 'This tax is already mapped.')

    def write(self, vals):
        result = super().write(vals)
        stays_in_reach(self, vals)
        return result

    @api.constrains('pint_category', 'exemption_code', 'rcm_goods_type', 'pint_rate')
    def _check_category_requirements(self):
        for record in self:
            if record.pint_category not in spec.get_profile().tax_categories:
                raise ValidationError(self.env._("'%s' is not a valid PINT-AE VAT category.", record.pint_category))
            if record.pint_category == 'E' and not record.exemption_code:
                raise ValidationError(self.env._("An exempt tax needs its exemption reason."))
            if record.pint_category == 'AE' and not (record.rcm_goods_type and record.pint_rate > 0):
                raise ValidationError(
                    self.env._("A reverse-charge tax needs its goods type and the rate shown on the line.")
                )
            if record.pint_category == 'N' and not (record.pint_rate > 0 and not record.tax_id.amount):
                # the margin scheme shows the rate but carries NO VAT amount (ibr-108-ae; official sample)
                raise ValidationError(
                    self.env._("A margin-scheme tax is booked at 0% and needs the rate shown on the line.")
                )

    @api.constrains('company_id', 'tax_id')
    def _check_company(self):
        for record in self:
            if record.tax_id.company_id and record.tax_id.company_id != record.company_id:
                raise ValidationError(self.env._("The tax belongs to another company."))


class EInvoicePaymentMap(models.Model):
    _name = 'ncollection.einvoice.payment.map'
    _description = 'Journal → PINT-AE payment means'
    _order = 'company_id, journal_id'

    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company, index=True)
    journal_id = fields.Many2one(
        'account.journal', required=True, domain="[('company_id', '=', company_id)]", ondelete='cascade'
    )
    pint_code = fields.Selection(_codelist_selection('payment_means'), string='Payment means', required=True)

    _journal_unique = models.Constraint('unique(company_id, journal_id)', 'This journal is already mapped.')

    def write(self, vals):
        result = super().write(vals)
        stays_in_reach(self, vals)
        return result

    @api.constrains('company_id', 'journal_id')
    def _check_company(self):
        for record in self:
            if record.journal_id.company_id != record.company_id:
                raise ValidationError(self.env._("The journal belongs to another company."))
