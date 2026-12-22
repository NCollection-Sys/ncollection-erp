# -*- coding: utf-8 -*-
"""REQ-004 (related): the logo of Odoo's notification e-mails (password reset, invitation, document e-mails).

Before: a hard-coded NCollection PNG (base64 in mail_layout_templates.xml, t-if="1") on every such e-mail of every
platform, so every white-labelled platform and every tenant sent the legacy NC mark.

Now ONE resolution, most specific first, never the packaged NCollection file (the N01 rule of the app icon):
  1. the sending company's OWN custom logo (``res.company.logo`` when not Odoo's default) - the tenant's identity;
  2. the system logo the platform CONFIGURED in System Branding;
  3. no image: the name is printed as text.
Embedded (no remote fetch, reveals no host); mail_inline_images.py
sends it as an inline part of the e-mail. The name in the alt text is
the company's for (1), the system's for (2) and (3). Only the record's own company is read: nothing of another
tenant can appear (each tenant is its own database anyway).
"""
import base64

from odoo import models
from odoo.tools.image import image_data_uri


class ResCompany(models.Model):
    _inherit = 'res.company'

    def _nc_mail_logo(self):
        """{'src': data URI or False, 'alt': name} for this company's notification e-mails."""
        company = self[:1]
        brand_model = self.env['ncollection.product.branding'].sudo()
        brand = brand_model.nc_brand()
        if company and company.logo and not company.uses_default_logo:
            return {'src': image_data_uri(company.logo), 'alt': company.name or brand['name']}
        record = brand_model.search([], limit=1)
        if record and record.with_context(bin_size=False).logo:
            raw, mime = brand_model._nc_image('logo')
            return {'src': 'data:%s;base64,%s' % (mime, base64.b64encode(raw).decode()), 'alt': brand['name']}
        return {'src': False, 'alt': (company.name if company else '') or brand['name']}
