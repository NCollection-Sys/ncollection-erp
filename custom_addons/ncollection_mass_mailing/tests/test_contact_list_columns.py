# -*- coding: utf-8 -*-
"""Mailing List Contacts: the list ends Last Activity | Last Activity Date | Open Activity (a real column on the
timestamp), blacklist / bounces / opt-out are optional columns, and the Open Activity filters filter on the server."""
from lxml import etree

from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestContactListColumns(TransactionCase):

    def _list(self):
        arch = self.env['mailing.contact'].get_views([(False, 'list')])['views']['list']['arch']
        return etree.fromstring(arch)

    def test_the_default_list_ends_with_open_activity(self):
        root = self._list()
        shown = [n for n in root if n.tag in ('field', 'button') and n.get('optional') != 'hide'
                 and n.get('column_invisible') not in ('1', 'True')]
        tail = [(n.get('name'), n.get('widget')) for n in shown[-3:]]
        self.assertEqual(tail, [('nc_last_activity_display', None), ('nc_last_activity_date', 'datetime'),
                                ('nc_last_activity_date', 'nc_open_activity')])
        self.assertEqual(shown[-1].get('string'), 'Open Activity')

    def test_blacklist_bounce_and_opt_out_stay_available_hidden_by_default(self):
        root = self._list()
        for name in ('is_blacklisted', 'message_bounce', 'opt_out'):
            node = root.find(".//field[@name='%s']" % name)
            self.assertIsNotNone(node, name)
            self.assertEqual(node.get('optional'), 'hide', name)

    def test_open_activity_filters_filter_on_the_server(self):
        Contact = self.env['mailing.contact']
        with_activity = Contact.create({'name': 'With', 'email': 'with.activity@ex.test'})
        without = Contact.with_context(mail_create_nolog=True).create(
            {'name': 'Without', 'email': 'without.activity@ex.test'})
        without.invalidate_recordset()
        with_activity.message_post(body='hello', message_type='comment', subtype_xmlid='mail.mt_note')
        arch = etree.fromstring(Contact.get_views([(False, 'search')])['views']['search']['arch'])
        domains = {f.get('name'): f.get('domain') for f in arch.iter('filter')}
        self.assertIn('nc_has_last_activity', domains)
        self.assertIn('nc_no_last_activity', domains)
        ids = (with_activity | without).ids
        has = Contact.search([('id', 'in', ids), ('nc_last_message_id', '!=', False)])
        none = Contact.search([('id', 'in', ids), ('nc_last_message_id', '=', False)])
        self.assertEqual((has, none), (with_activity, without))
        # the column sorts by the timestamp of the last activity
        with_activity.nc_last_message_id.write({'date': '2030-01-01 10:00:00'})
        with_activity._nc_recompute_last_activity()
        ordered = Contact.search([('id', 'in', ids)], order='nc_last_activity_date desc nulls last')
        self.assertEqual(ordered[0], with_activity)
