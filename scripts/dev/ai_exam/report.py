# -*- coding: utf-8 -*-
# flake8: noqa: E501
"""One page to compare the models: python report.py <folder of results> <page.html>."""
import glob
import html
import json
import os
import sys
from collections import defaultdict

# USD per million tokens (input, output), read from the providers' price pages on 2026-12-30.
PRICES = {'claude-haiku-5-5': (0.10, 0.50), 'claude-sonnet-5-6': (2, 10), 'claude-opus-5-6': (4, 20),
          'gpt-6-luna': (0.10, 0.50), 'gpt-6.1-terra': (1, 5), 'gpt-6.2-sol': (2, 10)}
STYLE = """
body{font:16px/1.7 'Segoe UI',Tahoma,sans-serif;margin:0;background:#f5f6f8;color:#1c2430}main{max-width:1100px;margin:auto;padding:24px 16px}
h1{font-size:26px;margin:0 0 4px}h2{font-size:19px;margin:32px 0 10px}.box{background:#fff;border-radius:12px;padding:16px;margin:10px 0;overflow-x:auto}
table{border-collapse:collapse;width:100%}th,td{padding:8px 10px;text-align:start;border-bottom:1px solid #e6e9ee;vertical-align:top}
.ok{color:#0b6b3a;font-weight:600}.no{color:#a32020;font-weight:600}.soft{color:#5b6675;font-size:14px}.answer{white-space:pre-wrap;overflow-wrap:anywhere}
h3,th{text-align:right}summary{cursor:pointer;font-weight:600}
"""


def load(folder):
    models = defaultdict(list)
    for path in sorted(glob.glob(os.path.join(folder, '*.json'))):
        label = os.path.basename(path).rsplit('.', 2)[0]
        with open(path, encoding='utf-8') as source:
            models[label] += json.load(source)
    return {label: sorted(rows, key=lambda r: r['id']) for label, rows in models.items() if rows}


def cost(label, rows):
    if label not in PRICES:
        return None
    price = PRICES[label]
    return sum(r['input_tokens'] * price[0] + r['output_tokens'] * price[1] for r in rows) / 1e6


def page(models):
    e, labels = html.escape, list(models)
    out = ['<!DOCTYPE html><html lang="ar" dir="rtl"><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
           '<title>امتحان المساعد الذكي</title><style>%s</style><main><h1>امتحان المساعد الذكي</h1>'
           '<p class="soft">أسئلة على شركة تجريبية. التصحيح آلي ويقارن بالأرقام الفعلية في النظام، فراجع الإجابات بنفسك قبل القرار.'
           '</p><div class="box"><table><tr><th>النموذج</th><th>صح</th><th>متوسط الوقت</th><th>أبطأ إجابة</th>'
           '<th>تكلفة الامتحان</th><th>كل 1000 سؤال</th></tr>' % STYLE]
    for label, rows in models.items():
        total, passed = cost(label, rows), sum(r['passed'] for r in rows)
        times = [r['seconds'] for r in rows]
        out.append('<tr><td dir="ltr">%s</td><td><b>%s من %s</b></td><td>%.1f ثانية</td><td>%.1f ثانية</td><td>%s</td><td>%s</td></tr>'
                   % (e(label), passed, len(rows), sum(times) / len(times), max(times),
                      '-' if total is None else '%.3f$' % total,
                      '-' if total is None else '%.2f$' % (total / len(rows) * 1000)))
    out.append('</table></div><h2>النتيجة حسب نوع السؤال</h2><div class="box"><table><tr><th>النوع</th>%s</tr>'
               % ''.join('<th dir="ltr">%s</th>' % e(label) for label in labels))
    categories = list(dict.fromkeys(r['category'] for rows in models.values() for r in rows))
    for category in categories:
        out.append('<tr><td>%s</td>' % e(category))
        for rows in models.values():
            mine = [r['passed'] for r in rows if r['category'] == category]
            out.append('<td>%s من %s</td>' % (sum(mine), len(mine)))
        out.append('</tr>')
    out.append('</table></div><h2>الأسئلة والإجابات</h2>')
    by_id = {label: {r['id']: r for r in rows} for label, rows in models.items()}
    for number in sorted({r['id'] for rows in models.values() for r in rows}):
        answers = [(label, by_id[label][number]) for label in labels if number in by_id[label]]
        marks = ' · '.join('<span class="%s">%s %s</span>' % (
            'ok' if r['passed'] else 'no', e(label), 'صح' if r['passed'] else 'غلط') for label, r in answers)
        out.append('<details class="box"><summary>%s. %s</summary><p>%s</p>' % (number, e(answers[0][1]['question']), marks))
        for label, r in answers:
            extra = ['فتح: %s' % name for name in r['opened'] if name]
            extra += ['بطاقة %s: %s' % (c['title'], '، '.join('%s = %s' % (li['label'], li['new']) for li in c['lines']))
                      for c in r['cards']]
            out.append('<h3 dir="ltr">%s</h3><div class="answer">%s</div><p class="soft">%s</p>' % (
                e(label), e(r['answer'] or r['error'] or '(من غير نص)'),
                '<br>'.join(e(str(x)) for x in extra + ['السبب: %s' % why for why in r['why']]
                            + ['%s ثانية، %s طلب' % (r['seconds'], r['requests'])])))
        out.append('</details>')
    return ''.join(out) + '</main></html>'


if __name__ == '__main__':
    results = load(sys.argv[1])
    with open(sys.argv[2], 'w', encoding='utf-8') as target:
        target.write(page(results))
    for name, answered in results.items():
        spent = cost(name, answered)
        print('%-20s %2d/%2d%s' % (name, sum(r['passed'] for r in answered), len(answered),
                                   '' if spent is None else '  $%.3f' % spent))
