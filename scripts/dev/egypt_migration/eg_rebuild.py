# Re-creates every document, payment and reconciliation of the extract on the (now Egyptian) chart.
# Amounts, dates, partners, names and tax rates are the ORIGINAL ones; a historical 15% tax keeps the issued VAT.
import json, os
from odoo import Command
X = json.load(open(os.environ['NC_EG_EXTRACT']))
env = env  # noqa: F821
co = env.company
assert co.currency_id.name == 'EGP' and co.chart_template == 'eg', 'REFUSED: company not on eg/EGP'
assert not env['account.move'].search_count([]), 'REFUSED: books not empty'
for spec in json.loads(os.environ.get('NC_EG_JOURNALS') or '[]'):  # bank / cash journals the Egyptian chart does not create
    if not env['account.journal'].search_count([('code', '=', spec['code']), ('company_id', '=', co.id)]):
        jr = env['account.journal'].create({'code': spec['code'], 'type': spec['type'], 'name': spec['name']})
        print('JOURNAL_RECREATED=%s %s %s' % (jr.code, jr.type, jr.default_account_id.code))
J = {j.code: j for j in env['account.journal'].search([('company_id', '=', co.id)])}
sale_j = env['account.journal'].search([('type', '=', 'sale'), ('company_id', '=', co.id)], limit=1)
purch_j = env['account.journal'].search([('type', '=', 'purchase'), ('company_id', '=', co.id)], limit=1)
cogs = env['account.account'].search([('account_type', '=', 'expense_direct_cost'), ('company_ids', 'in', co.id)], limit=1)
ACC = {'income': sale_j.default_account_id, 'expense': purch_j.default_account_id, 'expense_direct_cost': cogs}
jmap = {'INV': sale_j, 'BILL': purch_j}
mapping = {}

def hist_tax(use):
    name = 'VAT 15% (historical, as issued)' + (' - purchase' if use == 'purchase' else '')
    t = env['account.tax'].with_context(active_test=False).search([('name', '=', name), ('company_id', '=', co.id)], limit=1)
    if not t:
        base = env['account.tax'].search([('type_tax_use', '=', use), ('amount', '=', 14), ('amount_type', '=', 'percent'),
                                          ('company_id', '=', co.id)], limit=1)
        assert base, 'no Egyptian 14%% %s tax to model the historical one on' % use
        t = base.copy({'name': name, 'amount': 15.0, 'description': '15% (historical)'})
    return t
TAX = {'15%': {'sale': hist_tax('sale'), 'purchase': hist_tax('purchase')}}

def product(label):
    if not label:
        return env['product.product']
    p = env['product.product'].with_context(active_test=False).search([]).filtered(lambda r: r.display_name == label)[:1]
    return p

new = {}
for m in X['moves']:
    if m['origin_payment'] or m['type'] == 'entry':
        continue
    use = 'sale' if m['type'].startswith('out') else 'purchase'
    lines = []
    for l in m['lines']:
        if l['type'] not in ('product', 'line_section', 'line_note'):
            continue
        acc = ACC.get(l['acc_type'])
        assert acc, 'unmapped account type %s' % l['acc_type']
        mapping.setdefault(l['account'], acc.code)
        lines.append(Command.create({'product_id': product(l['product']).id or False, 'name': l['name'], 'quantity': l['qty'],
                                     'price_unit': l['price'], 'discount': l['discount'], 'account_id': acc.id,
                                     'tax_ids': [Command.set([TAX[t][use].id for t in l['taxes']])]}))
    vals = {'move_type': m['type'], 'journal_id': jmap[m['journal']].id, 'date': m['date'], 'ref': m['ref'] or False,
            'invoice_line_ids': lines}
    if m['partner_id']:
        vals['partner_id'] = m['partner_id']
    if m['invoice_date']:
        vals['invoice_date'] = m['invoice_date']
    if m['due'] and m['state'] == 'posted':
        vals['invoice_date_due'] = m['due']
    mv = env['account.move'].create(vals)
    if m['state'] == 'posted':
        mv.name = m['name']
        mv.action_post()
        assert mv.name == m['name'], (mv.name, m['name'])
        assert abs(mv.amount_total - m['total']) < 0.005, ('total', m['name'], mv.amount_total, m['total'])
    new[m['name'] or 'draft-%s' % m['id']] = mv
for tx in TAX['15%'].values():
    tx.active = False  # history only: nobody can pick 15% for a new document

partner = lambda n: env['res.partner'].with_context(active_test=False).search([('name', '=', n)], limit=1)
for p in X['payments']:
    j = J.get(p['journal'])
    assert j, 'journal %s missing' % p['journal']
    meth = j.inbound_payment_method_line_ids if p['type'] == 'inbound' else j.outbound_payment_method_line_ids
    pay = env['account.payment'].create({'payment_type': p['type'], 'partner_type': p['partner_type'],
                                         'partner_id': partner(p['partner']).id, 'amount': p['amount'], 'date': p['date'],
                                         'journal_id': j.id, 'payment_method_line_id': meth[:1].id, 'memo': p['memo'] or False})
    if p['state'] == 'draft':
        continue
    if not p['move']:
        pay.outstanding_account_id = False  # the original was validated without a journal entry
    pay.name = p['name']
    pay.action_post()
    if p['state'] == 'paid' and pay.state != 'paid':
        pay.action_validate()
    assert pay.state == p['state'], ('payment state', p['name'], pay.state, p['state'])
    assert bool(pay.move_id) == bool(p['move']), ('payment move', p['name'])
    if pay.move_id:
        new[p['name']] = pay.move_id
for r in X['partials']:
    a, b = new[r['debit_move']], new[r['credit_move']]
    acct = (a.line_ids | b.line_ids).filtered(lambda l: l.account_id.account_type in ('asset_receivable', 'liability_payable')
                                              and not l.reconciled)
    before = sum(env['account.partial.reconcile'].search([]).mapped('amount'))
    acct.filtered(lambda l: l.move_id in (a | b)).reconcile()
    got = sum(env['account.partial.reconcile'].search([]).mapped('amount')) - before
    assert abs(got - r['amount']) < 0.005, ('partial', r, got)
for name in json.loads(os.environ.get('NC_EG_POS') or '[]'):
    if not env['pos.config'].search_count([('name', '=', name)]):
        cfg = env['pos.config'].create({'name': name})
        print('POS_CONFIG_RECREATED=%s methods=%s' % (cfg.name, cfg.payment_method_ids.mapped('name')))
# verification against the extract
bad = []
for m in X['moves']:
    if m['state'] != 'posted' or m['origin_payment']:
        continue
    mv = new[m['name']]
    for k, v in (('total', mv.amount_total), ('residual', mv.amount_residual), ('payment_state', mv.payment_state)):
        if (abs(v - m[k]) > 0.005) if isinstance(v, float) else v != m[k]:
            bad.append((m['name'], k, m[k], v))
env.cr.commit()
print('MAPPING=' + json.dumps(mapping))
print('REBUILT moves=%s payments=%s partials=%s mismatches=%s' % (env['account.move'].search_count([]),
      env['account.payment'].search_count([]), env['account.partial.reconcile'].search_count([]), json.dumps(bad, ensure_ascii=False)))
