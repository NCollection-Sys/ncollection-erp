# -*- coding: utf-8 -*-
"""Release follow-ups (2026-11): the Undo verdict is in the event BEFORE the tab is opened, and it is the same verdict
the Undo preview gives; an event that cannot be undone says why."""
from odoo.tests import tagged

from .common import AuditCommon


@tagged('post_install', '-at_install')
class TestAuditFollowups(AuditCommon):

    def setUp(self):
        super().setUp()
        self.Service = self.env['ncollection.audit.service']
        self.Undo = self.env['ncollection.audit.undo']

    def test_the_event_says_whether_undo_is_available_and_agrees_with_the_preview(self):
        country = self._noise('Undo verdict')
        log = self._latest_log('res.country')
        event = self.Service.nc_audit_event(log.id)
        self.assertIn('undo_available', event)
        self.assertIsInstance(event['undo_available'], bool)
        preview = self.Undo.nc_undo_preview(log.id)
        self.assertEqual(event['undo_available'], bool(preview.get('available')))
        # the record is gone: the update can no longer be undone, and the event says why before anyone tries
        country.unlink()
        event = self.Service.nc_audit_event(log.id)
        self.assertFalse(event['undo_available'])
        self.assertTrue(event['undo_reason'])
