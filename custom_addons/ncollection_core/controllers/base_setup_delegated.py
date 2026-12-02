# -*- coding: utf-8 -*-
"""Requirement 03: the General Settings counters (active / pending users) for the workspace administrator too.

Odoo's ``/base_setup/data`` answers only ``base.group_erp_manager``; a workspace administrator opening All App
Settings (Odoo's own settings form) got "Access Denied". The same four values, computed the same way, are returned to
them (their own database: the tenant's users, nothing else); everyone else keeps Odoo's own rule and code.
"""
from odoo import http
from odoo.addons.base_setup.controllers.main import BaseSetup
from odoo.http import request

from ..models.module_settings import _is_delegated_admin


class BaseSetupDelegated(BaseSetup):

    @http.route('/base_setup/data', type='jsonrpc', auth='user')
    def base_setup_data(self, **kw):
        if not _is_delegated_admin(request.env):
            return super().base_setup_data(**kw)
        cr = request.env.cr
        cr.execute("SELECT count(*) FROM res_users WHERE active AND NOT share")
        active_count = cr.fetchone()[0]
        cr.execute("""SELECT count(u.*) FROM res_users u WHERE active AND NOT share
                      AND NOT EXISTS (SELECT 1 FROM res_users_log WHERE create_uid = u.id)""")
        pending_count = cr.fetchone()[0]
        cr.execute("""SELECT id, login FROM res_users u WHERE active AND NOT share
                      AND NOT EXISTS (SELECT 1 FROM res_users_log WHERE create_uid = u.id)
                      ORDER BY id DESC LIMIT 10""")
        pending_users = cr.fetchall()
        action = request.env['res.users'].sudo().browse([uid for uid, _login in pending_users])._action_show()
        return {'active_users': active_count, 'pending_count': pending_count, 'pending_users': pending_users,
                'action_pending_users': action}
