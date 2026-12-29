# -*- coding: utf-8 -*-
"""Guarantees and insurance: status by date, one reminder, who sees and changes them; and the site updates."""
from datetime import timedelta

from psycopg2 import IntegrityError

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import M, ConstructionCommon


@tagged('post_install', '-at_install', 'nc_construction')
class TestGuarantees(ConstructionCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.today = fields.Date.context_today(cls.env.user)
        cls.contract = cls._make_contract([('A', 10, 100)], tax_ids=False)
        cls.issuer = cls.env['res.partner'].create({'name': 'NC Test Bank', 'is_company': True})

    def _guarantee(self, days=200, role='surveyor', **values):
        return self.env[M % 'guarantee'].with_user(self.users[role]).create({
            'name': 'LG-%s' % days, 'contract_id': self.contract.id, 'issuer_id': self.issuer.id, 'amount': 100,
            'date_start': self.today - timedelta(days=300), 'date_end': self.today + timedelta(days=days), **values})

    def _reminders(self, guarantee):
        return guarantee.sudo()._reminders()

    def test_side_and_project_come_from_the_contract(self):
        guarantee = self._guarantee()
        self.assertEqual((guarantee.side, guarantee.project_id), ('given', self.project))
        sub = self._make_contract([('A', 10, 80)], direction='subcontract', tax_ids=False)
        self.assertEqual(self._guarantee(contract_id=sub.id).side, 'received')
        bid = self._guarantee(contract_id=False, project_id=self.project.id, kind='bid')
        self.assertEqual((bid.side, bid.state), ('given', 'running'))
        other = self._make_project('NC Other Tower')
        with self.assertRaises(ValidationError):
            self._guarantee(role='admin', project_id=other.id)

    def test_one_reminder_then_extended_then_released(self):
        guarantee = self._guarantee(days=45)
        self.assertFalse(self._reminders(guarantee), 'the end is not near')
        guarantee.alert_days = 60
        self.assertEqual(self._reminders(guarantee).user_id, self.users['surveyor'])
        self.env[M % 'guarantee']._cron_follow_dates()
        self.assertEqual(len(self._reminders(guarantee)), 1, 'never twice')
        self._reminders(guarantee).with_user(self.users['surveyor']).action_feedback(feedback='asked the bank')
        self.env[M % 'guarantee']._cron_follow_dates()
        self.assertFalse(self._reminders(guarantee), 'done stays done for this end date')
        guarantee.date_end = self.today + timedelta(days=400)
        self.assertFalse(self._reminders(guarantee), 'extended: nothing to do now')
        guarantee.date_end = self.today + timedelta(days=5)
        self.assertEqual(self._reminders(guarantee).date_deadline, guarantee.date_end)
        guarantee.action_release()
        self.assertEqual(guarantee.state, 'released')
        self.assertFalse(self._reminders(guarantee))
        self.env[M % 'guarantee']._cron_follow_dates()
        self.assertEqual(guarantee.state, 'released', 'the calendar never reopens it')
        with self.assertRaises(UserError):
            guarantee.action_call()

    def test_expires_by_itself(self):
        guarantee = self._guarantee(days=10)
        self.env.cr.execute('UPDATE ncollection_construction_guarantee SET date_end = %s WHERE id = %s',
                            [self.today - timedelta(days=1), guarantee.id])
        guarantee.invalidate_recordset()
        self.env[M % 'guarantee']._cron_follow_dates()
        self.assertEqual(guarantee.state, 'expired')
        guarantee.date_end = self.today + timedelta(days=90)
        self.assertEqual(guarantee.state, 'running', 'renewed')

    def test_the_status_is_the_servers(self):
        guarantee = self._guarantee()
        with self.assertRaises(UserError):
            guarantee.write({'state': 'released'})
        with self.assertRaises(UserError):
            self._guarantee(state='released')
        with self.assertRaises(UserError):
            guarantee.unlink()
        guarantee.action_cancel()
        guarantee.unlink()

    def test_dates(self):
        with self.assertRaises(IntegrityError), mute_logger('odoo.sql_db'):
            self._guarantee(date_start=self.today + timedelta(days=900))

    def test_who_reads_and_changes(self):
        guarantee = self._guarantee()
        reader = guarantee.with_user(self.users['site_engineer'])
        self.assertEqual(reader.name, guarantee.name)
        with self.assertRaises(AccessError):
            reader.read(['amount'])
        for call in (lambda: reader.write({'note': 'x'}), reader.action_release, reader.action_reopen):
            with self.assertRaises(AccessError):
                call()
        self.contract.sudo().only_user_ids = self.users['surveyor']
        self.env.invalidate_all()
        with self.assertRaises(AccessError):
            reader.read(['name'])
        self.assertFalse(self.env[M % 'guarantee'].with_user(self.users['reader']).search([('id', '=', guarantee.id)]))

    def test_a_person_who_left_the_team_gets_no_reminder(self):
        guarantee = self._guarantee(days=100, role='admin', user_id=self.users['reader'].id)
        self.project.sudo().nc_member_ids -= self.users['reader']
        guarantee.date_end = self.today + timedelta(days=3)
        self.assertFalse(self._reminders(guarantee))

    # ------------------------------------------------------------------ site updates
    def test_site_updates(self):
        Update = self.env['project.update']
        engineer = Update.with_user(self.users['site_engineer'])
        values = engineer.with_context(default_project_id=self.project.id).default_get(
            ['project_id', 'description', 'status', 'progress'])
        self.assertFalse(values.get('description'), "no summary of the project's money")
        update = engineer.create({'project_id': self.project.id, 'name': 'Slab poured', 'status': 'on_track'})
        self.assertEqual(self.project.nc_update_count, 1)
        self.assertEqual(self.project.action_nc_updates()['domain'], [('project_id', '=', self.project.id)])
        update.progress = 20
        with self.assertRaises(AccessError):
            engineer.create({'project_id': self.project.id, 'name': 'x', 'status': 'on_track',
                             'user_id': self.users['surveyor'].id})
        with self.assertRaises(AccessError):
            update.with_user(self.users['reader']).write({'name': 'x'})
        update.with_user(self.users['project_manager']).name = 'Slab poured, level 1'
        ordinary = self.env['project.project'].sudo().create({'name': 'Ordinary', 'company_id': self.company.id})
        with self.assertRaises(AccessError):
            engineer.create({'project_id': ordinary.id, 'name': 'x', 'status': 'on_track'})
        self.project.sudo().nc_member_ids -= self.users['reader']
        self.env.invalidate_all()
        self.assertFalse(Update.with_user(self.users['reader']).search([('id', '=', update.id)]))
