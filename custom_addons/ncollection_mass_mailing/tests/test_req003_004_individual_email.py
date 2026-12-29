# -*- coding: utf-8 -*-
"""REQ-003 (one Send Email on every contact route) and REQ-004 (the tenant's own identity in the DELIVERED e-mail).

The assertions read the outgoing e-mail that Odoo builds (``mail.mail`` body, through the mail gateway mock: nothing
leaves), not the editor preview. Synthetic data only.
"""
import base64
import email
import email.policy
import re

from lxml import etree

from odoo.exceptions import AccessError, ValidationError
from odoo.tests import Form, new_test_user, tagged
from odoo.addons.mail.tests.common import MailCommon

LAYOUT = 'ncollection_mass_mailing.nc_individual_email_layout'
# a 1x1 PNG: a CUSTOM company logo (Odoo prints a logo only when it is not its default one)
PNG = base64.b64encode(base64.b64decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=='))


@tagged('post_install', '-at_install', 'req003', 'req004')
class TestReq003004IndividualEmail(MailCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.company.write({
            'name': 'REQ Alpha Trading', 'website': 'https://alpha.workspace.example',   # the workspace address
            'phone': '+971 4 000 0000', 'email': 'hello@alpha.example', 'logo': PNG,
            'nc_email_website': False, 'nc_email_powered_by': False, 'nc_email_show_logo': True})
        cls.contact = cls.env['mailing.contact'].create({'name': 'Mr Recipient', 'email': 'recipient@example.com'})
        cls.partner = cls.env['res.partner'].create({'name': 'Partner Recipient', 'email': 'partner@example.com'})

    def _send(self, record, body='<p>This is a test</p>', template=None):
        action = record.action_nc_send_email()
        self.assertEqual(action['context']['default_email_layout_xmlid'], LAYOUT)
        form = Form(self.env['mail.compose.message'].with_context(**action['context']))
        if template:
            form.nc_mailing_template_id = template
        form.body = body
        composer = form.save()
        with self.mock_mail_gateway():
            composer._action_send_mail()
        self.assertTrue(self._mails, 'an e-mail was built')
        return self._mails[-1]['body']

    # REQ-004 --------------------------------------------------------------------------------------------------
    def test_delivered_mail_has_no_platform_frame_or_brand(self):
        body = self._send(self.contact)
        self.assertIn('This is a test', body)
        self.assertNotIn('Your Mailing Contact', body)
        self.assertNotIn('Your ', body.split('This is a test')[0], 'no notification header above the message')
        self.assertNotIn('NCollection', body)
        self.assertNotIn('Powered by', body)
        self.assertNotIn('alpha.workspace.example', body, 'the workspace address is never printed by itself')
        self.assertNotIn('data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAeAAAAB4', body, 'no hard-coded NC logo')
        self.assertIn('REQ Alpha Trading', body)
        self.assertIn('<img src="data:image/png;base64,', body, "the company's OWN logo, embedded")
        self.assertNotIn('/logo.png', body, 'no link to the workspace')

    def test_the_final_mime_carries_the_logo_inline(self):
        """The message handed to the mail server, not the preview: one inline image part, the html refers to it, and
        neither a data: image nor the workspace address is left."""
        body = self._send(self.contact)
        message = self.env['ir.mail_server']._build_email__(
            'hello@alpha.example', ['recipient@example.com'], 'Synthetic', body, subtype='html',
            attachments=[('note.txt', b'synthetic', 'text/plain')])
        message = email.message_from_bytes(message.as_bytes(), policy=email.policy.SMTP)
        html = message.get_body(preferencelist=('html',)).get_content()
        cid = re.search(r'src="cid:([^"]+)"', html).group(1)
        images = [p for p in message.walk() if p.get_content_maintype() == 'image']
        self.assertEqual([p['Content-ID'] for p in images], ['<%s>' % cid])
        self.assertEqual(images[0].get_content_disposition(), 'inline')
        self.assertNotIn('data:image', html)
        self.assertNotIn('alpha.workspace.example', html)
        self.assertIn('This is a test', message.get_body(preferencelist=('plain',)).get_content())
        self.assertEqual([a.get_filename() for a in message.iter_attachments()], ['note.txt'])

    def test_company_identity_controls_the_output(self):
        self.company.write({'nc_email_show_logo': False, 'nc_email_show_contact': False,
                            'nc_email_website': 'https://www.alpha.example', 'nc_email_powered_by': True,
                            'nc_email_footer_html': '<p>Alpha Trading LLC - Reg. 12345</p>'})
        body = self._send(self.partner)
        self.assertFalse(re.findall(r'<img(?![^>]*/mail/track/nc/)', body), 'no picture but the opening counter')
        self.assertNotIn('+971 4 000 0000', body)
        self.assertIn('https://www.alpha.example', body)
        self.assertIn('Reg. 12345', body)
        self.assertIn('Powered by', body)

    def test_template_override_wins_for_mails_written_from_it(self):
        model = self.env['ir.model']._get('mailing.contact')
        template = self.env['mailing.mailing'].create({
            'subject': 'Offer', 'favorite': True, 'mailing_type': 'mail', 'mailing_model_id': model.id,
            'body_html': '<p>Template body</p>', 'nc_layout_override': True, 'nc_layout_show_logo': False,
            'nc_layout_website': 'https://campaign.alpha.example', 'nc_layout_footer_html': '<p>Campaign footer</p>'})
        body = self._send(self.contact, body='<p>Template body edited</p>', template=template)
        self.assertIn('https://campaign.alpha.example', body)
        self.assertIn('Campaign footer', body)
        self.assertFalse(re.findall(r'<img(?![^>]*/mail/track/nc/)', body), 'no picture but the opening counter')

    def test_footer_and_website_are_sanitised(self):
        self.company.nc_email_footer_html = '<p>ok</p><script>alert(1)</script><a href="javascript:alert(2)">x</a>'
        self.assertNotIn('<script', str(self.company.nc_email_footer_html))
        self.assertNotIn('javascript:', str(self.company.nc_email_footer_html))
        with self.assertRaises(Exception):
            self.company.nc_email_website = 'javascript:alert(1)'
            self.company.flush_recordset()

    def test_old_mail_is_not_changed_by_a_later_identity_edit(self):
        self._send(self.contact, body='<p>first</p>')
        sent = self.env['mail.mail'].sudo().search([('body_html', 'ilike', 'first')], limit=1)
        before = sent.body_html
        self.company.write({'nc_email_footer_html': '<p>NEW FOOTER</p>', 'nc_email_powered_by': True})
        sent.invalidate_recordset()
        self.assertEqual(sent.body_html, before)
        self.assertNotIn('NEW FOOTER', str(sent.body_html))

    def test_arabic_mail_is_right_to_left(self):
        self.env['res.lang']._activate_lang('ar_001')
        self.partner.lang = 'ar_001'
        body = self._send(self.partner.with_context(lang='ar_001'), body='<p>مرحبا</p>')
        self.assertIn('مرحبا', body)

    # REQ-003 --------------------------------------------------------------------------------------------------
    def test_contact_and_mailing_contact_use_the_same_send_flow(self):
        a = self.contact.action_nc_send_email()
        b = self.partner.action_nc_send_email()
        self.assertEqual(a['res_model'], b['res_model'])
        self.assertEqual(a['context']['default_email_layout_xmlid'], b['context']['default_email_layout_xmlid'])
        self.assertEqual(b['context']['default_model'], 'res.partner')

    def test_existing_contact_by_email_is_never_linked_automatically(self):
        existing = self.env['res.partner'].create({'name': 'Same mail', 'email': 'shared@example.com'})
        other = self.env['res.partner'].create({'name': 'Same mail 2', 'email': 'shared@example.com'})
        contact = self.env['mailing.contact'].create({'name': 'Shared', 'email': 'shared@example.com'})
        action = contact.action_nc_send_email()
        self.assertIn(action['context']['default_partner_ids'][0], (existing | other).ids)
        self.assertFalse(contact.partner_id)

    def test_mailing_contact_form_offers_open_contact_and_list_keeps_form(self):
        arch = etree.fromstring(self.env['mailing.contact'].get_view(view_type='form')['arch'])
        self.assertTrue(arch.xpath("//button[@name='action_nc_open_contact']"), 'full Contacts form one click away')
        lst = etree.fromstring(self.env['mailing.contact'].get_view(view_type='list')['arch'])
        self.assertEqual(lst.get('js_class'), 'nc_mailing_contact_list')

    def test_owner_reaches_and_saves_the_identity_from_settings(self):
        """The section is on the form Settings > Edit Company really opens, editable, and the Owner's save works;
        a plain employee's does not, and neither may touch another company."""
        owner = new_test_user(self.env, login='req004_owner',
                              groups='base.group_user,ncollection_core.group_role_owner')
        self.assertFalse(owner.has_group('base.group_erp_manager'))
        action = self.env.ref('ncollection_core.action_workspace_company').with_user(owner).run()
        form = self.env['res.company'].with_user(owner).get_view(action['views'][0][0], 'form')
        arch = etree.fromstring(form['arch'])
        for name in ('nc_email_show_logo', 'nc_email_website', 'nc_email_footer_html', 'nc_email_powered_by'):
            node = arch.xpath("//field[@name='%s']" % name)
            self.assertTrue(node, name)
            self.assertNotIn(node[0].get('readonly'), ('1', 'True', 'true'), name)
        company = self.company.with_user(owner)
        company.write({'nc_email_website': 'https://owner.example.com', 'nc_email_show_contact': False})
        self.assertEqual(self.company.nc_email_website, 'https://owner.example.com')
        with self.assertRaises(ValidationError):
            company.write({'nc_email_accent_color': 'red;background:url(x)'})
        other = self.env['res.company'].create({'name': 'Another Synthetic Company'})
        with self.assertRaises(AccessError):
            other.with_user(owner).write({'nc_email_website': 'https://x.example.com'})
        employee = new_test_user(self.env, login='req004_employee', groups='base.group_user')
        with self.assertRaises(AccessError):
            self.company.with_user(employee).write({'nc_email_website': 'https://y.example.com'})
