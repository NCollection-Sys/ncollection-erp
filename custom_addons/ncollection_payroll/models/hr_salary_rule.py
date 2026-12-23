# -*- coding: utf-8 -*-
"""Salary-rule expressions are CODE, and code belongs to the platform administrator.

OCA's ``hr.salary.rule`` evaluates five text fields with ``safe_eval`` over live records (``employee``, ``payslip``):
an expression can reach ``record.env`` and ``sudo()``. Odoo gives the same power, server actions, to
``base.group_system`` only. A Payroll Manager - every Owner since REQ-007 - is not that role, so writing such a text
would be a way around the Owner's limits (Option A) and the licence.

So a user without ``base.group_system`` may set these fields only to something that adds no new code: empty, a number,
the field's own default, or the exact text another existing rule already carries (duplicating a structure). Everything
that is data stays theirs: fixed amounts, percentages, ranges, categories, accounts, sequence, active.
"""
import re

from odoo import api, models
from odoo.exceptions import AccessError

EXPRESSIONS = ('amount_python_compute', 'condition_python', 'condition_range', 'quantity', 'amount_percentage_base')
NUMBER = re.compile(r'[-+]?\d+(\.\d*)?')


class HrSalaryRule(models.Model):
    _inherit = 'hr.salary.rule'

    @api.model
    def _nc_may_write_code(self):
        # hr.payslip.line copies this model (prototype inheritance): its texts are a copy of the rule's, written by
        # compute_sheet and never evaluated, so only the rules themselves are guarded
        return self._name != 'hr.salary.rule' or self.env.su or self.env.user.has_group('base.group_system')

    @api.model
    def _nc_known_expression(self, name, value, exclude=()):
        text = str(value or '').strip()
        if not text:
            return True
        if NUMBER.fullmatch(text):
            return True
        default = self._fields[name].default
        if default and str(default(self) or '').strip() == text:
            return True
        rules = self.sudo().with_context(active_test=False).search([('id', 'not in', list(exclude))])
        return any((rule[name] or '').strip() == text for rule in rules)

    @api.model
    def _nc_refuse_code(self, name):
        raise AccessError(self.env._(
            '"%s" of a salary rule is program code: only the platform administrator can write a new expression. '
            'Use a fixed amount or a percentage, or duplicate an existing rule.',
            self._fields[name]._description_string(self.env)))

    @api.model_create_multi
    def create(self, vals_list):
        rules = super().create(vals_list)
        if not self._nc_may_write_code():
            # the created row is read, not vals: a value may also come from the client's default_* context
            for rule in rules.sudo():
                for name in EXPRESSIONS:
                    if not self._nc_known_expression(name, rule[name], exclude=rules.ids):
                        self._nc_refuse_code(name)
        return rules

    def write(self, vals):
        if not self._nc_may_write_code():
            for name in EXPRESSIONS:
                if name in vals and not self._nc_known_expression(name, vals[name]):
                    self._nc_refuse_code(name)
        return super().write(vals)
