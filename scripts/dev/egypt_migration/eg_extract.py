# READ-ONLY: structured extract of every accounting document, payment and reconciliation (rolls back).
import json
out = {'moves': [], 'payments': [], 'partials': []}
for m in env['account.move'].search([], order='date, id'):  # noqa: F821
    out['moves'].append({
        'id': m.id, 'name': m.name, 'type': m.move_type, 'state': m.state, 'date': str(m.date),
        'invoice_date': str(m.invoice_date or ''), 'due': str(m.invoice_date_due or ''), 'ref': m.ref or '',
        'partner': m.partner_id.display_name, 'partner_id': m.partner_id.id, 'journal': m.journal_id.code,
        'currency': m.currency_id.name, 'total': m.amount_total, 'residual': m.amount_residual,
        'payment_state': m.payment_state, 'origin_payment': m.origin_payment_id.id or False,
        'lines': [{'id': l.id, 'type': l.display_type, 'account': l.account_id.code, 'acc_type': l.account_id.account_type,
                   'name': l.name, 'product': l.product_id.display_name or '', 'qty': l.quantity,
                   'price': l.price_unit, 'discount': l.discount, 'taxes': l.tax_ids.mapped('name'),
                   'tax_line': l.tax_line_id.name or '', 'debit': l.debit, 'credit': l.credit,
                   'amount_currency': l.amount_currency, 'line_currency': l.currency_id.name,
                   'partner': l.partner_id.display_name or ''} for l in m.line_ids],
    })
for p in env['account.payment'].search([], order='date, id'):  # noqa: F821
    out['payments'].append({'id': p.id, 'name': p.name, 'state': p.state, 'type': p.payment_type,
                            'partner_type': p.partner_type, 'partner': p.partner_id.display_name,
                            'amount': p.amount, 'currency': p.currency_id.name, 'date': str(p.date),
                            'journal': p.journal_id.code, 'method': p.payment_method_line_id.name,
                            'move': p.move_id.name, 'memo': p.memo or '',
                            'reconciled_invoices': p.reconciled_invoice_ids.mapped('name'),
                            'reconciled_bills': p.reconciled_bill_ids.mapped('name')})
for r in env['account.partial.reconcile'].search([]):  # noqa: F821
    out['partials'].append({'debit_move': r.debit_move_id.move_id.name, 'credit_move': r.credit_move_id.move_id.name,
                            'amount': r.amount})
print('EXTRACT=' + json.dumps(out, default=str, ensure_ascii=False))
env.cr.rollback()  # noqa: F821
