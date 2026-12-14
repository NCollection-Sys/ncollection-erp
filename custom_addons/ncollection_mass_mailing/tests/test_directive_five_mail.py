# -*- coding: utf-8 -*-
"""Directive five: R04 inline owner, R05 dashboard (five rows, saved filters), R06 campaign template in the individual
composer, R07 one template library, R08 every column in the column menu, R09 campaign activity per recipient."""
from lxml import etree

from odoo import fields
from odoo.tests import Form, TransactionCase, tagged


@tagged('post_install', '-at_install', 'nc_directive_five_mail')
class TestDirectiveFiveMail(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.mlist = cls.env['mailing.list'].create({'name': 'D5 list'})
        cls.Contact = cls.env['mailing.contact']

    # R04 ----------------------------------------------------------------
    def test_r04_lists_are_multi_editable_with_internal_owner_only(self):
        for model, field in (('res.partner', 'user_id'), ('mailing.contact', 'nc_owner_id')):
            arch = etree.fromstring(self.env[model].get_view(view_type='list')['arch'])
            self.assertEqual(arch.get('multi_edit'), '1', model)
            node = arch.xpath("//field[@name='%s']" % field)
            self.assertTrue(node, model)
            self.assertIn("share", node[0].get('domain') or str(self.env[model]._fields[field].domain), model)
            self.assertIn('Account Owner', (node[0].get('string') or self.env[model]._fields[field].string))

    # R05 ----------------------------------------------------------------
    def test_r05_five_rows_and_filters_remembered_per_user(self):
        Dash = self.env['ncollection.marketing.dashboard']
        partner = self.env['res.partner'].create({'name': 'D5 sender', 'email': 's@example.com'})
        for i in range(8):
            self.env['mail.message'].create({
                'message_type': 'email', 'model': 'res.partner', 'res_id': partner.id, 'subject': 'in %s' % i,
                'incoming_email_to': 'sales@example.com', 'email_from': 's@example.com', 'body': 'x'})
        res = Dash.nc_inbox_feed({'kind': 'new', 'date_from': '2020-01-01'})
        self.assertLessEqual(len(res['rows']), 5)
        self.assertEqual(res['filters']['kind'], 'new')
        again = Dash.nc_inbox_feed(None)      # a later visit / refresh
        self.assertEqual(again['filters']['kind'], 'new')
        self.assertEqual(again['filters']['date_from'], '2020-01-01')
        other = self.env['res.users'].create({'name': 'D5 other', 'login': 'd5_other_mail', 'group_ids': [
            (6, 0, [self.env.ref('base.group_user').id, self.env.ref('mass_mailing.group_mass_mailing_user').id])]})
        self.assertEqual(Dash.with_user(other).nc_inbox_feed(None)['filters']['kind'], '', "independent per user")
        bad = Dash.nc_inbox_feed({'kind': 'drop table', 'date_from': 'nonsense'})
        self.assertEqual((bad['filters']['kind'], bad['filters']['date_from']), ('', ''))

    # R06 / R07 ------------------------------------------------------------
    def test_r06_campaign_template_fills_the_individual_composer(self):
        model = self.env['ir.model']._get('mailing.contact')
        template = self.env['mailing.mailing'].create({
            'subject': 'Hello {{ object.name }}', 'favorite': True, 'mailing_type': 'mail',
            'mailing_model_id': model.id, 'body_html': '<p>Dear <t t-out="object.name"/>, مرحبا</p>'})
        contact = self.Contact.create({'name': 'Sara', 'email': 'sara@example.com', 'list_ids': [(4, self.mlist.id)]})
        action = contact.action_nc_send_email()
        composer = Form(self.env['mail.compose.message'].with_context(action['context']))
        composer.nc_mailing_template_id = template
        self.assertEqual(composer.subject, 'Hello Sara')
        self.assertIn('Dear Sara', composer.body)
        self.assertIn('مرحبا', composer.body)
        composer.body = '<p>edited</p>'
        self.assertIn('edited', composer.body)

    def test_r07_manage_templates_is_the_favourite_library(self):
        action = self.env.ref('ncollection_mass_mailing.action_nc_manage_templates')
        self.assertEqual(action.res_model, 'mailing.mailing')
        self.assertIn('favorite', action.domain)
        self.assertIn('favorite', self.env['mail.compose.message']._fields['nc_mailing_template_id'].domain)

    # R08 ----------------------------------------------------------------
    def test_r08_every_mailing_contact_column_is_in_the_column_menu(self):
        arch = etree.fromstring(self.Contact.get_view(view_type='list')['arch'])
        missing = [f.get('name') for f in arch.iter('field')
                   if f.get('column_invisible') in (None, '0', 'False') and not f.get('optional')
                   and f.get('invisible') not in ('1', 'True')]
        self.assertFalse(missing, "columns that cannot be switched in the column menu: %s" % missing)

    # R09 ----------------------------------------------------------------
    def _campaign(self, contacts):
        mailing = self.env['mailing.mailing'].create({
            'subject': 'D5 campaign', 'body_html': '<p>Hi</p>', 'mailing_type': 'mail',
            'mailing_model_id': self.env['ir.model']._get('mailing.list').id,
            'contact_list_ids': [(6, 0, self.mlist.ids)]})
        Trace = self.env['mailing.trace']
        traces = Trace.create([{'mass_mailing_id': mailing.id, 'model': 'mailing.contact', 'res_id': c.id,
                                'email': c.email, 'trace_status': 'outgoing'} for c in contacts])
        return mailing, traces

    def test_r09_500_recipients_each_get_one_history_entry_and_last_activity(self):
        contacts = self.Contact.create([{'name': 'R%03d' % i, 'email': 'r%03d@example.com' % i,
                                         'list_ids': [(4, self.mlist.id)]} for i in range(500)])
        mailing, traces = self._campaign(contacts)
        skipped = traces[-10:]
        skipped.write({'trace_status': 'cancel'})            # unsubscribed / skipped: never a recipient
        sent = traces - skipped
        when = fields.Datetime.now()
        sent.write({'trace_status': 'sent', 'sent_datetime': when})
        Trace = self.env['mailing.trace']
        created = Trace._cron_nc_record_activity()
        self.assertEqual(created, 490)
        self.assertEqual(Trace._cron_nc_record_activity(), 0, "a retry records nothing twice")
        sent.write({'nc_activity_pending': True})
        self.assertEqual(Trace._cron_nc_record_activity(), 0, "idempotent even when re-queued")
        Message = self.env['mail.message']
        self.assertEqual(Message.search_count([('nc_trace_id', 'in', sent.ids), ('nc_trace_event', '=', 'sent')]), 490)
        self.assertFalse(Message.search_count([('nc_trace_id', 'in', skipped.ids)]))
        first = contacts[0]
        first.invalidate_recordset()
        self.assertEqual(first.nc_last_activity_type, 'campaign_sent')
        self.assertIn('D5 campaign', first.nc_last_activity_summary)
        msg = Message.search([('nc_trace_id', '=', sent[0].id)])
        self.assertIn('D5 campaign', str(msg.body))
        self.assertFalse(msg.notification_ids, "recording the activity notifies nobody")
        self.assertFalse(self.env['mail.mail'].search_count([('mail_message_id', '=', msg.id)]))
        self.assertFalse(contacts[-1].nc_last_activity_type == 'campaign_sent')

    def test_r09_open_click_reply_bounce_and_no_older_overwrite(self):
        contacts = self.Contact.create([{'name': 'E%d' % i, 'email': 'e%d@example.com' % i,
                                         'list_ids': [(4, self.mlist.id)]} for i in range(3)])
        _mailing, traces = self._campaign(contacts)
        t0 = fields.Datetime.from_string('2026-01-01 10:00:00')
        t1 = fields.Datetime.from_string('2026-01-01 11:00:00')
        t2 = fields.Datetime.from_string('2026-01-01 12:00:00')
        traces.write({'trace_status': 'sent', 'sent_datetime': t0})
        Trace = self.env['mailing.trace']
        Trace._cron_nc_record_activity()
        a, b, c = traces
        a.write({'trace_status': 'open', 'open_datetime': t1})
        a.write({'links_click_datetime': t2})
        b.write({'trace_status': 'reply', 'reply_datetime': t1})
        c.write({'trace_status': 'bounce'})
        Trace._cron_nc_record_activity()
        contacts.invalidate_recordset()
        self.assertEqual(contacts[0].nc_last_activity_type, 'campaign_clicked')
        self.assertEqual(contacts[1].nc_last_activity_type, 'campaign_replied')
        self.assertEqual(contacts[2].nc_last_activity_type, 'campaign_bounced')
        # a late-processed OLDER event (open at t0-1h) does not replace the newer click
        a.write({'open_datetime': fields.Datetime.from_string('2026-01-01 09:00:00')})
        Trace._cron_nc_record_activity()
        contacts[0].invalidate_recordset()
        self.assertEqual(contacts[0].nc_last_activity_type, 'campaign_clicked')
        events = self.env['mail.message'].search([('nc_trace_id', '=', a.id)]).mapped('nc_trace_event')
        self.assertEqual(sorted(events), ['clicked', 'opened', 'sent'])

    def test_r09_a_failing_event_is_retried_then_parked_never_lost(self):
        from unittest.mock import patch
        contacts = self.Contact.create([{'name': 'F%d' % i, 'email': 'f%d@example.com' % i} for i in range(3)])
        _m, traces = self._campaign(contacts)
        traces.write({'trace_status': 'sent', 'sent_datetime': fields.Datetime.now()})
        Trace = self.env['mailing.trace']
        bad = traces[1]
        original = type(Trace)._nc_body

        def broken(trace, event):
            if trace.id == bad.id:
                raise ValueError('render failed')
            return original(trace, event)
        with patch.object(type(Trace), '_nc_body', broken):
            self.assertEqual(Trace._cron_nc_record_activity(), 2)
            self.assertTrue(bad.nc_activity_pending, 'kept for a retry')
            self.assertEqual((bad.nc_activity_attempts, bad.nc_activity_error), (1, 'render failed'))
            Trace._cron_nc_record_activity()
            Trace._cron_nc_record_activity()
            self.assertFalse(bad.nc_activity_pending, 'parked after the attempts')
            self.assertEqual(bad.nc_activity_attempts, 3)
        self.assertFalse(self.env['mail.message'].search_count([('nc_trace_id', '=', bad.id)]))
        bad.write({'nc_activity_pending': True})              # fixed: queued again by hand -> recorded once
        self.assertEqual(Trace._cron_nc_record_activity(), 1)
        self.assertEqual(Trace._cron_nc_record_activity(), 0)
        self.assertFalse(bad.nc_activity_error)

    def test_r09_test_traces_are_ignored(self):
        contact = self.Contact.create({'name': 'T', 'email': 't@example.com'})
        _m, traces = self._campaign(contact)
        traces.write({'is_test_trace': True, 'trace_status': 'sent', 'sent_datetime': fields.Datetime.now()})
        self.assertEqual(self.env['mailing.trace']._cron_nc_record_activity(), 0)

    def test_r09_history_is_written_in_the_senders_language(self):
        """The cron has no user: the history follows the language of whoever sent the campaign (Arabic here)."""
        self.env['res.lang']._activate_lang('ar_001')
        self.env['ir.module.module']._load_module_terms(['ncollection_mass_mailing'], ['ar_001'], overwrite=True)
        sender = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'D5 AR sender', 'login': 'd5_ar_sender', 'lang': 'ar_001',
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref('mass_mailing.group_mass_mailing_user').id])]})
        contact = self.Contact.create({'name': 'AR1', 'email': 'ar1@example.com', 'list_ids': [(4, self.mlist.id)]})
        mailing, traces = self._campaign(contact)
        mailing.user_id = sender
        traces.write({'trace_status': 'sent', 'sent_datetime': fields.Datetime.now()})
        self.env['mailing.trace']._cron_nc_record_activity()
        body = self.env['mail.message'].search([('nc_trace_id', '=', traces.id)]).body
        self.assertNotIn('Campaign e-mail sent', body)
        self.assertIn('الحملة', body)

    def test_r09_a_user_cannot_forge_or_preempt_a_campaign_event(self):
        """Security review M2: only the engine ties a message to a trace."""
        contact = self.Contact.create({'name': 'F1', 'email': 'f1@example.com', 'list_ids': [(4, self.mlist.id)]})
        _mailing, trace = self._campaign(contact)
        user = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'D5 forger', 'login': 'd5_forger', 'group_ids': [(6, 0, [
                self.env.ref('base.group_user').id, self.env.ref('mass_mailing.group_mass_mailing_user').id])]})
        forged = self.env['mail.message'].with_user(user).create({
            'model': 'mailing.contact', 'res_id': contact.id, 'body': 'fake', 'message_type': 'comment',
            'nc_trace_id': trace.id, 'nc_trace_event': 'sent'})
        self.assertFalse(forged.sudo().nc_trace_id)
        forged.with_user(user).write({'nc_trace_id': trace.id, 'nc_trace_event': 'sent'})
        self.assertFalse(forged.sudo().nc_trace_id)
        trace.write({'trace_status': 'sent', 'sent_datetime': fields.Datetime.now()})
        self.assertEqual(self.env['mailing.trace']._cron_nc_record_activity(), 1, 'the real event is still recorded')
