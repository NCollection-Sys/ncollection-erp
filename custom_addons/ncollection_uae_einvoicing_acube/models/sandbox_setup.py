# -*- coding: utf-8 -*-
"""A workspace becomes an A-Cube SANDBOX test company, at the platform's request (``ncollection.admin.service``).

The platform decides WHICH legal entity a workspace is and writes that on the server (lib/acube.py, the platform
account); this side prepares the company for it and answers how the connection check went. It never touches a company
that already keeps books of its own, never the production environment, and never sends a document."""
import re

from odoo import api, models
from odoo.exceptions import UserError

from .provider import OPEN_SUBMISSIONS

SANDBOX_TIN = 'ncollection_uae_einvoicing_acube.sandbox_tin'
OLD_MARK = 'ncollection.einvoice.sandbox.fixture'  # workspaces prepared by scripts/dev/einvoice_sandbox_seed.py
_PARTY = {'name', 'tin', 'trn'}
SAMPLE_PRODUCT = 'SB-GOODS'
SAMPLE_HS_CODE = '88098432324'  # accepted by the sandbox


class AdminService(models.AbstractModel):
    _inherit = 'ncollection.admin.service'

    @api.model
    def _nc_service_keys(self):
        return dict(super()._nc_service_keys(),
                    einvoice_sandbox_link={'actor', 'company', 'customer'},
                    einvoice_sandbox_check={'actor', 'start'},
                    einvoice_sandbox_unlink={'actor'})

    # ------------------------------------------------------------------ the three calls
    @api.model
    def einvoice_sandbox_link(self, vals):
        """Prepare the one company of this workspace; answer what the server's assignment must name."""
        env = self._service_only('einvoice_sandbox_link', vals)
        party, customer = self._nc_sandbox_party(vals.get('company')), None
        if vals.get('customer'):
            customer = self._nc_sandbox_party(vals['customer'])
        company = self._nc_sandbox_company(env, party['tin'])
        self._nc_sandbox_numbering(env, company)
        self._nc_sandbox_identity(env, company, party)
        self._nc_sandbox_books(env, company)
        if customer and customer['tin'] != party['tin']:
            self._nc_sandbox_samples(env, company, customer)
        env['ir.config_parameter'].set_param(SANDBOX_TIN, party['tin'])
        return {'database_uuid': env['ir.config_parameter'].get_param('database.uuid'), 'company_id': company.id}

    @api.model
    def einvoice_sandbox_check(self, vals):
        """What A-Cube said about this company last; ``start`` asks it again, in the e-invoicing worker."""
        env = self._service_only('einvoice_sandbox_check', vals)
        provider = self._nc_sandbox_provider(env)
        if not provider:
            raise UserError(self.env._("This workspace is not linked to the A-Cube Sandbox."))
        if vals.get('start'):
            provider._nc_acube_enqueue_check()
        return {'state': provider.nc_acube_check or 'none', 'error': provider.nc_acube_check_error or '',
                'name': provider.nc_acube_entity_name or '', 'status': provider.nc_acube_entity_status or ''}

    @api.model
    def einvoice_sandbox_unlink(self, vals):
        """Say whether the assignment may be taken away: not while a document is on its way."""
        env = self._service_only('einvoice_sandbox_unlink', vals)
        if env['ncollection.einvoice.submission'].search_count([('state', 'in', OPEN_SUBMISSIONS)], limit=1):
            raise UserError(self.env._("A document of this company is still on its way. Try again when it is done."))
        return {'ok': True}

    # ------------------------------------------------------------------ guards
    @api.model
    def _nc_sandbox_party(self, party):
        if (not isinstance(party, dict) or set(party) != _PARTY or not str(party['name'] or '').strip()
                or not re.fullmatch(r'\d{10}', str(party['tin'])) or not re.fullmatch(r'\d{15}', str(party['trn']))):
            raise UserError(self.env._("Malformed request."))
        return {'name': str(party['name']).strip()[:120], 'tin': str(party['tin']), 'trn': str(party['trn'])}

    @api.model
    def _nc_sandbox_provider(self, env):
        return env['ncollection.einvoice.provider'].search(
            [('adapter', '=', 'acube'), ('nc_acube_account', '=', 'platform'),
             ('nc_acube_environment', '=', 'sandbox'), ('nc_link_state', 'in', ('staged', 'approved', 'active'))],
            order='id desc', limit=1)

    @api.model
    def _nc_sandbox_company(self, env, tin):
        company = env['res.company'].with_context(active_test=False).search([])
        if len(company) != 1:
            raise UserError(self.env._("A test workspace holds exactly one company; this one holds %s.", len(company)))
        if company.chart_template != 'ae' or company.currency_id.name != 'AED':
            raise UserError(self.env._("This company does not keep UAE books in AED."))
        if env['ncollection.einvoice.provider'].search_count([('nc_acube_environment', '=', 'production')], limit=1):
            raise UserError(self.env._("This company is set up for production, so it cannot become a test company."))
        params = env['ir.config_parameter']
        partner = company.partner_id
        # a test company only while it still carries the test identity: one that went on to real use has its own TIN
        mine = partner.nc_tin and (params.get_param(SANDBOX_TIN) == partner.nc_tin or params.get_param(OLD_MARK))
        if not mine and ((partner.nc_tin or tin) != tin or partner.nc_trn and not partner.nc_tin
                         or env['ncollection.einvoice.provider'].search_count([('adapter', '!=', False)], limit=1)):
            raise UserError(self.env._(
                "This company already has its own tax numbers or e-invoicing provider, so it may be a real one. "
                "Use a new workspace for tests."))
        if not mine and env['account.move'].search_count([('state', '!=', 'draft')], limit=1):
            raise UserError(self.env._(
                "This company already has posted accounting documents, so it may be a real one. "
                "Use a new workspace for tests."))
        if mine and partner.nc_tin != tin and env['ncollection.einvoice.submission'].search_count([], limit=1):
            raise UserError(self.env._(
                "This company already sent test documents under another test identity. Link it to that one again."))
        return company

    # ------------------------------------------------------------------ preparation; a second run changes nothing
    @api.model
    def _nc_sandbox_numbering(self, env, company):
        """Numbers of its own: A-Cube keeps what earlier test workspaces sent under the same legal entity."""
        if env['account.move'].search_count([('state', '!=', 'draft')], limit=1):
            return
        journal = env['account.journal'].search(
            [('type', '=', 'sale'), ('company_id', '=', company.id)], order='sequence, id', limit=1)
        code = ('T' + env['ir.config_parameter'].get_param('database.uuid').replace('-', '')[:4]).upper()
        if journal and journal.code != code:
            journal.code = code

    @api.model
    def _nc_sandbox_identity_vals(self, env, party):
        uae = env.ref('base.ae')
        dubai = env['res.country.state'].search([('country_id', '=', uae.id), ('code', '=', 'DU')], limit=1)
        return {'street': 'Al Maktoum Road', 'city': 'Dubai', 'state_id': dubai.id, 'country_id': uae.id,
                'nc_tin': party['tin'], 'nc_trn': party['trn'], 'company_registry': '1%s0001' % party['tin'],
                'nc_legal_reg_type': 'TL', 'nc_legal_reg_authority': 'Dubai Department of Economy'}

    @api.model
    def _nc_sandbox_identity(self, env, company, party):
        if company.name != party['name']:
            company.name = party['name']
        partner = company.partner_id
        if (partner.nc_tin, partner.nc_trn) != (party['tin'], party['trn']):
            partner.write(self._nc_sandbox_identity_vals(env, party))

    @api.model
    def _nc_sandbox_books(self, env, company):
        Tax, Map = env['account.tax'].with_context(lang='en_US'), env['ncollection.einvoice.tax.map']
        mine = [('company_id', '=', company.id)]
        standard = company.account_sale_tax_id | company.account_purchase_tax_id | Tax.search(
            mine + [('type_tax_use', '=', 'sale'), ('name', '=', '5% DU')], limit=1)
        zero = Tax.search(mine + [('type_tax_use', '=', 'sale'), ('name', '=', '0%')], limit=1)
        for taxes, category in ((standard.filtered(lambda tax: tax.amount == 5), 'S'), (zero, 'Z')):
            for tax in taxes:
                if not Map.search_count(mine + [('tax_id', '=', tax.id)], limit=1):
                    Map.create({'company_id': company.id, 'tax_id': tax.id, 'pint_category': category})
        Config = env['ncollection.einvoice.config']
        config = Config.search(mine, limit=1)
        if not config:
            Config.create({'company_id': company.id, 'enabled': True, 'default_payment_means_code': '10'})
        elif not config.enabled:
            config.enabled = True
        # a new connection is used as soon as A-Cube confirmed it (_nc_check_passed); one that was used under another
        # test identity is replaced, never renamed
        provider = self._nc_sandbox_provider(env)
        if provider and provider.nc_generation and provider.nc_bound_account == provider._nc_account_key():
            return
        if not provider or provider.nc_generation:
            provider = env['ncollection.einvoice.provider'].create({
                'adapter': 'acube', 'nc_acube_environment': 'sandbox', 'nc_acube_account': 'platform',
                'name': 'A-Cube Sandbox', 'company_id': company.id})
        provider.nc_auto_activate = True

    @api.model
    def _nc_sandbox_samples(self, env, company, customer):
        """Somebody the sandbox can deliver to, and something to sell."""
        Partner, Product = env['res.partner'], env['product.template']
        if not Partner.search_count([('nc_tin', '=', customer['tin']), ('id', '!=', company.partner_id.id)], limit=1):
            Partner.create(dict(self._nc_sandbox_identity_vals(env, customer), name=customer['name'],
                                company_type='company'))
        if not Product.search_count([('default_code', '=', SAMPLE_PRODUCT)], limit=1):
            Product.create({'name': 'Sandbox goods', 'default_code': SAMPLE_PRODUCT, 'list_price': 100.0,
                            'type': 'consu', 'nc_item_type': 'G', 'nc_hs_code': SAMPLE_HS_CODE})
