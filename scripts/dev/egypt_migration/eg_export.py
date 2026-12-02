# Accounting exports (CSV + PDF) of an ARCHIVE copy. Run on a private restored copy; writes only to NC_OUT; rolls back.
import csv, os, html
from markupsafe import Markup
env = env  # noqa: F821
O = os.environ['NC_OUT']
cr = env.cr
CODE = "a.code_store->>(select id::text from res_company order by id limit 1)"
Q = {
    'chart_of_accounts': f"select {CODE} code, a.name->>'en_US' account, a.account_type, a.reconcile, a.active from account_account a order by 1",
    'trial_balance': f"select {CODE} code, a.name->>'en_US' account, a.account_type, round(sum(l.debit),2) debit, round(sum(l.credit),2) credit, round(sum(l.balance),2) balance from account_move_line l join account_account a on a.id=l.account_id where l.parent_state='posted' group by 1,2,3 order by 1",
    'general_ledger': f"select l.date, m.name entry, j.code journal, {CODE} account, a.name->>'en_US' account_name, p.name partner, l.name label, l.debit, l.credit, l.balance, cur.name currency, l.amount_currency, l.amount_residual residual, l.reconciled from account_move_line l join account_move m on m.id=l.move_id join account_journal j on j.id=m.journal_id join account_account a on a.id=l.account_id left join res_partner p on p.id=l.partner_id join res_currency cur on cur.id=l.currency_id where l.parent_state='posted' order by l.date, m.name, l.id",
    'partner_balances': "select p.name partner, a.account_type, round(sum(l.balance),2) balance, round(sum(l.amount_residual),2) open_amount, cur.name currency from account_move_line l join account_account a on a.id=l.account_id left join res_partner p on p.id=l.partner_id join res_currency cur on cur.id=l.company_currency_id where l.parent_state='posted' and a.account_type in ('asset_receivable','liability_payable') group by 1,2,5 order by 1,2",
    'open_items': "select m.name document, m.move_type, l.date, l.date_maturity due, p.name partner, a.account_type, l.balance, l.amount_residual open_amount, cur.name currency, l.amount_residual_currency open_in_currency from account_move_line l join account_move m on m.id=l.move_id join account_account a on a.id=l.account_id left join res_partner p on p.id=l.partner_id join res_currency cur on cur.id=l.currency_id where l.parent_state='posted' and a.account_type in ('asset_receivable','liability_payable') and not l.reconciled and l.amount_residual<>0 order by l.date",
    'invoices_and_bills': "select m.name, m.move_type, m.state, m.date, m.invoice_date, m.invoice_date_due due, p.name partner, cur.name currency, m.amount_untaxed, m.amount_tax, m.amount_total, m.amount_residual residual, m.payment_state, m.ref from account_move m left join res_partner p on p.id=m.partner_id join res_currency cur on cur.id=m.currency_id where m.move_type<>'entry' order by m.date, m.id",
    'invoice_lines': f"select m.name document, l.display_type, pt.name->>'en_US' product, l.name label, l.quantity, l.price_unit, l.discount, l.price_subtotal, l.price_total, {CODE} account, (select string_agg(t.name->>'en_US', ', ') from account_move_line_account_tax_rel r join account_tax t on t.id=r.account_tax_id where r.account_move_line_id=l.id) taxes from account_move_line l join account_move m on m.id=l.move_id join account_account a on a.id=l.account_id left join product_product pp on pp.id=l.product_id left join product_template pt on pt.id=pp.product_tmpl_id where m.move_type<>'entry' and l.display_type in ('product','tax','line_section','line_note') order by m.date, m.id, l.sequence, l.id",
    'payments': "select pay.name, pay.state, pay.payment_type, pay.partner_type, p.name partner, pay.amount, cur.name currency, pay.date, j.code journal, m.name entry, pay.memo from account_payment pay left join res_partner p on p.id=pay.partner_id join res_currency cur on cur.id=pay.currency_id join account_journal j on j.id=pay.journal_id left join account_move m on m.id=pay.move_id order by pay.date, pay.id",
    'reconciliations': "select r.id, dm.name debit_entry, cm.name credit_entry, r.amount, r.debit_amount_currency, r.credit_amount_currency, r.max_date, r.full_reconcile_id from account_partial_reconcile r join account_move_line dl on dl.id=r.debit_move_id join account_move dm on dm.id=dl.move_id join account_move_line cl on cl.id=r.credit_move_id join account_move cm on cm.id=cl.move_id order by r.id",
    'journals': "select code, type, name->>'en_US' journal, active from account_journal order by id",
    'taxes': "select name->>'en_US' tax, type_tax_use, amount_type, amount, active from account_tax order by id",
    'attachments_on_accounting': "select id, res_model, res_id, name, mimetype, file_size, checksum from ir_attachment where res_model in ('account.move','account.payment','account.bank.statement') order by id",
}
co = env.company
head = '<h2>%s — %s</h2><p>Company: %s · Currency: %s · Archive export 2026-12-03 (read-only source)</p>'
style = '<style>body{font-family:sans-serif;font-size:9px} table{border-collapse:collapse;width:100%} td,th{border:1px solid #999;padding:2px 4px} th{background:#eee}</style>'
for name, sql in Q.items():
    cr.execute(sql)
    cols = [c.name for c in cr.description]
    rows = cr.fetchall()
    with open(os.path.join(O, name + '.csv'), 'w', newline='', encoding='utf-8-sig') as f:
        w = csv.writer(f)
        w.writerow(cols)
        w.writerows(rows)
    body = style + head % (html.escape(cr.dbname), name.replace('_', ' ').title(), html.escape(co.name), co.currency_id.name)
    body += '<table><tr>' + ''.join('<th>%s</th>' % html.escape(c) for c in cols) + '</tr>'
    body += ''.join('<tr>' + ''.join('<td>%s</td>' % html.escape('' if v is None else str(v)) for v in r) + '</tr>' for r in rows) + '</table>'
    pdf = env['ir.actions.report']._run_wkhtmltopdf([Markup('<html><head><meta charset="utf-8"/></head><body>%s</body></html>' % body)], landscape=True)
    open(os.path.join(O, name + '.pdf'), 'wb').write(pdf)
    print('EXPORT %s rows=%s' % (name, len(rows)))
R = env['ir.actions.report']
docs = env['account.move'].search([('move_type', '!=', 'entry'), ('state', '=', 'posted')])
for label, ref, recs in (('documents_invoices_and_bills', 'account.account_invoices', docs),
                         ('documents_payments', 'account.action_report_payment_receipt',
                          env['account.payment'].search([('state', '!=', 'draft')]))):
    if recs:
        try:
            pdf, _t = R._render_qweb_pdf(ref, recs.ids)
            open(os.path.join(O, label + '.pdf'), 'wb').write(pdf)
            print('EXPORT %s docs=%s' % (label, len(recs)))
        except Exception as e:  # noqa: BLE001
            print('EXPORT_FAILED %s %s' % (label, str(e)[:200]))
env.cr.rollback()
