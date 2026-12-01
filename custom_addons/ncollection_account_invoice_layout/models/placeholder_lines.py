# -*- coding: utf-8 -*-
"""Requirement 09: a NEW invoice opens with N real, editable invoice lines.

The earlier version drew N decorative ``<tr>`` filler rows: clicking one ran "Add a line", so the user still added
every line. Now the lines are REAL one2many records of Odoo's own editor (product search, account, taxes, onchanges,
duplicate, delete, reorder, keyboard navigation are Odoo's):

* the NEW form (``line_tools.js``) adds N lines through the list's own ``addNewRecord`` - the very call "Add a
  line" makes, one onchange each with the parent's values - with ``default_nc_placeholder`` in their context. An API
  ``create`` or an import never goes through the form, so it never receives lines it did not send.
* Nothing is decided for them: product, account, price and taxes are whatever Odoo's own computes give a line with
  no product (the journal's account and its default taxes, unit price 0), exactly as "Add a line" would.
* Any user edit of a line clears its flag (``line_tools.js`` patches ``Record.update``; a pure resequence does not
  count as an edit).
* On ``create`` / ``write`` of the move, a line still flagged AND without a product is dropped from the commands
  before anything is stored: no line, no journal item, no tax line, no total, nothing printed. A line the user typed
  into is never dropped, even if incomplete.
"""
from odoo import Command, api, fields, models


class AccountMoveLinePlaceholder(models.Model):
    _inherit = 'account.move.line'

    nc_placeholder = fields.Boolean(
        store=False, string='Untouched default line',
        help="A default empty line nobody typed into: it is discarded when the document is saved.")


class AccountMovePlaceholder(models.Model):
    _inherit = 'account.move'

    @api.model
    def _nc_drop_placeholders(self, vals):
        if vals.get('move_type', self.env.context.get('default_move_type', 'out_invoice')) == 'entry':
            return vals                                  # journal entries never carry default lines
        for key in ('invoice_line_ids',):
            commands = vals.get(key)
            if not isinstance(commands, (list, tuple)):
                continue
            kept = []
            for command in commands:
                if isinstance(command, (list, tuple)) and len(command) == 3 and command[0] == Command.CREATE \
                        and isinstance(command[2], dict):
                    line = dict(command[2])
                    if line.pop('nc_placeholder', False) and not line.get('product_id'):
                        continue                          # untouched default line: never stored
                    command = (command[0], command[1], line)
                kept.append(command)
            vals[key] = kept
        return vals

    @api.model_create_multi
    def create(self, vals_list):
        return super().create([self._nc_drop_placeholders(dict(vals)) for vals in vals_list])

    def write(self, vals):
        return super().write(self._nc_drop_placeholders(dict(vals)))
