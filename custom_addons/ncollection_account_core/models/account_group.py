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


# ---------------------------------------------------------------------- R01: the Chart of Accounts as a tree
# Odoo's own grouping of account types into the five statement categories (account.account.internal_group)
_CATEGORY_ORDER = ['asset', 'liability', 'equity', 'income', 'expense', 'off']


class AccountAccountNcTree(models.Model):
    _inherit = 'account.account'

    @api.model
    def nc_coa_tree(self):
        """The Chart of Accounts of the CURRENT company as a hierarchy, read as the user (record rules decide which
        accounts and groups appear). Presentation only: nothing is written, no balance is read.

        Levels, from the top: the statement category (Odoo's ``internal_group``: Assets, Liabilities, Equity,
        Income, Expenses, Off-Balance) -> the account's REAL group chain -> the account. The chain is the explicit
        NCollection Account Group of the account (``nc_group_id`` and its parents) when it has one, else Odoo's own
        account group (``group_id``, defined by the chart's code-prefix ranges, and its parents). No group is ever
        inferred from a code digit, and no posting account becomes a parent: groups only hold accounts."""
        Account = self.with_company(self.env.company)
        accounts = Account.search([('company_ids', 'in', self.env.company.ids)], order='code, id')
        types = dict(self._fields['account_type']._description_selection(self.env))
        categories = dict(self._fields['internal_group']._description_selection(self.env)) \
            if 'internal_group' in self._fields else {}
        nodes = {}          # key -> node
        roots = []

        def node(key, label, kind, parent, sequence, res_id=False, model=False):
            if key not in nodes:
                nodes[key] = {'key': key, 'label': label, 'kind': kind, 'children': [], 'sequence': sequence,
                              'res_id': res_id, 'model': model, 'count': 0}
                (parent['children'] if parent else roots).append(nodes[key])
            return nodes[key]

        for account in accounts:
            category = account.internal_group if 'internal_group' in account._fields else 'other'
            cat_seq = _CATEGORY_ORDER.index(category) if category in _CATEGORY_ORDER else 99
            parent = node('cat:%s' % category, categories.get(category, category or ''), 'category', None,
                          (cat_seq, ''))
            chain = []
            if account.nc_group_id:
                group = account.nc_group_id
                while group:
                    chain.insert(0, ('nc', group, group.name, (group.sequence, group.name or '')))
                    group = group.parent_id
            elif account.group_id:
                group = account.group_id
                while group:
                    chain.insert(0, ('odoo', group, group.name,
                                     (0, group.code_prefix_start or '', group.name or '')))
                    group = group.parent_id
            for source, group, name, seq in chain:
                label = name if source == 'nc' else '%s %s' % (group.code_prefix_start or '', name or '')
                parent = node('%s:%s:%s' % (category, source, group.id), label.strip(),
                              'group' if source == 'nc' else 'native_group', parent, seq, group.id,
                              'ncollection.account.group' if source == 'nc' else 'account.group')
            parent['children'].append({
                'key': 'acc:%s' % account.id, 'kind': 'account', 'res_id': account.id, 'model': 'account.account',
                'code': account.code or '', 'label': account.name or '', 'type': types.get(account.account_type, ''),
                'group': account.nc_group_id.complete_name or account.group_id.display_name or '',
                'reconcile': account.reconcile, 'currency': account.currency_id.name or '',
                'sequence': (1, account.code or '', account.name or ''), 'children': [],
            })

        def finish(items):
            items.sort(key=lambda item: (item['kind'] == 'account', item['sequence']))
            total = 0
            for item in items:
                if item['kind'] == 'account':
                    total += 1
                else:
                    item['count'] = finish(item['children'])
                    total += item['count']
                item.pop('sequence', None)
            return total

        finish(roots)
        return {'roots': roots, 'company': self.env.company.display_name, 'total': len(accounts)}

    def nc_move_to_group(self, group_id):
        """Move these accounts to another explicit Account Group (or none). Only ``nc_group_id`` changes: the
        account's code, type, balance and journal items are untouched. Odoo's own write ACL / rules / the company
        constraint decide whether it is allowed."""
        group = self.env['ncollection.account.group'].browse(group_id).exists() if group_id else \
            self.env['ncollection.account.group']
        if group_id and not group:
            raise UserError(self.env._("That account group no longer exists."))
        self.write({'nc_group_id': group.id or False})
        return True
