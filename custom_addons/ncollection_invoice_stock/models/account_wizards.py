# -*- coding: utf-8 -*-
"""The two account wizards that post invoices through the engine directly: stock follows after them."""
from odoo import models


class AccountValidateMove(models.TransientModel):
    _inherit = 'validate.account.move'

    def validate_move(self):
        res = super().validate_move()
        self.move_ids._nc_after_post()
        return res


class AccountMoveReversal(models.TransientModel):
    _inherit = 'account.move.reversal'

    def reverse_moves(self, is_modify=False):
        res = super().reverse_moves(is_modify=is_modify)
        self.new_move_ids._nc_after_post()
        return res
