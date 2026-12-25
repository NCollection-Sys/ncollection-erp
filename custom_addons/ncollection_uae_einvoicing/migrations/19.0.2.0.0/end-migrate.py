# -*- coding: utf-8 -*-
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """At the END: every provider module is loaded, so a connection can say what it is. No network, no new sending."""
    env = api.Environment(cr, SUPERUSER_ID, {'lang': None})
    env['ncollection.einvoice.provider']._nc_adopt_legacy()
