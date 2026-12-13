# -*- coding: utf-8 -*-
"""Directive five, req 01: generate the per-application permission templates on existing workspaces.
Idempotent: discovery creates a template only for an application that has none."""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    env['ncollection.permission.profile']._nc_discover(force=True)
