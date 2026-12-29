# -*- coding: utf-8 -*-
"""``/logo.png``, ``/logo`` and ``/web/binary/company_logo``: the company's own logo, else the system's.

Odoo answers those with its own mark when there is no database, no logo or an error; the portal header, the calendar
invitations, the e-mails and the attendance kiosk all read them."""
from odoo import SUPERUSER_ID, http
from odoo.addons.web.controllers.binary import Binary
from odoo.http import request
from odoo.tools import file_open


class CompanyLogo(Binary):

    @http.route()
    def company_logo(self, dbname=None, **kw):
        if not request.db:
            with file_open('ncollection_branding/static/src/img/logo.png', 'rb') as handle:
                return self._nc_logo_response(handle.read(), 'image/png')
        env = request.env(user=SUPERUSER_ID)
        try:
            company = env['res.company'].browse(int(kw.get('company') or 0)).exists()
        except (TypeError, ValueError):
            company = env['res.company']
        if not company:
            company = env['res.users'].browse(request.session.uid or SUPERUSER_ID).exists().company_id
        if company and company._nc_has_own_logo():
            return super().company_logo(dbname=dbname, **{**kw, 'company': company.id})
        return self._nc_logo_response(*env['ncollection.product.branding']._nc_image('logo'))

    def _nc_logo_response(self, raw, mime):
        # not cached: the same address shows the company's own logo as soon as it uploads one
        return request.make_response(raw, headers=[
            ('Content-Type', mime), ('Content-Length', str(len(raw))), ('X-Content-Type-Options', 'nosniff'),
            ('Cache-Control', 'no-cache')])
