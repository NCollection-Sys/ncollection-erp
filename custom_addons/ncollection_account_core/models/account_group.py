# -*- coding: utf-8 -*-
"""R05 (release twelve): Account Groups the user builds and fills explicitly.

Why not Odoo's own ``account.group``: in Odoo 19 Community a native group is DEFINED by an account-code prefix range
(``code_prefix_start`` / ``code_prefix_end``), an account's ``group_id`` is computed from its code, and a group's
parent is computed from prefix nesting (read-only). Putting an EXISTING account into a group the user chooses would
therefore mean renumbering it - forbidden for posted accounts. So the explicit grouping lives here: a named,
ordered tree (``parent_id``) and one optional group per account (``account.account.nc_group_id``).

It is an organisational / reporting structure ONLY. A group posts nothing; moving an account between groups changes
no journal item, balance, account type, tax, fiscal country or reconciliation (the account record itself is not
touched beyond ``nc_group_id``). Odoo's native prefix groups keep working untouched.

Readers: the Chart of Accounts (grouped list), the Balance Sheet engine (ncollection_account_reports) and, through
it, the Summary dashboard - one hierarchy, one place.
"""
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError


class NcAccountGroup(models.Model):
    _name = 'ncollection.account.group'
    _description = 'Account Group'
    _parent_store = True
    _parent_name = 'parent_id'
    _order = 'complete_sequence, id'
    _rec_name = 'complete_name'

    name = fields.Char(required=True, translate=True)
    parent_id = fields.Many2one('ncollection.account.group', string='Parent Group', index=True, ondelete='restrict',
                                domain="[('company_id', '=', company_id), ('id', '!=', id)]")
    parent_path = fields.Char(index=True)
    child_ids = fields.One2many('ncollection.account.group', 'parent_id', string='Subgroups')
    sequence = fields.Integer(default=10)
    complete_name = fields.Char(compute='_compute_complete', store=True, recursive=True, string='Full Name')
    complete_sequence = fields.Char(compute='_compute_complete', store=True, recursive=True)
    company_id = fields.Many2one('res.company', required=True, index=True,
                                 default=lambda self: self.env.company.root_id)
    account_ids = fields.One2many('account.account', 'nc_group_id', string='Accounts')
    account_count = fields.Integer(compute='_compute_account_count')
    active = fields.Boolean(default=True)

    @api.depends('name', 'sequence', 'parent_id.complete_name', 'parent_id.complete_sequence')
    def _compute_complete(self):
        for group in self:
            own_seq = '%06d' % max(group.sequence or 0, 0)
            if group.parent_id:
                group.complete_name = '%s / %s' % (group.parent_id.complete_name, group.name)
                group.complete_sequence = '%s.%s' % (group.parent_id.complete_sequence, own_seq)
            else:
                group.complete_name = group.name
                group.complete_sequence = own_seq

    def _compute_account_count(self):
        counts = dict(self.env['account.account'].with_context(active_test=False)._read_group(
            [('nc_group_id', 'in', self.ids)], ['nc_group_id'], ['__count']))
        for group in self:
            group.account_count = counts.get(group, 0)

    @api.constrains('parent_id')
    def _check_parent(self):
        if self._has_cycle():
            raise ValidationError(self.env._("A group cannot be inside itself or one of its own subgroups."))
        for group in self.filtered('parent_id'):
            if group.parent_id.company_id != group.company_id:
                raise ValidationError(self.env._("A subgroup must belong to the same company as its parent."))

    _name_unique = models.Constraint('UNIQUE(company_id, parent_id, name)',
                                     'A group with this name already exists at this level.')

    def unlink(self):
        if self.with_context(active_test=False).account_ids:
            raise UserError(self.env._(
                "Move the accounts of %(groups)s to another group (or to no group) before deleting it.",
                groups=', '.join(self.filtered('account_ids').mapped('complete_name'))))
        return super().unlink()

    def action_nc_new_account(self):
        """Create an account directly inside this group (the account form, the group preset)."""
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'account.account', 'view_mode': 'form',
                'views': [(False, 'form')], 'target': 'current',
                'context': {'default_nc_group_id': self.id}}

    def action_nc_open_accounts(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': self.complete_name, 'res_model': 'account.account',
                'view_mode': 'list,form', 'domain': [('nc_group_id', 'child_of', self.id)],
                'context': {'default_nc_group_id': self.id}}

    @api.model
    def _nc_tree_for(self, accounts):
        """{account_id: [root, ..., own group]} - the chain of groups each account sits in (empty: no group)."""
        chains = {}
        for account in accounts:
            chain = []
            group = account.nc_group_id
            while group:
                chain.insert(0, group)
                group = group.parent_id
            chains[account.id] = chain
        return chains


class AccountAccountNcGroup(models.Model):
    _inherit = 'account.account'

    nc_group_id = fields.Many2one('ncollection.account.group', string='Account Group', index='btree_not_null',
                                  ondelete='restrict', tracking=True,
                                  help="Where this account appears in the Chart of Accounts, the Balance Sheet and "
                                       "the Summary. Reporting only: it never changes a journal item or a balance.")
    nc_group_top_id = fields.Many2one('ncollection.account.group', string='Main Group',
                                      compute='_compute_nc_group_top', store=True, index='btree_not_null')

    @api.depends('nc_group_id', 'nc_group_id.parent_path')
    def _compute_nc_group_top(self):
        for account in self:
            path = account.nc_group_id.parent_path or ''
            top = path.split('/')[0] if path else ''
            account.nc_group_top_id = int(top) if top.isdigit() else False

    @api.constrains('nc_group_id', 'company_ids')
    def _check_nc_group_company(self):
        for account in self.filtered('nc_group_id'):
            roots = account.company_ids.root_id
            if account.nc_group_id.company_id not in roots:
                raise ValidationError(self.env._(
                    "The account group %(group)s belongs to another company than the account %(account)s.",
                    group=account.nc_group_id.complete_name, account=account.display_name))
