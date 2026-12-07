# -*- coding: utf-8 -*-
"""Requirement 04: Manage Columns on every list screen (registers, transaction lists, journal items...) and on the
financial report viewer - ONE preference model, ONE resolution rule.

A preference = (company, user, list key): the column ORDER, the HIDDEN columns and optional WIDTHS (px) of one list.
``user_id`` empty = the company default (only a Workspace Administrator sets it); a user's own row overrides it;
neither = the screen's own arrangement. Only column NAMES and integers are stored - presentation metadata, never
data: the screen arranges only the columns the server already sent it (a field the user may not read is removed from
the view before it reaches the browser, so choosing columns can never reveal one).

List key: ``<model>|<screen>`` (``<screen>`` = the action, or ``report:<report model>`` for the report viewer), built
by the client; the model part is validated, so a key cannot name a model that does not exist.
"""
import json

from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError

ADMIN_GROUP = 'ncollection_core.group_tenant_admin'


class ListColumnPref(models.Model):
    _name = 'ncollection.list.column.pref'
    _description = 'Column arrangement of a list'
    _order = 'company_id, user_id, list_key'

    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company, index=True,
                                 ondelete='cascade')
    user_id = fields.Many2one('res.users', index=True, ondelete='cascade', help="Empty = the company default.")
    list_key = fields.Char(required=True, index=True)
    column_order = fields.Char(help="Comma-separated column names, start to end.")
    column_hidden = fields.Char(help="Comma-separated column names to hide.")
    column_widths = fields.Char(help="JSON {column: width in px}.")
    column_frozen = fields.Char(
        help="Comma-separated column names kept visible while scrolling sideways (shown first).")
    text_mode = fields.Selection([("truncate", "Truncate"), ("wrap", "Wrap")],
                                 help="How long text is shown in this list. Empty = the screen's own way (truncate).")

    _unique_pref = models.Constraint('unique(company_id, user_id, list_key)',
                                     'There is already an arrangement for this company, user and list.')

    # ------------------------------------------------------------------ validation
    @api.model
    def _nc_check_key(self, list_key):
        if not isinstance(list_key, str) or not 3 <= len(list_key) <= 200 or '|' not in list_key:
            raise ValidationError(self.env._("Unknown list."))
        model = list_key.split('|', 1)[0]
        if model not in self.env:
            raise ValidationError(self.env._("Unknown list."))
        return model

    @api.model
    def _nc_clean_names(self, names):
        out = []
        for name in names or []:
            if isinstance(name, str) and name and len(name) <= 64 and all(c.isalnum() or c in '_.~' for c in name) \
                    and name not in out:
                out.append(name)
        return out[:200]

    @api.model
    def _nc_clean_widths(self, widths):
        clean = {}
        for name, width in (widths or {}).items():
            if name in self._nc_clean_names([name]) and isinstance(width, (int, float)) and 40 <= width <= 1200:
                clean[name] = int(width)
        return clean

    @staticmethod
    def _nc_split(value):
        return [part for part in (value or '').split(',') if part]

    # ------------------------------------------------------------------ API used by the list renderer / report viewer
    @api.model
    def nc_get(self, list_key):
        self._nc_check_key(list_key)
        domain = [('company_id', '=', self.env.company.id), ('list_key', '=', list_key)]
        mine = self.search(domain + [('user_id', '=', self.env.uid)], limit=1)
        company = self.sudo().search(domain + [('user_id', '=', False)], limit=1)
        chosen = mine or company
        try:
            widths = json.loads(chosen.column_widths or '{}')
        except ValueError:
            widths = {}
        return {
            'order': self._nc_split(chosen.column_order),
            'hidden': self._nc_split(chosen.column_hidden),
            'widths': widths if isinstance(widths, dict) else {},
            'frozen': self._nc_split(chosen.column_frozen),
            'text_mode': chosen.text_mode or 'truncate',
            'source': 'user' if mine else ('company' if company else 'view'),
            'can_company': self.env.user.has_group(ADMIN_GROUP),
        }

    @api.model
    def nc_save(self, list_key, order, hidden, widths=None, scope='user', frozen=None, text_mode=None):
        """``frozen`` / ``text_mode`` = None keep what is stored (callers that predate them are unchanged)."""
        self._nc_check_key(list_key)
        values = {
            'column_order': ','.join(self._nc_clean_names(order)),
            'column_hidden': ','.join(self._nc_clean_names(hidden)),
            'column_widths': json.dumps(self._nc_clean_widths(widths)),
        }
        if frozen is not None:
            values['column_frozen'] = ','.join(self._nc_clean_names(frozen)[:6])
        if text_mode is not None:
            values['text_mode'] = text_mode if text_mode in ('truncate', 'wrap') else False
        Pref = self
        if scope == 'company':
            if not self.env.user.has_group(ADMIN_GROUP):
                raise AccessError(self.env._("Only a workspace administrator can set the company's columns."))
            user_id = False
            Pref = self.sudo()      # the company row is shared: written for everyone, after the check above
        else:
            user_id = self.env.uid
        domain = [('company_id', '=', self.env.company.id), ('list_key', '=', list_key), ('user_id', '=', user_id)]
        record = Pref.search(domain, limit=1)
        if record:
            record.write(values)
        else:
            Pref.create(dict(values, company_id=self.env.company.id, list_key=list_key, user_id=user_id))
        return self.nc_get(list_key)

    @api.model
    def nc_reset(self, list_key, scope='user'):
        """Reset: the user's own arrangement (back to the company default / the screen); ``scope=company`` also drops
        the company default (Workspace Administrator)."""
        self._nc_check_key(list_key)
        if scope == 'company' and not self.env.user.has_group(ADMIN_GROUP):
            raise AccessError(self.env._("Only a workspace administrator can reset the company's columns."))
        domain = [('company_id', '=', self.env.company.id), ('list_key', '=', list_key)]
        self.search(domain + [('user_id', '=', self.env.uid)]).unlink()
        if scope == 'company':
            self.sudo().search(domain + [('user_id', '=', False)]).unlink()
        return self.nc_get(list_key)
