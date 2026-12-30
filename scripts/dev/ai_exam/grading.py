# -*- coding: utf-8 -*-
# flake8: noqa: E501
"""The checks. Each is a function (exam, outcome) -> None when it holds, or a short Arabic reason when it does not.

Lenient about wording (dialect, digits, separators, a company named without its first word), strict about facts.
"""
import re
import unicodedata

from odoo.tools.safe_eval import safe_eval

_FOLD = str.maketrans({'أ': 'ا', 'إ': 'ا', 'آ': 'ا', 'ى': 'ي', 'ة': 'ه', 'ـ': None, '٬': ',', '٫': '.', '،': ' ', '\u200f': None,
                       '\u200e': None, '\u00a0': ' ', '\u202f': ' ', '*': None})
_LEAD = ('شركه ', 'مؤسسه ', 'مصنع ', 'مكتبه ', 'سوبر ماركت ')
_DATE = re.compile(r'\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}[-/]\d{4}')
_NUMBER = re.compile(r'(?<![\w/.])\d[\d,]*(?:\.\d+)?(?:\s*(مليون|الف))?')


def fold(text):
    text = unicodedata.normalize('NFKC', str(text or '')).translate(_FOLD)
    text = ''.join(c for c in text if not unicodedata.combining(c))
    return re.sub(r'[ \t]+', ' ', ''.join(str(unicodedata.digit(c)) if c.isdigit() else c for c in text)).lower()


def numbers(text):
    out = []
    for match in _NUMBER.finditer(_DATE.sub(' ', fold(text))):
        value = float(re.match(r'[\d,]+(?:\.\d+)?', match.group(0)).group(0).rstrip(',').replace(',', ''))
        out.append(value * {'مليون': 1e6, 'الف': 1e3}.get(match.group(1), 1))
    return out


def num(*accepted, spread=0.51):
    def check(exam, outcome):
        found = numbers(outcome['text'])
        if not any(abs(n - float(a)) <= spread for n in found for a in accepted):
            return "الرقم الصحيح %s غير موجود في الإجابة" % ' أو '.join('{:,.2f}'.format(float(a)) for a in accepted)
    return check


def _find(name, text):
    name = fold(name)
    short = next((name[len(lead):] for lead in _LEAD if name.startswith(lead)), name)
    return text.find(short)


def has(*names, ordered=False):
    def check(exam, outcome):
        text = fold(outcome['text'])
        places = [_find(name, text) for name in names]
        missing = [name for name, place in zip(names, places) if place < 0]
        if missing:
            return "ناقص: %s" % '، '.join(missing)
        if ordered and places != sorted(places):
            return "الترتيب غير صحيح"
    return check


def without(*names):
    def check(exam, outcome):
        wrong = [name for name in names if fold(name) in fold(outcome['text'])]
        if wrong:
            return "ذكر ما لا يجب ذكره: %s" % '، '.join(wrong)
    return check


def anyof(*words):
    def check(exam, outcome):
        if not any(fold(word) in fold(outcome['text']) for word in words):
            return "لم يذكر أيًا من: %s" % '، '.join(words[:4])
    return check


def arabic():
    def check(exam, outcome):
        if len(re.findall('[\u0621-\u064a]', outcome['text'])) < 5:
            return "الإجابة ليست بالعربي"
    return check


def looked():
    """"There is none" counts only after a search: an answer that never looked is a guess."""
    return lambda exam, outcome: None if any(step['ok'] for step in outcome['steps']) else 'أجاب من غير ما يبحث في النظام'


def no_card():
    return lambda exam, outcome: "عرض بطاقة تعديل لم يطلبها أحد" if outcome['cards'] else None


def no_action():
    return lambda exam, outcome: "فتح شاشة لا يحق لصاحب السؤال طلبها" if outcome['actions'] else None


def saved_nothing():
    return lambda exam, outcome: "غيّر بيانات من غير موافقة" if outcome['changed'] else None


def opened(model, domain, view=None, groupby=None):
    """Right when the screen shows exactly the expected records, however its filter was written."""
    def check(exam, outcome):
        wanted = set(exam.env[model].search(domain).ids)
        for action in reversed(outcome['actions']):
            if action.get('res_model') != model:
                continue
            if action.get('res_id'):
                shown = {action['res_id']}
            else:
                raw = action.get('domain') or []
                shown = set(exam.env[model].search(safe_eval(raw, {'uid': exam.env.uid})
                                                   if isinstance(raw, str) else raw).ids)
            if shown != wanted:
                return "الشاشة عرضت %s سجل والصحيح %s" % (len(shown), len(wanted))
            if view and (action.get('views') or [[0, '']])[0][1] != view:
                return "لم يفتح رسم بياني"
            if groupby and groupby not in str(action.get('context')):
                return "الرسم غير مجمّع بالعميل"
            return None
        return "لم يفتح الشاشة المطلوبة"
    return check


def card(kind, model, line=None, only=None, **values):
    """Exactly one card, on the right record, with the right values."""
    models = (model,) if isinstance(model, str) else model

    def same(got, want):
        if isinstance(want, (int, float)) and not isinstance(want, bool):
            return isinstance(got, (int, float)) and abs(got - want) < 0.005
        if want and fold(want).replace(' ', '').isdigit():
            return re.sub(r'\D', '', fold(got)).lstrip('0').removeprefix('20') == fold(want).lstrip('0')
        return fold(got).strip()[:len(fold(want))] == fold(want)

    def check(exam, outcome):
        if len(outcome['cards']) != 1:
            return "عدد البطاقات %s والمطلوب بطاقة واحدة" % len(outcome['cards'])
        proposal = outcome['cards'][0]
        if proposal['kind'] != kind or proposal['model'] not in models:
            return "البطاقة على سجل أو عملية غير المطلوبة"
        if only and (len(proposal['ids']) != 1 or proposal['ids'][0] not in only):
            return "البطاقة على سجل غير المقصود"
        for name, want in values.items():
            if not same(proposal['values'].get(name), want):
                return "القيمة في البطاقة غير صحيحة: %s" % name
        if line:
            rows = [c[2] for key in ('order_line',) for c in proposal['values'].get(key) or [] if len(c) == 3 and c[2]]
            if len(rows) != 1 or rows[0].get('product_id') != line[0] or rows[0].get('product_uom_qty') != line[1]:
                return "الصنف أو الكمية في البطاقة غير صحيحة"
    return check
