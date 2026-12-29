# -*- coding: utf-8 -*-
from odoo.tests import TransactionCase, new_test_user


class WhatsappCase(TransactionCase):
    """A test account, an administrator, a seller, a customer and one approved template. Nothing reaches a network:
    a test account answers itself, and Odoo refuses outside requests during tests."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['ncollection.workspace.config'].search([]).unlink()      # no plan: nothing is locked
        cls.env.registry.clear_cache()
        cls.boss = new_test_user(cls.env, 'wa_boss', groups='base.group_user,ncollection_whatsapp.group_admin,'
                                                            'base.group_partner_manager', name='Boss')
        cls.seller = new_test_user(cls.env, 'wa_seller', groups='base.group_user,base.group_partner_manager',
                                   name='Seller')
        cls.other = new_test_user(cls.env, 'wa_other', groups='base.group_user', name='Other')
        cls.Message = cls.env['ncollection.whatsapp.message']
        cls.Channel = cls.env['discuss.channel']
        cls.account = cls.env['ncollection.whatsapp.account'].create({
            'name': 'Test', 'mode': 'test', 'notify_user_ids': [(6, 0, cls.boss.ids)]})
        cls.account.action_test_connection()
        cls.customer = cls.env['res.partner'].create({
            'name': 'Sara', 'phone': '050 123 4567', 'country_id': cls.env.ref('base.ae').id})
        cls.number = '+971501234567'
        cls.template = cls.make_template()

    @classmethod
    def make_template(cls, submit=True, **values):
        template = cls.env['ncollection.whatsapp.template'].create({
            'name': 'Hello', 'account_id': cls.account.id, 'model_id': cls.env['ir.model']._get_id('res.partner'),
            'body': 'Hello {{1}}, {{2}}', **values})
        first = template.variable_ids.filtered(lambda v: v.name == '1')
        first.write({'field_type': 'field', 'field_name': 'name'})
        if submit:
            template.action_submit()
        return template

    def compose(self, records, user=None, **values):
        return self.env['ncollection.whatsapp.composer'].with_user(user or self.seller).with_context(
            active_model=records._name, active_ids=records.ids).create({
                'template_id': self.template.id, 'free_1': 'your order is ready', **values})

    def send(self, records=None, **values):
        last = self.Message.search([], limit=1).id or 0
        self.compose(records or self.customer, **values).action_send()
        messages = self.Message.search([('id', '>', last)])
        messages._nc_send()
        return messages

    def receive(self, text='Hi', number=None, uid='in1', account=None, **extra):
        """A customer's message, as Meta writes it."""
        digits = (number or self.number).lstrip('+')
        account = account or self.account
        account._nc_receive_change(account, 'messages', {
            'contacts': [{'wa_id': digits, 'profile': {'name': 'Sara W'}}],
            'messages': [{'from': digits, 'id': uid, 'type': 'text', 'text': {'body': text}, **extra}]})
        return self.Channel.search([('nc_wa_account_id', '=', account.id),
                                    ('nc_wa_number', '=', number or self.number)])

    def status(self, uid, status, **extra):
        self.account._nc_receive_change(self.account, 'messages', {
            'statuses': [{'id': uid, 'status': status, **extra}]})
