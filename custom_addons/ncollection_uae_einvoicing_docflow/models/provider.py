# -*- coding: utf-8 -*-
"""DocFlow on the connection record: the adapter choice, the environment and which of its companies this is. The login
is in the engine's encrypted, write-only secrets (``email``, ``password``, ``webhook_secret``); the hosts are
constants."""

import os

from odoo import api, fields, models
from odoo.exceptions import ValidationError

from ..lib.docflow import PRODUCTION_ENV, _guid


class EInvoiceProviderDocflow(models.Model):
    _inherit = 'ncollection.einvoice.provider'

    adapter = fields.Selection(selection_add=[('docflow', 'DocFlow')], ondelete={'docflow': 'set null'})
    nc_docflow_environment = fields.Selection(
        [('sandbox', 'Sandbox'), ('production', 'Production')], string='DocFlow environment', default='sandbox',
        required=True, help="Sandbox: sandbox-api.docflow.ae. Production: api.docflow.ae.")
    nc_docflow_company = fields.Char(
        string='Company ID at DocFlow', copy=False,
        help="The company identifier (GUID) DocFlow shows for this company. The check proves that it has this "
        "company's TRN.")

    @api.constrains('nc_docflow_company')
    def _check_nc_docflow_company(self):
        for provider in self:
            if provider.nc_docflow_company and not _guid(provider.nc_docflow_company):
                raise ValidationError(self.env._("The company ID at DocFlow is a GUID (8-4-4-4-12 characters)."))

    def _nc_environment(self):
        if self.adapter == 'docflow':
            return 'docflow:%s' % self.nc_docflow_environment
        return super()._nc_environment()

    def _nc_identity(self):
        identity = super()._nc_identity()
        return identity + (_guid(self.nc_docflow_company),) if self.adapter == 'docflow' else identity

    def _nc_account_key(self):
        key = super()._nc_account_key()
        if self.adapter != 'docflow':
            return key
        company = _guid(self.nc_docflow_company)
        return '%s:%s' % (company, key) if key and company else ''

    def _nc_live_identity(self):
        identity = super()._nc_live_identity()
        return identity + [_guid(self.nc_docflow_company)] if self.adapter == 'docflow' else identity

    @api.depends('nc_docflow_environment', 'nc_docflow_company')
    def _compute_nc_live(self):
        return super()._compute_nc_live()

    def _nc_live_problems(self):
        problems = super()._nc_live_problems()
        if self.adapter == 'docflow':
            if os.environ.get(PRODUCTION_ENV) != '1':
                problems.append(self.env._("Production is not enabled on this server by its operator."))
            problems.append(self.env._(
                "DocFlow production is not released: it was never tried with a DocFlow account, and its documentation "
                "does not cover received e-invoices or the tax authority's answer."))
        return problems

    def write(self, vals):
        identity = {provider: provider._nc_identity() for provider in self}
        result = super().write(vals)
        for provider in self:
            if provider.adapter == 'docflow' and provider._nc_identity() != identity[provider]:
                super(EInvoiceProviderDocflow, provider.sudo()).write({
                    'state': 'configured', 'asp_participant_id': False, 'nc_check': False, 'nc_checked_at': False,
                    'nc_check_error': False})  # what the other one answered is not true of this one
        return result
