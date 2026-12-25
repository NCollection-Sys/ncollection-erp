# -*- coding: utf-8 -*-
"""Correct and resubmit a REFUSED e-invoice.

An accredited provider's answer to a refusal is "fix the document and send a new one" (A-Cube, document lifecycle;
Peppol MLS ``RE`` is final for the transmission it is about). A submitted document is immutable, so nothing here edits
it: the correction is a NEW e-invoice record of the same accounting document, one revision higher, with its own UUID,
its own XML and its own official validation. The refused record keeps its XML, findings, provider events and history,
and the two point at each other.

When it is allowed, all enforced here and not only by the button:

* the document was really refused (``needs_correction``): never while an answer is outstanding or unknown, because the
  provider may hold the first one and a second would be a duplicate fiscal document;
* nothing has replaced it yet. ``UNIQUE(move_id, revision)`` makes a double click or two users give ONE correction.

The accounting document itself may be corrected too (``account.move.button_draft``), see models/account_move.py.
"""

import psycopg2

from odoo import models
from odoo.exceptions import AccessError, UserError

from ..lib.identity import FLAG_ORDER
from .guards import without_unsafe_defaults

USER_GROUP = 'ncollection_uae_einvoicing.group_einvoice_user'
# what the user chose for the refused document and would otherwise type again
CARRIED = tuple('flag_' + name for name in FLAG_ORDER) + (
    'buyer_not_onboarded',
    'billing_frequency',
    'invoice_note',
    'period_start',
    'period_end',
    'beneficiary_id',
    'principal_id',
    'credit_reason',
    'payment_means_override',
    'retention_class',
    'retention_anchor_date',
)


class EInvoiceCorrection(models.Model):
    _inherit = 'ncollection.einvoice'

    def action_correct_and_resubmit(self):
        """Open the correction of this refused e-invoice, creating it on the first call."""
        self.ensure_one()
        self._nc_require_usable()
        if not self.env.user.has_group(USER_GROUP):
            raise AccessError(self.env._("Only a UAE e-invoicing user can correct an e-invoice."))
        correction = self.superseded_by_id or self._nc_create_correction()
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._('UAE e-invoice'),
            'res_model': 'ncollection.einvoice',
            'res_id': correction.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def _nc_create_correction(self):
        self.ensure_one()
        if not self.needs_correction:
            raise UserError(self.env._("Only an e-invoice that was refused can be corrected and submitted again."))
        if self.move_id.state != 'posted':
            raise UserError(self.env._("Post the corrected accounting document before preparing its e-invoice again."))
        # the caller's context must not reach the engine: ``default_local_state`` and the like would forge the
        # correction
        refused = without_unsafe_defaults(self, ()).sudo()
        if (refused.submission_state == 'permanent_failure'
                and self.env['ncollection.einvoice.submission.send']._nc_open_since(refused.current_submission_id)):
            raise UserError(self.env._(
                "Whether the ASP holds this document is not known yet. Restart the submission: the ASP is asked "
                "first."))
        values = {name: refused[name] for name in CARRIED}
        values.update(
            move_id=refused.move_id.id,
            revision=refused.revision + 1,
            supersedes_id=refused.id,
            advance_move_ids=[(6, 0, refused.advance_move_ids.ids)],
        )
        try:
            with self.env.cr.savepoint():
                correction = refused.create(values)
        except psycopg2.errors.UniqueViolation:
            raise UserError(self.env._("Another user has just started this correction. Reload the page.")) from None
        for line in refused.line_ids.filtered(lambda item: item.move_line_id.move_id == refused.move_id):
            refused.env['ncollection.einvoice.line'].create({
                'einvoice_id': correction.id,
                'move_line_id': line.move_line_id.id,
                'sequence': line.sequence,
                'adjustment': line.adjustment,
                'reason_code': line.reason_code,
                'reason': line.reason,
            })
        refused.write({'superseded_by_id': correction.id})
        refused.submission_ids.write({'superseded': True})  # its number is free for the correction
        refused._log('superseded', 'corrected by %s (revision %d)' % (correction.name, correction.revision))
        correction._log('corrects', '%s (UUID %s)' % (refused.name, refused.uuid))
        return correction
