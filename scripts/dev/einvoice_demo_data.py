# Sample business data for a customer demonstration of UAE e-invoicing on the A-Cube SANDBOX. Run through `odoo shell`,
# after einvoice_sandbox_seed.py, on a workspace that carries the sandbox marker. Everything is synthetic.
# Idempotent. Creates DRAFT documents only: posting and sending is what the person being shown does (or the test run).
from datetime import date, timedelta

MARK = 'ncollection.einvoice.sandbox.fixture'
if not env['ir.config_parameter'].sudo().get_param(MARK):  # noqa: F821
    raise SystemExit('REFUSE: this database is not an e-invoicing sandbox workspace')
company = env['res.company'].search([], order='id', limit=1)  # noqa: F821
env = env(context=dict(env.context, allowed_company_ids=company.ids))  # noqa: F821
provider = env['ncollection.einvoice.provider'].search([('company_id', '=', company.id)], limit=1)
if provider._nc_environment() != 'acube:sandbox':
    raise SystemExit('REFUSE: the provider of this workspace is not on the sandbox')
other = env['res.partner'].search([('nc_tin', '!=', False), ('id', '!=', company.partner_id.id),
                                   ('commercial_partner_id', '!=', company.partner_id.id)], order='id', limit=1)
made = []


def one(model, domain, vals):
    record = env[model].search(domain, limit=1)
    if not record:
        record = env[model].create(vals)
        made.append('%s %s' % (model, record.display_name))
    return record


def tax(name, category=None):
    found = env['account.tax'].search([('company_id', '=', company.id), ('type_tax_use', '=', 'sale'),
                                       ('name', '=', name)], limit=1)
    if category:
        one('ncollection.einvoice.tax.map', [('company_id', '=', company.id), ('tax_id', '=', found.id)],
            {'company_id': company.id, 'tax_id': found.id, 'pint_category': category})
    return found


standard, zero = tax('5% DU', 'S'), tax('0%', 'Z')
goods = env['product.product'].search([('default_code', '=', 'SB-GOODS')], limit=1)
desk = one('product.product', [('default_code', '=', 'DEMO-DESK')], {
    'name': 'Office desk', 'default_code': 'DEMO-DESK', 'type': 'consu', 'list_price': 1000.0,
    'nc_item_type': 'G', 'nc_hs_code': goods.nc_hs_code, 'taxes_id': [(6, 0, standard.ids)]})
chair = one('product.product', [('default_code', '=', 'DEMO-CHAIR')], {
    'name': 'Office chair', 'default_code': 'DEMO-CHAIR', 'type': 'consu', 'list_price': 100.0,
    'nc_item_type': 'G', 'nc_hs_code': goods.nc_hs_code, 'taxes_id': [(6, 0, standard.ids)]})
export = one('product.product', [('default_code', '=', 'DEMO-ZERO')], {
    'name': 'Zero-rated goods', 'default_code': 'DEMO-ZERO', 'type': 'consu', 'list_price': 500.0,
    'nc_item_type': 'G', 'nc_hs_code': goods.nc_hs_code, 'taxes_id': [(6, 0, zero.ids)]})
env.ref('base.USD').active = True
one('res.currency.rate', [('currency_id', '=', env.ref('base.USD').id), ('company_id', '=', company.id)],
    {'currency_id': env.ref('base.USD').id, 'company_id': company.id, 'name': date.today().replace(day=1),
     'inverse_company_rate': 3.6725})
supplier = one('res.partner', [('ref', '=', 'DEMO-SUPPLIER')], {
    'name': 'Desert Rose Office Supplies LLC (sample)', 'ref': 'DEMO-SUPPLIER', 'company_type': 'company',
    'city': 'Dubai', 'country_id': env.ref('base.ae').id})
# scenario 7: everything is there except the emirate, which the official rules require
incomplete = one('res.partner', [('ref', '=', 'DEMO-INCOMPLETE')], {
    'name': other.name, 'ref': 'DEMO-INCOMPLETE', 'company_type': 'company', 'street': other.street,
    'city': other.city, 'country_id': other.country_id.id, 'nc_trn': other.nc_trn,
    'company_registry': other.company_registry, 'nc_legal_reg_type': other.nc_legal_reg_type,
    'nc_legal_reg_authority': other.nc_legal_reg_authority})
if incomplete.nc_tin != other.nc_tin and not incomplete.state_id:
    incomplete.nc_tin = other.nc_tin


def document(ref, partner, lines, move_type='out_invoice', currency=None, adjustments=()):
    move = env['account.move'].search([('ref', '=', ref), ('move_type', '=', move_type),
                                       ('company_id', '=', company.id)], limit=1)
    if move:
        return move
    move = env['account.move'].create({
        'move_type': move_type, 'partner_id': partner.id, 'ref': ref, 'invoice_date': date.today(),
        'invoice_date_due': date.today() + timedelta(days=30),
        'currency_id': (currency or company.currency_id).id,
        'invoice_line_ids': [(0, 0, dict({'product_id': product.id, 'quantity': qty, 'price_unit': price}, **more))
                             for product, qty, price, more in lines]})
    if adjustments and 'ncollection.invoice.adjustment' in env:
        for name, kind, value in adjustments:
            type_ = one('ncollection.invoice.adjustment.type', [('name', '=', name), ('company_id', '=', company.id)], {
                'name': name, 'kind': kind, 'value_mode': 'fixed', 'tax_mode': 'fixed', 'company_id': company.id,
                'account_id': move.invoice_line_ids[:1].account_id.id, 'tax_ids': [(6, 0, standard.ids)]})
            env['ncollection.invoice.adjustment'].create({'move_id': move.id, 'type_id': type_.id, 'value': value})
    made.append('draft %s' % ref)
    return move


vat = {'tax_ids': [(6, 0, standard.ids)]}
wanted = {}
wanted['DEMO-01'] = document('DEMO-01', other, [(desk, 1, 1000.0, vat)]), (1000.0, 50.0, 1050.0)
adjusted = 'ncollection.invoice.adjustment' in env
wanted['DEMO-02'] = document(
    'DEMO-02', other, [(chair, 10, 100.0, dict(vat, discount=10.0))],
    adjustments=[('Freight', 'charge', 50.0), ('Loyalty discount', 'discount', 20.0)]), (
    (930.0, 46.5, 976.5) if adjusted else (900.0, 45.0, 945.0))
wanted['DEMO-03'] = document('DEMO-03', other, [(export, 1, 500.0, {'tax_ids': [(6, 0, zero.ids)]})]), (500.0, 0.0, 500.0)
wanted['DEMO-05'] = document('DEMO-05', other, [(desk, 1, 1000.0, vat)], currency=env.ref('base.USD')), (
    1000.0, 50.0, 1050.0)
wanted['DEMO-07'] = document('DEMO-07', incomplete, [(chair, 2, 100.0, vat)]), (200.0, 10.0, 210.0)
wanted['DEMO-BILL'] = document('DEMO-BILL', supplier, [(chair, 4, 60.0, {})], move_type='in_invoice'), None
env.cr.commit()
print('DEMO made: %s' % ('; '.join(made) or 'nothing'))
bad = 0
for ref, (move, totals) in wanted.items():
    have = tuple(round(v, 2) for v in (move.amount_untaxed, move.amount_tax, move.amount_total))
    good = totals is None or have == totals
    bad += not good
    print('DEMO %s %s %s %s' % ('OK  ' if good else 'BAD ', ref, move.currency_id.name, have))
if bad:
    raise SystemExit('DEMO totals differ from the script')
