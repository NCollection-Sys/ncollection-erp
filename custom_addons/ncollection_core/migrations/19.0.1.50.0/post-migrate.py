# -*- coding: utf-8 -*-
"""R14: record who holds a custom role today (provenance unknown: nothing is ever removed from them automatically).
Administrators are not imported. No user's groups change here."""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    count = env['ncollection.role.assignment']._nc_import_legacy()
    _logger.info("R14: %d existing custom-role holder(s) recorded as legacy assignments", count)
