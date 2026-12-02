# Captures the configuration a chart replacement would delete (invoice charge types + the accounts they use), then
# removes the charge types so Odoo can delete the old chart. Prints CAPTURE=<json>. Guard: NC_EG_CLEAR_CONFIRM=<db>.
import json, os
env = env  # noqa: F821
assert os.environ.get('NC_EG_CLEAR_CONFIRM') == env.cr.dbname, 'REFUSED'
assert not env['account.move'].search_count([]), 'REFUSED: clear the accounting first'
T = env['ncollection.invoice.adjustment.type'].with_context(active_test=False).search([])
F = ['sequence', 'kind', 'value_mode', 'default_value', 'basis', 'applies_to', 'auto_add', 'tax_mode', 'active']
cap = []
for t in T:
    a = t.account_id
    cap.append({'name_en': t.with_context(lang='en_US').name, 'name_ar': t.with_context(lang='ar_001').name,
                'vals': {f: t[f] for f in F},
                'account': {'code': a.code, 'name': a.with_context(lang='en_US').name, 'type': a.account_type,
                            'custom': not a.get_external_id().get(a.id)},
                'taxes': [{'use': x.type_tax_use, 'amount': x.amount, 'amount_type': x.amount_type} for x in t.tax_ids]})
T.unlink()
env.cr.commit()
print('CAPTURE=' + json.dumps(cap, ensure_ascii=False))
