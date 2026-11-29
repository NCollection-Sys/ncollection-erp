# -*- coding: utf-8 -*-
"""Unsubscribe from a mailing that reached someone only by inclusion (ncollection_mass_mailing).

Odoo's own step runs unchanged (the email is opted out of the mailing's lists). A person this mailing reached only
by inclusion is on none of those lists, so Odoo would record nothing; the refusal is recorded on their mailing
contacts (``_nc_record_refusal``) and every later inclusion respects it at send time (``_get_opt_out_list``)."""
from odoo.addons.mass_mailing.controllers.main import MassMailController


class NcMassMailController(MassMailController):

    def _mailing_unsubscribe_from_list(self, mailing, document_id, email, hash_token):
        # the caller already checked the hash token of this mailing / document / email
        mailing.sudo()._nc_record_refusal(email)
        return super()._mailing_unsubscribe_from_list(mailing, document_id, email, hash_token)
