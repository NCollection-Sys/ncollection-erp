# -*- coding: utf-8 -*-
"""A-Cube on the provider record: the adapter choice, the environment, whose account logs in, and what it says about
this company's legal entity. Credentials are never here: an own account uses the engine's encrypted, write-only secrets
(``email``, ``password``), the platform account is a file on the server (lib/acube.py); the hosts are constants, so a
provider record cannot point the adapter at another server."""

import logging
import os
import re
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

from odoo.addons.ncollection_uae_einvoicing.lib import adapter_contract as contract
from odoo.addons.ncollection_uae_einvoicing.models.transport import CHANNEL

from ..lib.acube import PRODUCTION_ENV

_logger = logging.getLogger(__name__)
MANAGER = 'ncollection_uae_einvoicing.group_einvoice_manager'
CHECK_VALID = timedelta(days=1)
OPEN_SUBMISSIONS = ('queued', 'in_flight', 'retry_wait', 'attention')


def _readable(instant):
    """'2026-12-22T00:35:37+00:00' as '2026-12-22 00:35 UTC'; anything of another shape as it came."""
    found = re.fullmatch(r'(\d{4}-\d\d-\d\d)T(\d\d:\d\d):\d\d(?:\.\d+)?(?:Z|\+00:00)', instant or '')
    return '%s %s UTC' % found.groups() if found else instant


class EInvoiceProviderAcube(models.Model):
    _inherit = 'ncollection.einvoice.provider'

    adapter = fields.Selection(selection_add=[('acube', 'A-Cube (PINT AE)')], ondelete={'acube': 'set null'})
    nc_acube_environment = fields.Selection(
        [('sandbox', 'Sandbox'), ('production', 'Production')], string='A-Cube environment', default='sandbox',
        required=True,
        help="Sandbox: ae-sandbox.api.acubeapi.com (test network). Production: ae.api.acubeapi.com. Credentials are "
        "issued per environment by A-Cube.")
    nc_acube_account = fields.Selection(
        [('platform', 'Platform account'), ('own', 'Own A-Cube account')], string='A-Cube account',
        default='platform', required=True,
        help="Platform account: the service operator's A-Cube account, kept on the server; the operator assigns this "
        "company's legal entity. Own account: a login of this company only, set below as credentials.")
    # what A-Cube answered about this company; written by the adapter job only
    nc_acube_entity_uuid = fields.Char(string='Legal entity ID', readonly=True, copy=False,
                                       help="A-Cube's identifier of this company. It is not the TIN.")
    nc_acube_entity_tin = fields.Char(string='Legal entity TIN', readonly=True, copy=False)
    nc_acube_entity_name = fields.Char(string='Registered name', readonly=True, copy=False)
    nc_acube_entity_status = fields.Char(string='Legal entity status', readonly=True, copy=False)
    nc_acube_entity_trn = fields.Char(string='VAT TRN at A-Cube', readonly=True, copy=False)
    nc_acube_entity_capabilities = fields.Char(string='Receives', readonly=True, copy=False)
    nc_acube_entity_synced = fields.Char(string='Published on the network', readonly=True, copy=False)
    nc_acube_checked_at = fields.Datetime(string='Connection checked', readonly=True, copy=False)
    nc_acube_check = fields.Selection([('queued', 'Checking'), ('ok', 'Connected'), ('failed', 'Failed')],
                                      string='Connection', readonly=True, copy=False)
    nc_acube_check_error = fields.Char(string='Connection error', readonly=True, copy=False)

    def _nc_environment(self):
        if self.adapter == 'acube':
            return 'acube:%s' % self.nc_acube_environment
        return super()._nc_environment()

    def _nc_acube_guard(self, vals):
        if not self.env.su and any(name.startswith(('nc_acube_entity_', 'nc_acube_check')) for name in vals):
            raise UserError(self.env._("What A-Cube reports about the company is written by the adapter only."))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            self._nc_acube_guard(vals)
        return super().create(vals_list)

    def write(self, vals):
        self._nc_acube_guard(vals)
        identity = {provider: provider._nc_acube_identity() for provider in self}
        result = super().write(vals)
        for provider in self:
            if provider._nc_acube_identity() != identity[provider]:
                # what the other account, company or environment said is not true of this one
                super(EInvoiceProviderAcube, provider.sudo()).write(dict(
                    self._nc_acube_blank(), asp_participant_id=False, nc_webhook_enabled=False,
                    state='configured' if provider.adapter else 'draft'))
        return result

    def _nc_acube_identity(self):
        self.ensure_one()
        return self.adapter, self.company_id.id, self.nc_acube_environment, self.nc_acube_account

    def _nc_identity(self):
        """The engine keeps it once the connection was used: another account may truthfully say that it does not know a
        document this one sent, and it would be sent twice."""
        identity = super()._nc_identity()
        return identity + (self.nc_acube_account,) if self.adapter == 'acube' else identity

    def _nc_account_key(self):
        key = super()._nc_account_key()
        return '%s:%s' % (self.nc_acube_account, key) if self.adapter == 'acube' and key else key

    # ------------------------------------------------------------------ real documents
    def _nc_live_identity(self):
        identity = super()._nc_live_identity()
        return identity + [self.nc_acube_account] if self.adapter == 'acube' else identity

    @api.depends('nc_acube_environment', 'nc_acube_account')
    def _compute_nc_live(self):
        return super()._compute_nc_live()

    def _nc_live_problems(self):
        problems = super()._nc_live_problems()
        if self.adapter != 'acube':
            return problems
        partner = self.company_id.partner_id
        if os.environ.get(PRODUCTION_ENV) != '1':
            problems.append(self.env._("Production is not enabled on this server by its operator."))
        if self.nc_acube_check != 'ok' or fields.Datetime.now() - self.nc_acube_checked_at > CHECK_VALID:
            problems.append(self.env._(
                "Check the connection first: the last check is missing, failed or older than a day."))
        # a sub-account may not read legal entities: A-Cube then refuses a wrong company at the first document itself
        elif self.nc_acube_entity_uuid or self.nc_acube_account == 'platform':
            if self.nc_acube_entity_status != 'Active':
                problems.append(self.env._("The legal entity is not active at A-Cube."))
            if self.nc_acube_entity_tin != partner.nc_tin:
                problems.append(self.env._("The TIN at A-Cube is not the TIN of this company."))
            if (self.nc_acube_entity_trn or '') != (partner.nc_trn or ''):
                problems.append(self.env._("The TRN at A-Cube is not the TRN of this company."))
        return problems

    def _nc_unverify(self):
        result = super()._nc_unverify()
        mine = self.filtered(lambda record: record.adapter == 'acube')
        if mine:
            mine.write(dict(self._nc_acube_blank(), asp_participant_id=False))
        return result

    @staticmethod
    def _nc_acube_blank():
        return dict.fromkeys(
            ['nc_acube_entity_%s' % name for name in (
                'uuid', 'tin', 'name', 'status', 'trn', 'capabilities', 'synced')]
            + ['nc_acube_checked_at', 'nc_acube_check', 'nc_acube_check_error'], False)

    # ------------------------------------------------------------------ the connection check
    def action_nc_acube_check(self):
        """Ask A-Cube who we are. In a job: a web request never waits on a provider."""
        if not self.env.user.has_group(MANAGER):
            raise AccessError(self.env._("Only an e-invoicing manager can check the connection."))
        self.check_access('write')
        self._nc_acube_enqueue_check()
        return True

    def _nc_acube_enqueue_check(self):
        for provider in self.filtered(lambda record: record.adapter == 'acube').sudo():
            provider.write({'nc_acube_check': 'queued', 'nc_acube_check_error': False})
            self.env['ncollection.einvoice.health']._nc_release(provider)
            provider.with_company(provider.company_id).with_delay(
                channel=CHANNEL, priority=1, description='Check the A-Cube connection',
                identity_key='nc-einv-acube-check-%s' % provider.id)._nc_job_acube_check()

    def _nc_enqueue_check(self):
        mine = self.filtered(lambda record: record.adapter == 'acube')
        mine._nc_acube_enqueue_check()
        return super(EInvoiceProviderAcube, self - mine)._nc_enqueue_check()

    def _nc_participant_changed(self):
        result = super()._nc_participant_changed()
        self._nc_acube_enqueue_check()
        return result

    def _nc_job_acube_check(self):
        self.ensure_one()
        provider = self.sudo()
        if provider.adapter != 'acube':
            return 'not A-Cube'
        now, Health = fields.Datetime.now(), self.env['ncollection.einvoice.health']
        try:
            entity = self.env['ncollection.einvoice']._nc_adapter(provider).fetch_participant()
        except (contract.AdapterError, UserError) as exc:
            # category, code and our own sentence: an AdapterError never carries a credential or a provider's text
            provider.write({'nc_acube_check': 'failed', 'nc_acube_checked_at': now,
                            'nc_acube_check_error': str(exc)[:300], 'state': 'configured'})
            if isinstance(exc, contract.AdapterError):
                Health._nc_note(provider, exc)
            _logger.warning('A-Cube connection check of provider %s failed: %s', provider.id,
                            getattr(exc, 'code', type(exc).__name__))
            return 'failed'
        vals = dict(self._nc_acube_blank(), nc_acube_check='ok', nc_acube_checked_at=now, state='verified')
        if entity:
            vals.update(nc_acube_entity_uuid=entity['uuid'], nc_acube_entity_tin=entity['tin'],
                        nc_acube_entity_name=entity['name'], nc_acube_entity_status=entity['status'],
                        nc_acube_entity_trn=entity['vat_trn'],
                        nc_acube_entity_synced=_readable(entity['network_synced_at']),
                        nc_acube_entity_capabilities=', '.join(entity['capabilities']))
            # A-Cube registers the TIN on the network when the entity becomes Active (scheme 0235)
            vals['asp_participant_id'] = '0235:%s' % entity['tin'] if entity['status'] == 'Active' else False
        provider.write(vals)
        Health._nc_note(provider)
        provider._nc_check_passed()
        return 'ok'
