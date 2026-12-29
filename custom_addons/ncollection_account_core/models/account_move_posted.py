# -*- coding: utf-8 -*-
"""One place to act when a document has just been posted, whichever way it was posted (Confirm, the list's Validate,
the auto-post job, a payment, an import). The accounting engine's own ``_post`` is never overridden (FPA §4/§6,
TestEngineBoundary): posting is Odoo writing ``state = posted``, and the hook runs right after that write."""
from odoo import models


class AccountMove(models.Model):
    _inherit = 'account.move'

    def write(self, vals):
        entering = self.filtered(lambda m: m.state != 'posted') if vals.get('state') == 'posted' else self.browse()
        result = super().write(vals)
        if entering:
            entering._nc_on_posted()
        return result

    def _nc_on_posted(self):
        """Extension point: ``self`` has just been posted. Never change the amounts of ``self`` here."""
