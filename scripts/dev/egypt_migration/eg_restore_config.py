# After the Egyptian chart is loaded: re-create the bank / cash journals (empty) and the invoice charge types, each on
# its own custom account re-created with the same code / name / type, or on the Egyptian account of the same type.
# No transaction, no balance. Then proves an invoice + payment workflow inside a transaction that is rolled back.
import json, os
env = env  # noqa: F821
co = env.company
assert co.chart_template == 'eg' and co.currency_id.name == 'EGP', 'REFUSED: not on eg/EGP'
assert not env['account.move'].search_count([]), 'REFUSED: books not empty'
Acc, Tax = env['account.account'], env['account.tax']
for spec in json.loads(os.environ.get('NC_EG_JOURNALS') or '[]'):
    if not env['account.journal'].search_count([('code', '=', spec['code']), ('company_id', '=', co.id)]):
        j = env['account.journal'].create({'code': spec['code'], 'type': spec['type'], 'name': spec['name']})
        print('JOURNAL_RECREATED=%s %s account=%s' % (j.code, j.type, j.default_account_id.code))
for t in json.loads(os.environ.get('NC_EG_CAPTURE') or '[]'):
    a = t['account']
    acc = Acc.search([('code', '=', a['code']), ('company_ids', 'in', co.id)], limit=1)
    how = 'same code'
    if not acc and a['custom']:
        acc, how = Acc.create({'code': a['code'], 'name': a['name'], 'account_type': a['type']}), 'custom account re-created'
    elif not acc:
        acc, how = Acc.search([('account_type', '=', a['type']), ('company_ids', 'in', co.id)], limit=1), 'Egyptian account of the same type'
    assert acc, 'no account for %s' % a
    taxes = Tax
    for x in t['taxes']:
        m = Tax.search([('type_tax_use', '=', x['use']), ('amount', '=', x['amount']), ('amount_type', '=', x['amount_type']),
                        ('company_id', '=', co.id)], limit=1)
        print('TAX_MAP %s -> %s' % (x, m.name or 'NONE (left empty, needs a decision)'))
        taxes |= m
    vals = dict(t['vals'], name=t['name_en'], account_id=acc.id, tax_ids=[(6, 0, taxes.ids)])
    rec = env['ncollection.invoice.adjustment.type'].with_context(lang='en_US').create(vals)
    if t['name_ar'] != t['name_en']:
        rec.with_context(lang='ar_001').name = t['name_ar']
    print('CHARGE_TYPE_RECREATED=%s account=%s %s (%s) taxes=%s' % (rec.name, acc.code, acc.name, how, taxes.mapped('name')))
env.cr.commit()
# workflow proof, rolled back: never persists
sp = env.cr.savepoint()
p = env['res.partner'].search([('customer_rank', '>', 0)], limit=1) or env['res.partner'].search([('is_company', '=', True)], limit=1)
tax = co.account_sale_tax_id
inv = env['account.move'].create({'move_type': 'out_invoice', 'partner_id': p.id, 'invoice_line_ids': [
    (0, 0, {'name': 'workflow check', 'quantity': 1, 'price_unit': 100, 'tax_ids': [(6, 0, tax.ids)]})]})
inv.action_post()
wiz = env['account.payment.register'].with_context(active_model='account.move', active_ids=inv.ids).create({})
wiz.action_create_payments()
print('WORKFLOW invoice=%s total=%s tax=%s receivable=%s payment_state=%s currency=%s' % (
    inv.name, inv.amount_total, tax.name, inv.line_ids.filtered(lambda l: l.account_id.account_type == 'asset_receivable').account_id.code,
    inv.payment_state, inv.currency_id.name))
sp.close(rollback=True)
env.cr.rollback()
print('AFTER_ROLLBACK moves=%s' % env['account.move'].search_count([]))
