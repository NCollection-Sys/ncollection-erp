import io
import json
import unicodedata

import PyPDF2

Move = env['account.move']  # noqa: F821
Setting = env['ncollection.move.print.setting']  # noqa: F821
company = env.company  # noqa: F821
out = {}
docs = {}
for move_type in ('out_invoice', 'in_invoice'):
    docs[move_type] = Move.search([('move_type', '=', move_type), ('state', '=', 'posted')], limit=1)
for src, dst in (('out_invoice', 'out_refund'), ('in_invoice', 'in_refund')):
    rev = docs[src]._reverse_moves([{'ref': 'test reversal', 'invoice_date': docs[src].invoice_date, 'date': docs[src].date}])
    rev.action_post()
    docs[dst] = rev
layouts = env['ir.ui.view'].search([('key', 'in', [  # noqa: F821
    'web.external_layout_standard', 'web.external_layout_bold', 'web.external_layout_boxed',
    'web.external_layout_striped', 'web.external_layout_bubble', 'web.external_layout_wave',
    'web.external_layout_folder', 'ncollection_branding.external_layout_nc'])])
CHECK_EN = ['Invoice Date', 'Due Date', 'Quantity', 'Unit Price', 'Total']
CHECK_AR = ['تاريخ', 'الكمية', 'سعر الوحدة', 'الإجمالي']


_last = [b'']


def pdf_text(move):
    action = move.action_print_pdf()
    report = env['ir.actions.report']._get_report(action.get('report_name') or 'account.report_invoice')  # noqa: F821
    pdf, _kind = report.with_context(**(action.get('context') or {}))._render_qweb_pdf(report.report_name, move.ids)
    _last[0] = pdf
    reader = PyPDF2.PdfReader(io.BytesIO(pdf))
    text = ' '.join(page.extract_text() or '' for page in reader.pages)
    return unicodedata.normalize('NFKC', text), len(pdf)


for layout in layouts:
    company.external_report_layout_id = layout
    for move_type, move in docs.items():
        if not move:
            out['%s|%s' % (layout.key, move_type)] = 'no posted document'
            continue
        setting = Setting.search([('move_id', '=', move.id)]) or Setting.create({'move_id': move.id})
        for mode, lang in (('single', 'ar_001'), ('bilingual', 'en_US'), ('single', 'en_US')):
            setting.write({'language_mode': mode, 'print_lang': lang})
            try:
                text, size = pdf_text(move)
            except Exception as exc:  # noqa: BLE001
                out['%s|%s|%s-%s' % (layout.key.split('.')[-1], move_type, mode, lang)] = 'ERROR %r' % exc
                continue
            en = sum(w in text for w in CHECK_EN)
            arc = sum(1 for ch in text if '؀' <= ch <= 'ۿ')
            if layout.key.endswith(('standard', 'external_layout_nc')):
                open('/mnt/extra-addons/.pdf_%s_%s_%s_%s.pdf' % (layout.key.split('_')[-1], move_type, mode, lang), 'wb').write(_last[0])
            ar = sum(w in text for w in CHECK_AR)
            out['%s|%s|%s-%s' % (layout.key.split('.')[-1], move_type, mode, lang)] = 'pdf=%dB en=%d/5 arabic_chars=%d' % (size, en, arc)
print('PDF=' + json.dumps(out, ensure_ascii=False))
env.cr.rollback()  # noqa: F821
