# -*- coding: utf-8 -*-
"""QA-A (release twelve): an event's digest covers its actor as plain data (``nc_actor_uid``), so archiving or
DELETING that user never makes the event or its seal look tampered; real tampering is still caught."""
from odoo import Command

from odoo.tests import tagged

from .common import AuditCommon


@tagged('post_install', '-at_install')
class TestActorDeletion(AuditCommon):

    def test_deleting_the_actor_keeps_events_and_seals_valid_and_tampering_detected(self):
        actor = self.env['res.users'].create({
            'name': 'qa_a_audit', 'login': 'qa_a_audit', 'password': 'Actor-Pass-12345!',
            'group_ids': [Command.set([self.env.ref('base.group_user').id, self.env.ref('base.group_system').id])]})
        country = self.env['res.country'].with_user(actor).create({'name': 'QA-A Land', 'code': self._probe_code()})
        country.with_user(actor).name = 'QA-A Land renamed'
        self.env.flush_all()
        logs = self.Log.search([('model_id', '=', self.probe_model.id), ('res_id', '=', country.id)])
        self.assertTrue(logs and all(log.user_id == actor for log in logs), 'the actor wrote the events')
        self.assertEqual(set(logs.mapped('nc_actor_uid')), {actor.id})
        self.assertEqual(set(logs.mapped('nc_actor_login')), {'qa_a_audit'})
        self.assertTrue(self.Seal._nc_seal_pending(), 'the events are sealed')
        self.assertEqual(self.Seal._nc_verify(), [])
        actor.action_archive()
        self.assertFalse(logs._nc_verify_content()[1], 'archiving the actor alters nothing')
        actor.unlink()
        self.env.invalidate_all()
        self.assertFalse(logs.user_id, 'Postgres emptied the user link')
        self.assertFalse(logs._nc_verify_content()[1], 'deleting the actor alters nothing')
        self.assertEqual(self.Seal._nc_verify(), [], 'the seals still verify')
        # genuine tampering is still detected: a value, and the actor id itself
        log = logs[0]
        self.env.cr.execute("UPDATE auditlog_log SET nc_actor_uid = %s WHERE id = %s", (self.env.uid, log.id))
        self.env.invalidate_all()
        self.assertEqual(log._nc_verify_content()[1], log, 're-attributing the event is caught')
        self.env.cr.execute("UPDATE auditlog_log SET nc_actor_uid = user_id, user_id = %s WHERE id = %s",
                            (self.env.uid, log.id))
        self.env.invalidate_all()
        self.assertEqual(log._nc_verify_content()[1], log, 'pointing the user link at someone else is caught')
