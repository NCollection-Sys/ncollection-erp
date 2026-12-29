# -*- coding: utf-8 -*-
"""The logo shown for a company, on every surface: its own, else the SYSTEM's (System Branding, which the platform
pushes to each of its workspaces), never the framework vendor's (owner decision, 2026-12-29).

``res.company.logo`` itself stays what the company uploaded, or empty: nothing is copied into it, so a company that
uploads a logo later, or a platform that changes its own, shows the right one at once."""
import base64
import hashlib

from odoo import fields, models
from odoo.http import Stream

_PRINTABLE = ('image/png', 'image/jpeg')        # what the PDF engine draws; it has no WebP decoder


class ResCompany(models.Model):
    _inherit = 'res.company'

    # a new company is born without a logo, not with the framework's "Your logo" picture
    logo = fields.Binary(default=False)

    def _nc_has_own_logo(self):
        self.ensure_one()
        return bool(self.logo) and not self.uses_default_logo

    def _nc_letterhead_logo(self):
        """The logo printed for this company (base64), or False: the company's own, else the system's configured one.
        A system that was never given a logo prints none (the company's name stands there), not a packaged mark."""
        self.ensure_one()
        return self.logo if self._nc_has_own_logo() else self._nc_system_letterhead_logo()

    def _nc_system_letterhead_logo(self):
        Brand = self.env['ncollection.product.branding'].sudo()
        if not Brand.nc_brand()['has']['logo']:
            return False
        raw, mime = Brand._nc_image('logo')
        return base64.b64encode(raw) if mime in _PRINTABLE else False


class BaseDocumentLayout(models.TransientModel):
    _inherit = 'base.document.layout'

    def _nc_letterhead_logo(self):
        """The preview of Configure Document Layout: the logo being edited, else what the company would print."""
        self.ensure_one()
        company = self.company_id
        if self.logo and (company._nc_has_own_logo() or self.logo != company.logo):
            return self.logo
        return company._nc_system_letterhead_logo()


class IrBinary(models.AbstractModel):
    _inherit = 'ir.binary'

    def _get_image_stream_from(self, record, field_name='raw', *args, **kwargs):
        """``/web/image/res.company/<id>/logo`` of a company with no logo of its own is the system's logo. The access
        check on the company was already made by the caller, as for every image."""
        if record and record._name == 'res.company' and field_name in ('logo', 'logo_web') \
                and not record.sudo()._nc_has_own_logo():
            raw, mime = self.env['ncollection.product.branding'].sudo()._nc_image('logo')
            return Stream(type='data', data=raw, mimetype=mime, etag=hashlib.sha1(raw).hexdigest(), size=len(raw),
                          download_name='logo')
        return super()._get_image_stream_from(record, field_name, *args, **kwargs)
