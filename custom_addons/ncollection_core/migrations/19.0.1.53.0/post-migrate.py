# -*- coding: utf-8 -*-
"""Directive four, req 1: register every installed application's permission groups as DISCOVERED access levels.

Adds rows only (new read-only profiles nobody holds: default deny). No role, assignment or user group changes, so
every user's effective access is exactly what it was. Reversible: the discovered profiles are unused and can be
deleted (``discovered = True``), and the two new columns are ignored by the previous code."""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    created, archived = env['ncollection.permission.profile']._nc_discover(force=True)
    _logger.info("Permission discovery: %d access level(s) registered, %d retired", created, archived)
