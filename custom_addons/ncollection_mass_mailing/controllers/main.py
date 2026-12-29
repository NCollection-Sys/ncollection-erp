# -*- coding: utf-8 -*-
"""Unsubscribe from a mailing that reached someone only by inclusion (ncollection_mass_mailing).

Odoo's own step runs unchanged (the email is opted out of the mailing's lists). A person this mailing reached only
by inclusion is on none of those lists, so Odoo would record nothing; the refusal is recorded on their mailing
contacts (``_nc_record_refusal``) and every later inclusion respects it at send time (``_get_opt_out_list``).

The tracking picture of an individual e-mail (models/email_tracking.py); a campaign keeps Odoo's own."""
import base64

from werkzeug.exceptions import Unauthorized

from odoo import http
from odoo.http import Response, request
from odoo.tools import consteq

from odoo.addons.mass_mailing.controllers.main import MassMailController

PICTURE = base64.b64decode(b'R0lGODlhAQABAIAAANvf7wAAACH5BAEAAAAALAAAAAABAAEAAAICRAEAOw==')


class NcMassMailController(MassMailController):

    def _mailing_unsubscribe_from_list(self, mailing, document_id, email, hash_token):
        # the caller already checked the hash token of this mailing / document / email
        mailing.sudo()._nc_record_refusal(email)
        return super()._mailing_unsubscribe_from_list(mailing, document_id, email, hash_token)

    @http.route('/mail/track/nc/<int:track_id>/<string:token>/blank.gif', type='http', auth='public')
    def nc_track_individual_open(self, track_id, token, **post):
        Track = request.env['nc.email.track'].sudo()
        if not consteq(token, Track._nc_token(track_id)):
            raise Unauthorized()
        # not a HEAD probe, and not a signed-in user looking at their own Sent copy
        if request.httprequest.method == 'GET' and not request.session.uid:
            Track.browse(track_id).exists()._nc_set_opened()
        return Response(PICTURE, mimetype='image/gif')
