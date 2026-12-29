# -*- coding: utf-8 -*-
"""The new companions reach the tenants that already exist: ``ncollection_account_closing`` follows Accounting and
``ncollection_project`` follows Project. The same two entry points as 19.0.6.16.0 (which says why): the licence is
pushed again and one deduplicated install job is queued per ready tenant. Nothing is removed and no plan is edited."""
from odoo import SUPERUSER_ID, api

NEW = {'ncollection_account_closing', 'ncollection_project'}


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    tenants = env['ncollection.tenant'].search([
        ('database_status', '=', 'ready'), ('database_name', '!=', False), ('status', 'in', ('trial', 'active'))])
    gaining = tenants.filtered(lambda t: NEW & set(t._nc_effective_module_list()))
    if gaining:
        gaining._config_sync_enqueue()
        gaining._nc_enqueue_module_install()
