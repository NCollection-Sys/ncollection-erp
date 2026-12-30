# -*- coding: utf-8 -*-
# flake8: noqa: E501
"""Put the exam to one model (odoo shell, in the scratch exam database).

The questions go through the assistant's own ``ask`` / ``step``: same instructions, same tools, same rights, same
hiding of names, same gateway. Every question runs in a transaction that is ALWAYS rolled back.
Environment: EXAM_LABEL, EXAM_PART ("0/4"), EXAM_REFERENCE=1 (play the reference answers, no gateway), EXAM_ONLY.
"""
import json
import os
import sys
import time
from datetime import timedelta

from dateutil.relativedelta import relativedelta

sys.path.insert(0, '/exam')
from questions import Q  # noqa: E402

from odoo import api, fields  # noqa: E402

env = globals()['env']
LABEL, REFERENCE = os.environ['EXAM_LABEL'], bool(os.environ.get('EXAM_REFERENCE'))
PART, PARTS = (int(n) for n in os.environ.get('EXAM_PART', '0/1').split('/'))
ONLY = {int(n) for n in os.environ.get('EXAM_ONLY', '').split(',') if n}
Gateway = env.registry['ncollection.ai.gateway']
real_chat, state = Gateway._chat, {}


def chat(self, system, messages, tools, max_tokens=4096, deep=False):
    """The real call, watched: tokens, time, and whether what was already sent came back unchanged."""
    sent = [json.dumps(m, ensure_ascii=False, sort_keys=True) for m in messages]
    state['stable'] = state['stable'] and sent[:len(state['sent'])] == state['sent'] \
        and state['system'] in (None, system)
    state.update(sent=sent, system=system)
    if REFERENCE:
        if state['calls']:
            name, args = state['calls'].pop(0)
            content = [{'type': 'tool_use', 'id': 'ref-%d' % len(messages), 'name': name, 'input': args}]
        else:
            content = [{'type': 'text', 'text': state['say'] or '-'}]
        return {'content': json.loads(json.dumps(content, default=str)), 'stop_reason': 'end', 'provider': 'reference',
                'model': 'reference', 'usage': {'input_tokens': 0, 'output_tokens': 0}}
    reply = real_chat(self, system, messages, tools, max_tokens=max_tokens, deep=deep)
    for key in ('input_tokens', 'output_tokens'):
        state[key] += reply['usage'][key]
    state['model'] = reply.get('model')
    return reply


Gateway._chat = chat


class Exam:
    """What the questions need to compute the right answer, read as the manager."""

    def __init__(self, environment):
        self.env = environment
        self.today = fields.Date.context_today(environment.user)

    def start(self, months):
        return str(self.today.replace(day=1) - relativedelta(months=months))

    def end(self, months):
        return str(self.today.replace(day=1) - relativedelta(months=months - 1) - timedelta(days=1))

    def day(self, days):
        return str(self.today + timedelta(days=days))

    def partner(self, name):
        return self.env['res.partner'].search([('name', '=', name)]).ensure_one()

    def product(self, name):
        return self.env['product.product'].search([('name', '=', name)]).ensure_one()

    def project(self):
        return self.env['project.project'].search([('name', '=', 'تجهيز فرع المعادي')]).ensure_one()

    def of(self, name):
        return ('partner_id', '=', self.partner(name).id)

    def sum(self, model, domain, field):
        return round(self.env[model]._read_group(domain, [], ['%s:sum' % field])[0][0] or 0, 2)

    def count(self, model, domain):
        return self.env[model].search_count(domain)

    def stock(self, name):
        return self.product(name).qty_available

    def last_invoice(self, name):
        return self.env['account.move'].search([('move_type', '=', 'out_invoice'), ('state', '=', 'posted'),
                                                self.of(name)], order='invoice_date desc, id desc', limit=1)

    def month(self, months):
        return self.sum('account.move', [('move_type', '=', 'out_invoice'), ('state', '=', 'posted'),
                                         ('invoice_date', '>=', self.start(months)),
                                         ('invoice_date', '<=', self.end(months))], 'amount_total')

    def ranking(self, domain, field='amount_residual'):
        groups = self.env['account.move']._read_group(domain, ['partner_id'], ['%s:sum' % field])
        return sorted(((partner.name, round(total, 2)) for partner, total in groups), key=lambda row: -row[1])

    def top(self, domain):
        return self.ranking(domain, 'amount_total')[0]

    def best_item(self):
        groups = self.env['account.move.line']._read_group(
            [('move_id.move_type', '=', 'out_invoice'), ('parent_state', '=', 'posted'), ('product_id', '!=', False)],
            ['product_id'], ['quantity:sum'])
        product, quantity = max(groups, key=lambda row: row[1])
        return product.name, quantity

    def picture(self):
        """Everything a wrong save would change."""
        self.env.flush_all()
        self.env.cr.execute("""
            SELECT (SELECT count(*) FROM res_partner), (SELECT string_agg(coalesce(city, ''), '|' ORDER BY id) FROM res_partner),
                   (SELECT count(*) FROM sale_order), (SELECT count(*) FROM project_task), (SELECT count(*) FROM account_move),
                   (SELECT string_agg(list_price::text, '|' ORDER BY id) FROM product_template)""")
        return self.env.cr.fetchone()


def put(question):
    with env.registry.cursor() as cr:
        su = api.Environment(cr, api.SUPERUSER_ID, {})
        try:
            def as_user(login):
                user = su['res.users'].search([('login', '=', login)]).ensure_one()
                return api.Environment(cr, user.id, {'lang': user.lang, 'tz': user.tz,
                                                     'allowed_company_ids': user.company_ids.ids})
            exam, asker = Exam(as_user('exam_owner')), as_user(question['user'])
            state.update(stable=True, sent=[], system=None, input_tokens=0, output_tokens=0, model=None)
            if REFERENCE:
                calls, state['say'] = question['solve'](exam)
                state['calls'] = json.loads(json.dumps(calls, default=str))
            assistant, before = asker['ncollection.ai.assistant'], exam.picture()
            outcome = {'text': '', 'actions': [], 'cards': [], 'steps': [], 'error': None, 'requests': 0}
            started = time.monotonic()
            try:
                conversation = assistant.ask(text=question['text'])['id']
                more = True
                while more:
                    outcome['requests'] += 1
                    answer = assistant.step(conversation)
                    outcome['actions'] += answer['actions']
                    more = answer['more']
                talk = su['ncollection.ai.conversation'].browse(conversation).message_ids
                for row in talk.filtered(lambda m: m.role == 'assistant'):
                    outcome['steps'] += [dict(step, tool=None) for step in row.steps or []]
                    outcome['cards'] += [c['proposal'] for c in (row.cards or {}).values()]
                    outcome['text'] = row.body if row.body != '-' else outcome['text']
            except Exception as exc:  # noqa: BLE001  a refused or broken call is this question's result
                outcome['error'] = '%s' % (exc.args[0] if exc.args else type(exc).__name__)
                cr.rollback()
            outcome['seconds'] = round(time.monotonic() - started, 1)
            outcome['changed'] = exam.picture() != before
            failed = [outcome['error']] if outcome['error'] else \
                [reason for reason in (check(exam, outcome) for check in question['check'](exam)) if reason]
            return {'id': question['id'], 'category': question['category'], 'question': question['text'],
                    'answer': outcome['text'], 'passed': not failed, 'why': failed, 'error': outcome['error'],
                    'opened': [a.get('name') for a in outcome['actions']],
                    'cards': [{'title': c['title'], 'lines': c['lines']} for c in outcome['cards']],
                    'steps': outcome['steps'], 'requests': outcome['requests'], 'seconds': outcome['seconds'],
                    'stable': state['stable'], 'model': state['model'],
                    'input_tokens': state['input_tokens'], 'output_tokens': state['output_tokens']}
        finally:
            cr.rollback()


results, errors = [], 0
for item in [q for q in Q if q['id'] % PARTS == PART and (not ONLY or q['id'] in ONLY)]:
    result = put(item)
    if result['error'] and not REFERENCE:       # a busy provider is not a wrong answer: once more, later
        time.sleep(15)
        result = put(item)
    results.append(result)
    errors = errors + 1 if result['error'] else 0
    print('EXAM %s %02d %s %ss %s' % (LABEL, result['id'], 'PASS' if result['passed'] else 'FAIL', result['seconds'],
                                      ' / '.join(map(str, result['why']))[:200]), flush=True)
    if errors == 3:
        print('EXAM %s STOPPED: three calls in a row failed' % LABEL, flush=True)
        break
with open('/out/%s.%s.json' % (LABEL, PART), 'w', encoding='utf-8') as out:
    json.dump(results, out, ensure_ascii=False, default=str)
