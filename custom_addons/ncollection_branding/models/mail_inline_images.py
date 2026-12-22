# -*- coding: utf-8 -*-
"""REQ-004: an image embedded in an e-mail travels as an INLINE PART (cid:), not as a data: URI.

Several mail readers drop ``<img src="data:...">``, so a logo embedded that way is simply missing for the recipient; a
link to the workspace would show its address and be blocked as a remote image. An inline part is shown everywhere and
fetches nothing. Done on the message Odoo has just built, so every e-mail (notification, individual, reply) gets it.
"""
import base64
import binascii
import hashlib
import re

from odoo import api, models

# src= · quote · image type · data (positional groups)
DATA_IMAGE = re.compile(r'(\bsrc=)(["\'])data:image/(png|jpe?g|gif|webp);base64,([A-Za-z0-9+/=\s]+)\2', re.I)


class IrMailServer(models.Model):
    _inherit = 'ir.mail_server'

    @api.model
    def _build_email__(self, *args, **kwargs):  # noqa: PLW3201 (Odoo's own name)
        message = super()._build_email__(*args, **kwargs)
        self._nc_inline_images(message)
        return message

    @api.model
    def _nc_inline_images(self, message):
        html = message.get_body(preferencelist=('html',))
        if html is None:
            return
        images = {}

        def as_part(match):
            try:
                raw = base64.b64decode(re.sub(r'\s', '', match[4]), validate=True)
            except (binascii.Error, ValueError):
                return match[0]
            cid = 'nc-%s@inline' % hashlib.sha256(raw).hexdigest()[:24]
            images[cid] = (raw, match[3].lower().replace('jpg', 'jpeg'))
            return '%s%scid:%s%s' % (match[1], match[2], cid, match[2])

        body = DATA_IMAGE.sub(as_part, html.get_content())
        if not images:
            return
        html.set_content(body, subtype='html', charset='utf-8')
        for cid, (raw, subtype) in images.items():
            html.add_related(raw, 'image', subtype, cid='<%s>' % cid, disposition='inline',
                             filename='%s.%s' % (cid.split('@')[0], subtype))
