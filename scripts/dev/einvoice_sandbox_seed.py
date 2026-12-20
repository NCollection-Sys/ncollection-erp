# Master data of ONE A-Cube sandbox test tenant. Run by einvoice_sandbox_setup.sh through `odoo shell`, never directly.
# All identifiers are synthetic. No credential is read, written or printed here. Idempotent: a second run changes nothing.
import os

TIN, OTHER = os.environ['NC_SB_TIN'], os.environ['NC_SB_OTHER_TIN']
NAME, OTHER_NAME = os.environ['NC_SB_NAME'], os.environ['NC_SB_OTHER_NAME']
MARK = 'ncollection.einvoice.sandbox.fixture'
ICP = env['ir.config_parameter'].sudo()  # noqa: F821
if ICP.get_param(MARK) != os.environ['NC_SB_MARK']:
    raise SystemExit('REFUSE: this database is not an e-invoicing sandbox fixture')
changed = []


def put(record, vals, what):
    """Write only what differs, so that a second run proves itself a no-op."""
    diff = {}
    for key, want in vals.items():
        have = record[key]
        have = have.id if hasattr(have, '_name') else have
        if (have or False) != (want or False):
            diff[key] = want
    if diff:
        record.write(diff)
        changed.append('%s: %s' % (what, ', '.join(sorted(diff))))
    return record


def one(model, domain, vals, what):
    record = env[model].search(domain, limit=1)  # noqa: F821
    if record:
        return put(record, vals, what)
    changed.append('%s: created' % what)
    return env[model].create(vals)  # noqa: F821


company = env['res.company'].search([], order='id', limit=1)  # noqa: F821
ae = env.ref('base.ae')  # noqa: F821
if company.chart_template != 'ae':
    company._nc_apply_uae_localization()
    changed.append('company: UAE books')
dubai = env['res.country.state'].search([('country_id', '=', ae.id), ('code', '=', 'DU')], limit=1)  # noqa: F821
put(company, {'name': NAME}, 'company')


def identity(tin):
    # a TRN is the TIN plus five digits; the registration number is synthetic
    return {'street': 'Al Maktoum Road', 'city': 'Dubai', 'state_id': dubai.id, 'country_id': ae.id, 'nc_tin': tin,
            'nc_trn': tin + '00003', 'company_registry': '1' + tin + '0001', 'nc_legal_reg_type': 'TL',
            'nc_legal_reg_authority': 'Dubai Department of Economy'}


put(company.partner_id, identity(TIN), 'company identity')
# the other test company: customer of what we send, supplier of what we receive
one('res.partner', [('nc_tin', '=', OTHER), ('id', '!=', company.partner_id.id)],
    dict(identity(OTHER), name=OTHER_NAME, company_type='company'), 'other party')
Product = env['product.template']  # noqa: F821
one('product.template', [('default_code', '=', 'SB-GOODS')],
    {'name': 'Sandbox goods', 'default_code': 'SB-GOODS', 'list_price': 100.0, 'nc_item_type': 'G',
     'nc_hs_code': '88098432324', 'type': 'consu'}, 'goods product')
Tax = env['account.tax'].with_context(active_test=True)  # noqa: F821
for use in ('sale', 'purchase'):
    for tax in Tax.search([('company_id', '=', company.id), ('type_tax_use', '=', use), ('amount_type', '=', 'percent'),
                           ('name', '=', '5% DU' if use == 'sale' else company.account_purchase_tax_id.name)]):
        one('ncollection.einvoice.tax.map', [('company_id', '=', company.id), ('tax_id', '=', tax.id)],
            {'company_id': company.id, 'tax_id': tax.id, 'pint_category': 'S'}, '%s tax map' % use)
one('ncollection.einvoice.config', [('company_id', '=', company.id)],
    {'company_id': company.id, 'enabled': True, 'default_payment_means_code': '10'}, 'e-invoicing configuration')
one('ncollection.einvoice.provider', [('company_id', '=', company.id)],
    {'name': 'A-Cube sandbox', 'company_id': company.id, 'adapter': 'acube', 'nc_acube_environment': 'sandbox'},
    'provider')
# the licence names every installed module of ours: this is a test workspace with nothing withheld
modules = env['ir.module.module'].search([('state', '=', 'installed')]).mapped('name')  # noqa: F821
workspace = env['ncollection.workspace.config'].sudo().get_config()  # noqa: F821
if not workspace:
    workspace = env['ncollection.workspace.config'].sudo().create({})  # noqa: F821
put(workspace, {'allowed_module_names': ','.join(sorted(modules))}, 'licence')

Einvoice = env['ncollection.einvoice']  # noqa: F821
maps = env['ncollection.einvoice.tax.map'].search([('company_id', '=', company.id)])  # noqa: F821
checks = [
    ('UAE books', company.chart_template == 'ae' and company.currency_id.name == 'AED'),
    ('company TIN and TRN', company.partner_id.nc_tin == TIN and company.partner_id.nc_trn.startswith(TIN)),
    ('sale and purchase tax mapped', set(maps.tax_id.mapped('type_tax_use')) == {'sale', 'purchase'}),
    ('e-invoicing licensed and switched on', Einvoice._nc_switched_on(company)),
    ('provider on the SANDBOX', env['ncollection.einvoice.provider'].search(  # noqa: F821
        [('company_id', '=', company.id)])._nc_environment() == 'acube:sandbox'),
    ('production host blocked', os.environ.get('NC_ACUBE_ALLOW_PRODUCTION') != '1'),
    ('credential key on the server', bool(os.environ.get('NC_EINVOICE_SECRET_KEY'))),
    ('validator on the server', bool(os.environ.get('NC_EINVOICE_VALIDATOR_URL'))),
]
env.cr.commit()  # noqa: F821
print('SB changed: %s' % ('; '.join(changed) or 'nothing'))
for what, good in checks:
    print('SB %s %s' % ('OK  ' if good else 'TODO', what))
print('SB TODO A-Cube login: e-mail, password and webhook token are typed by the operator in "Set a credential"')
