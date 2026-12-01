# -*- coding: utf-8 -*-
# pylint: disable=print-used
"""READ-ONLY feature-parity probe of ONE tenant database (Requirement 04, Balance Cloud vs Atlas Core).

Run inside `odoo shell -d <tenant> --no-http --log-level=error < scripts/dev/tenant_feature_probe.py` on each
platform and compare the JSON lines. It writes nothing (the transaction is rolled back at the end).

What it answers, per tenant:
  * modules     - every installed ncollection_* module + version, and the ones a feature depends on
  * settings    - the platform-pushed level of each Settings section (``business`` holds Main Currency)
  * accounting  - chart, currency, fiscal country, company country, entries count
  * mark_paid   - Mark as Paid exists only in ncollection_journal_operations AND appears only on a payment still on an
                  Outstanding account: per bank / cash journal, which payment methods route through one, and how many
                  posted payments are pending now
"""
import json

out = {'db': env.cr.dbname}  # noqa: F821
Module = env['ir.module.module'].sudo()  # noqa: F821
mods = Module.search([('state', '=', 'installed'), ('name', '=like', 'ncollection_%')])
out['modules'] = {m.name: m.latest_version for m in mods}
for name in ('ncollection_journal_operations', 'ncollection_bank_reconciliation', 'ncollection_account_core',
             'l10n_eg', 'l10n_ae', 'mass_mailing'):
    out.setdefault('key_modules', {})[name] = Module.search([('name', '=', name)]).state or 'absent'
Policy = env.get('ncollection.settings.policy')  # noqa: F821
out['settings_levels'] = Policy.sudo()._nc_platform_levels() if Policy is not None else 'n/a'
company = env['res.company'].sudo().search([], order='id', limit=1)  # noqa: F821
out['accounting'] = {
    'chart': company.chart_template, 'currency': company.currency_id.name,
    'fiscal_country': company.account_fiscal_country_id.code, 'country': company.country_id.code,
    'entries': env['account.move'].sudo().search_count([]),  # noqa: F821
}
journals = env['account.journal'].sudo().search([('type', 'in', ('bank', 'cash'))])  # noqa: F821
out['mark_paid'] = []
for journal in journals:
    lines = journal.inbound_payment_method_line_ids | journal.outbound_payment_method_line_ids
    out['mark_paid'].append({
        'journal': journal.name, 'company': journal.company_id.name,
        'outstanding_methods': [(line.name, line.payment_type, line.payment_account_id.code or None) for line in lines
                                if line.payment_account_id and line.payment_account_id != journal.default_account_id],
    })
Payment = env['account.payment'].sudo()  # noqa: F821
if 'nc_can_mark_paid' in Payment._fields:
    out['payments_pending_mark_paid'] = len(Payment.search([('state', 'in', ('in_process', 'paid'))]).filtered(
        'nc_can_mark_paid'))
print('PROBE=' + json.dumps(out, sort_keys=True, default=str))
env.cr.rollback()  # noqa: F821
