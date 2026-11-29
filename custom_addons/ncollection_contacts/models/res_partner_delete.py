# -*- coding: utf-8 -*-
"""Deleting contacts: Odoo's own rules, with a clear refusal instead of a database error.

Who may delete is Odoo's own ACL: ``base.group_partner_manager`` ("Contact Creation") is the only holder of
``res.partner`` unlink; the tenant Owner implies it (``ncollection_core`` ROLE_IMPLICATIONS). Record rules (company)
still apply, so a contact of a company the user does not work in is refused by Odoo itself.

What may be deleted is decided by the data. A contact that any record still REQUIRES (a many2one to ``res.partner``
with ``ondelete='restrict'``: invoices, journal items, payments, bank transactions, users, companies, ...) is refused
BEFORE the database refuses it, naming the kind of record and offering Archive. Nothing is forced: no foreign key is
bypassed, no linked record is changed. The existence check reads as superuser (count only, nothing returned) so a
record of another company the user cannot see still blocks the deletion.
"""
from odoo import _, models
from odoo.exceptions import UserError


class ResPartner(models.Model):
    _inherit = 'res.partner'

    def _nc_delete_blockers(self):
        """Descriptions of the kinds of records that require one of these contacts (empty: deletable)."""
        blockers = set()
        if not self.ids:
            return blockers
        for model in self.env.values():
            if model._abstract or model._transient or not model._auto:
                continue
            for field in model._fields.values():
                if (field.type != 'many2one' or field.comodel_name != 'res.partner' or not field.store
                        or field.ondelete != 'restrict' or field.inherited):
                    continue
                if model._name == 'res.partner' and field.name == 'commercial_partner_id':
                    continue  # self-reference, recomputed by Odoo
                domain = [(field.name, 'in', self.ids)]
                if model._name == 'res.partner':
                    domain.append(('id', 'not in', self.ids))
                if model.sudo().with_context(active_test=False).search_count(domain, limit=1):
                    blockers.add(model._description or model._name)
        return blockers

    def unlink(self):
        if not self.env.su:
            self.check_access('unlink')            # Odoo's own ACL + company rules first: never a hint otherwise
            blockers = self._nc_delete_blockers()
            if blockers:
                raise UserError(_(
                    "These contacts cannot be deleted: they are still used by %(records)s. Records that keep "
                    "accounting or historical links are never removed. Archive the contacts instead (Actions > "
                    "Archive): they disappear from lists and choices, and their history stays intact.",
                    records=', '.join(sorted(blockers)),
                ))
        return super().unlink()
