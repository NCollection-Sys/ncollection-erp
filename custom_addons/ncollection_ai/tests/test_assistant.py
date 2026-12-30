# -*- coding: utf-8 -*-
"""The assistant: whose rights its tools have, what is saved and when, what leaves the database.

The gateway is replaced by a script of replies, so each test states exactly what a model could ask for, including what
it must not get."""
import base64
import json
import re
from unittest.mock import patch

from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, new_test_user, tagged

_CHAT = 'odoo.addons.ncollection_ai.models.gateway_client.AiGatewayClient._chat'


@tagged('post_install', '-at_install')
class TestAssistant(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['ir.config_parameter'].sudo().set_param('ncollection_ai.enable_free_text_questions', 'True')
        cls.user = new_test_user(cls.env, login='ai_plain', groups='base.group_user,base.group_partner_manager')
        cls.reader = new_test_user(cls.env, login='ai_reader', groups='base.group_user')
        cls.partner = cls.env['res.partner'].create({'name': 'Al Barari Trading', 'email': 'pay@albarari.example',
                                                     'phone': '+971 50 123 4567'})

    def test_it_knows_the_screens_of_the_person_asking(self):
        tools = self.env['ncollection.ai.tools'].with_user(self.reader)
        apps = tools._run('find_screens', {})['result']
        mine = self.env['ir.ui.menu'].with_user(self.reader).load_menus(False)
        self.assertTrue(apps)
        self.assertEqual({row['menu'] for row in apps} - set(mine['root']['children']), set())
        self.assertGreater(len(tools._screens()), len(apps), 'the screens inside the applications too')
        first = next(m for m in tools._screens() if self.env['ir.ui.menu'].browse(m).action)
        self.assertIn('type', tools._run('open_screen', {'menu': first})['action'])
        word = tools._screens()[first][0].split(' > ')[-1].split()[0]
        self.assertIn(first, [row['menu'] for row in tools._run('find_screens', {'text': word})['result']])
        hidden = self.env.ref('base.menu_action_res_users').id
        self.assertNotIn(hidden, tools._screens())
        with self.assertRaises(UserError):
            tools._run('open_screen', {'menu': hidden})
        screen = tools._run('describe_screen', {'model': 'res.partner'})['result']
        self.assertTrue(screen['tabs'])
        with self.assertRaises(UserError):
            tools._run('describe_screen', {'model': 'ir.config_parameter'})

    def _ai(self, user=None):
        return self.env['ncollection.ai.assistant'].with_user(user or self.user)

    def _script(self, *replies):
        """Each reply: text, or a list of (tool, input). Returns what crossed the boundary."""
        sent, queue = [], list(replies)

        def chat(_self, system, messages, tools, max_tokens=4096, deep=False):
            sent.append({'system': system, 'messages': messages, 'tools': [t['name'] for t in tools]})
            reply = queue.pop(0)
            if callable(reply):
                reply = reply(sent[-1])
            content = [{'type': 'text', 'text': reply}] if isinstance(reply, str) else [
                {'type': 'tool_use', 'id': 'c%s_%s' % (len(sent), i), 'name': name, 'input': args}
                for i, (name, args) in enumerate(reply)]
            return {'content': content, 'stop_reason': 'end' if isinstance(reply, str) else 'tools',
                    'provider': 'anthropic', 'model': 'm'}

        patcher = patch(_CHAT, new=chat)
        patcher.start()
        self.addCleanup(patcher.stop)
        return sent

    def _talk(self, text, user=None, **kwargs):
        ai = self._ai(user)
        got = ai.ask(text=text, **kwargs)
        out, actions, more = [], [], True
        while more:
            step = ai.step(got['id'])
            out += step['messages']
            actions += step['actions']
            more = step['more']
        return got['id'], out, actions

    def _results(self, sent):
        return [b for m in sent[-1]['messages'] for b in m['content'] if b['type'] == 'tool_result']

    def test_what_was_already_sent_is_sent_again_unchanged(self):
        """A name first seen in a result must not renumber the company and the person in the instructions."""
        self.env['res.partner'].create([{'name': 'Zeta Client %s' % i} for i in range(3)])
        sent = self._script([('search_records', {'model': 'res.partner', 'fields': ['name'],
                                                 'domain': [['name', 'like', 'Zeta Client']]})], 'Three.')
        self._talk('who are they?')
        self.assertIn('PARTNER_', self._results(sent)[0]['content'])
        self.assertEqual(sent[1]['system'], sent[0]['system'])
        self.assertEqual(sent[1]['messages'][:1], sent[0]['messages'])

    # ------------------------------------------------------------ saving
    def test_nothing_is_saved_before_the_person_confirms(self):
        self._script([('create_record', {'model': 'res.partner', 'values': {'name': 'New Client'}})], 'Done.')
        _conv, out, _a = self._talk('add a client called New Client')
        card = out[0]['cards'][0]
        self.assertEqual((card['state'], card['kind'], card['lines'][0]['new']), ('pending', 'create', 'New Client'))
        self.assertFalse(self.env['res.partner'].search([('name', '=', 'New Client')]))
        got = self._ai().resolve(out[0]['id'], card['key'], True)
        partner = self.env['res.partner'].search([('name', '=', 'New Client')])
        self.assertEqual((len(partner), partner.create_uid, got['more']), (1, self.user, True))
        with self.assertRaises(UserError):      # a second click does not create a second one
            self._ai().resolve(out[0]['id'], card['key'], True)
        self.assertEqual(self.env['res.partner'].search_count([('name', '=', 'New Client')]), 1)

    def test_a_declined_card_saves_nothing_and_the_model_is_told(self):
        sent = self._script([('update_records', {'model': 'res.partner', 'ids': [self.partner.id],
                                                 'values': {'phone': '1'}})], 'Fine.')
        conv, out, _a = self._talk('change the phone')
        self.assertEqual(out[0]['cards'][0]['lines'][0]['old'], '+971 50 123 4567')
        self._ai().resolve(out[0]['id'], out[0]['cards'][0]['key'], False)
        self._ai().step(conv)
        self.assertIn('declined', self._results(sent)[0]['content'])
        self.assertEqual(self.partner.phone, '+971 50 123 4567')

    def test_writing_something_else_declines_the_card(self):
        self._script([('create_record', {'model': 'res.partner', 'values': {'name': 'Zed'}})], 'Ok.')
        conv, out, _a = self._talk('add Zed')
        self._talk('never mind', conversation_id=conv)
        with self.assertRaises(UserError):
            self._ai().resolve(out[0]['id'], out[0]['cards'][0]['key'], True)

    def test_a_record_changed_meanwhile_is_not_overwritten(self):
        self._script([('update_records', {'model': 'res.partner', 'ids': [self.partner.id],
                                          'values': {'phone': '1'}})])
        _conv, out, _a = self._talk('change the phone')
        self.env.cr.execute("UPDATE res_partner SET write_date = write_date + interval '1 minute' WHERE id = %s",
                            [self.partner.id])
        self.partner.invalidate_recordset()
        got = self._ai().resolve(out[0]['id'], out[0]['cards'][0]['key'], True)
        self.assertEqual(got['message']['cards'][0]['state'], 'failed')
        self.assertEqual(self.partner.phone, '+971 50 123 4567')

    def test_the_card_belongs_to_the_person(self):
        self._script([('create_record', {'model': 'res.partner', 'values': {'name': 'Zed'}})])
        conv, out, _a = self._talk('add Zed')
        other = self._ai(self.reader)
        for attempt in (lambda: other.resolve(out[0]['id'], out[0]['cards'][0]['key'], True),
                        lambda: other.open_conversation(conv), lambda: other.step(conv),
                        lambda: other.delete_conversation(conv), lambda: other.update_conversation(conv, name='x')):
            with self.assertRaises(UserError):
                attempt()
        self.assertFalse(self.env['ncollection.ai.conversation'].with_user(self.reader).search([('id', '=', conv)]))
        self.assertFalse(self.env['ncollection.ai.chat.message'].with_user(self.reader).search(
            [('conversation_id', '=', conv)]))

    def test_a_person_cannot_write_a_transcript_or_a_card(self):
        self._script([('create_record', {'model': 'res.partner', 'values': {'name': 'Zed'}})])
        _conv, out, _a = self._talk('add Zed')
        message = self.env['ncollection.ai.chat.message'].with_user(self.user).browse(out[0]['id'])
        with self.assertRaises(AccessError):
            message.write({'cards': {}})

    # ------------------------------------------------------------ rights
    def test_tools_have_the_rights_of_the_person(self):
        sent = self._script([('create_record', {'model': 'res.partner', 'values': {'name': 'Nope'}}),
                             ('search_records', {'model': 'ir.config_parameter', 'fields': ['key', 'value']}),
                             ('search_records', {'model': 'res.users.apikeys', 'fields': ['name']}),
                             ('update_records', {'model': 'res.users', 'ids': [2], 'values': {'login': 'x'}}),
                             ('delete_everything', {})], 'No.')
        _conv, out, _a = self._talk('try it', user=self.reader)
        self.assertEqual([r['is_error'] for r in self._results(sent)], [True] * 5)
        self.assertFalse(out[0]['cards'])

    def test_secret_fields_do_not_exist_for_it(self):
        tools = self.env['ncollection.ai.tools'].with_user(self.user)
        self.assertEqual(set(tools._readable(self.env['res.users'])), {'id', 'name', 'display_name', 'active'})
        for model, domain in (('res.partner', [['user_ids.password', '!=', False]]),
                              ('res.partner', [['signup_token', '!=', False]]),
                              ('res.partner', [['user_ids', 'any', [['login', '=', 'x']]]]),
                              ('res.partner', 'not a domain(')):
            with self.assertRaises(UserError):
                tools._tool_search_records(model, ['name'], domain=domain)
        with self.assertRaises(UserError):
            tools._tool_search_records('res.partner', ['name'], order='signup_token desc')

    def test_an_agent_gives_only_its_skills(self):
        agent = self.env['ncollection.ai.agent'].create({'name': 'Reader', 'skill_write': False,
                                                         'instructions': 'Speak like a pirate.'})
        sent = self._script([('create_record', {'model': 'res.partner', 'values': {'name': 'Zed'}})], 'No.')
        _conv, out, _a = self._talk('add Zed', agent_id=agent.id)
        self.assertNotIn('create_record', sent[0]['tools'])
        self.assertIn('pirate', sent[0]['system'])
        self.assertFalse(out[0]['cards'])

    def test_a_limited_agent_is_not_offered_to_others(self):
        agent = self.env['ncollection.ai.agent'].create({
            'name': 'Boss', 'group_ids': [(6, 0, self.env.ref('base.group_system').ids)]})
        self.assertNotIn(agent.id, [a['id'] for a in self._ai().get_state()['agents']])
        self._script('Hi.')
        conv, _out, _a = self._talk('hello', agent_id=agent.id)
        self.assertFalse(self.env['ncollection.ai.conversation'].browse(conv).agent_id)

    def test_switched_off_means_off(self):
        self.env['ir.config_parameter'].sudo().set_param('ncollection_ai.enable_free_text_questions', 'False')
        self.assertEqual(self._ai().get_state(), {'enabled': False})
        with self.assertRaises(AccessError):
            self._ai().ask(text='hello')
        accountant = new_test_user(self.env, login='ai_acct', groups='ncollection_core.group_role_accountant')
        with self.assertRaises(UserError):
            self._ai(accountant).ask(text='hello')
        sent = self._script('You are fine.')
        got = self._ai(accountant).ask(key='workspace_summary')
        self._ai(accountant).step(got['id'])
        self.assertFalse({'create_record', 'update_records', 'draft_email'} & set(sent[0]['tools']))

    def test_a_portal_user_has_no_assistant(self):
        portal = new_test_user(self.env, login='ai_portal', groups='base.group_portal')
        self.assertEqual(self._ai(portal).get_state(), {'enabled': False})
        with self.assertRaises(AccessError):
            self._ai(portal).ask(text='hello')

    # ------------------------------------------------------------ what leaves
    def test_names_leave_as_tokens_and_come_back(self):
        def find(got):
            token = re.search(r'PARTNER_\d+', json.dumps(got['messages'])).group()
            return [('search_records', {'model': 'res.partner', 'fields': ['name', 'email', 'phone'],
                                        'domain': [['name', '=', token]]})]
        sent = self._script(find, lambda got: 'Found ' + json.loads(
            self._results(sent)[0]['content'])['rows'][0]['partner_name'])
        _conv, out, _a = self._talk('who is Al Barari Trading?')
        crossed = json.dumps(sent, ensure_ascii=False)
        for secret in ('Al Barari', 'albarari.example', '123 4567', self.env.company.name):
            self.assertNotIn(secret, crossed)
        self.assertEqual(json.loads(self._results(sent)[0]['content'])['total'], 1)
        self.assertEqual(out[-1]['body'], 'Found Al Barari Trading')

    def test_a_password_is_refused_before_anything_is_stored(self):
        with self.assertRaises(UserError):
            self._ai().ask(text='the wifi password is p4ssW0rd2026')
        self.assertFalse(self.env['ncollection.ai.conversation'].search([('user_id', '=', self.user.id)]))

    def test_a_text_file_is_read_and_its_names_are_replaced(self):
        sent = self._script('Read.')
        data = base64.b64encode('Order from Al Barari Trading, 12 boxes'.encode()).decode()
        _conv, _out, _a = self._talk('what is this?', files=[{'name': 'order.txt', 'data': data}])
        crossed = json.dumps(sent)
        self.assertIn('12 boxes', crossed)
        self.assertNotIn('Al Barari', crossed)

    def test_the_sent_file_goes_to_the_new_record(self):
        self._script([('create_record', {'model': 'res.partner', 'values': {'name': 'Zed'}, 'attach_files': True})])
        _conv, out, _a = self._talk('add', files=[{'name': 'a.txt', 'data': base64.b64encode(b'hello').decode()}])
        self._ai().resolve(out[0]['id'], out[0]['cards'][0]['key'], True)
        partner = self.env['res.partner'].search([('name', '=', 'Zed')])
        self.assertEqual(self.env['ir.attachment'].search(
            [('res_model', '=', 'res.partner'), ('res_id', '=', partner.id)]).mapped('name'), ['a.txt'])

    # ------------------------------------------------------------ the loop
    def test_screens_are_opened_not_described(self):
        self._script([('open_view', {'model': 'res.partner', 'title': 'Clients', 'view': 'list',
                                     'domain': [['name', 'ilike', 'Barari']]})], 'Here they are.')
        _conv, out, actions = self._talk('show them')
        self.assertEqual((actions[0]['res_model'], actions[0]['domain']),
                         ('res.partner', [('name', 'ilike', 'Barari')]))
        self.assertTrue(out[0]['steps'][0]['ok'])

    def test_a_wrong_call_is_an_answer_not_a_crash(self):
        sent = self._script([('group_records', {'model': 'res.partner', 'groupby': ['name'],
                                                'aggregates': ['name:sum']}),
                             ('search_records', {'model': 'res.partner'}),
                             ('open_record', {'model': 'res.partner', 'id': 'abc'})], 'Sorry.')
        _conv, out, _a = self._talk('go')
        self.assertEqual([r['is_error'] for r in self._results(sent)], [True] * 3)
        self.assertEqual(out[-1]['body'], 'Sorry.')

    def test_the_loop_ends(self):
        call = [('find_models', {'text': 'contact'})]
        self._script(*[call] * 30)
        _conv, out, _a = self._talk('go on for ever')
        self.assertEqual(len(out), 13)
        self.assertIn('stopped', out[-1]['body'])

    def test_lines_and_exact_names(self):
        tools = self.env['ncollection.ai.tools'].with_user(self.user)
        got = tools._tool_create_record('res.partner', {
            'name': 'Group', 'child_ids': [{'name': 'A'}, {'name': 'B'}], 'country_id': 'United Arab Emirates'})
        partner = tools._apply(json.loads(json.dumps(got['proposal'])))
        self.assertEqual((partner.child_ids.mapped('name'), partner.country_id.code), (['A', 'B'], 'AE'))
        with self.assertRaises(UserError):
            tools._tool_create_record('res.partner', {'name': 'X', 'country_id': 'United'})

    def test_draft_and_note(self):
        self._script([('draft_email', {'model': 'res.partner', 'id': self.partner.id, 'subject': 'Hi',
                                       'body': '<script>x</script>'})], 'Draft open.')
        before = self.env['mail.message'].search_count([])
        _conv, out, actions = self._talk('write to them')
        self.assertIn('&lt;script&gt;', actions[0]['context']['default_body'])
        self.assertEqual(self.env['mail.message'].search_count([]), before)
        self._ai().log_note(out[-1]['id'], 'res.partner', self.partner.id)
        self.assertIn('Draft open.', self.partner.message_ids[0].body)

    def test_the_editor_uses_our_gateway(self):
        sent = self._script('نص')
        self.assertEqual(self._ai().write_text('Translate the text below to Arabic', 'Al Barari Trading owes 5'), 'نص')
        self.assertNotIn('Barari', json.dumps(sent))

    def test_agents_are_managed_by_administrators(self):
        with self.assertRaises(AccessError):
            self.env['ncollection.ai.agent'].with_user(self.user).create({'name': 'Mine'})
