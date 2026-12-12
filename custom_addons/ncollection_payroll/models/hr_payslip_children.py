# -*- coding: utf-8 -*-
"""A payslip's figures live in its lines, inputs and worked days: writing one is writing the payslip.
Once the payslip is frozen (batch submitted / approved, payslip confirmed / cancelled) they cannot be
created, changed or deleted directly either, by form, RPC or import (security review HIGH 1)."""
from odoo import api, models


class _NcFrozenChild(models.AbstractModel):
    _name = 'ncollection.payroll.frozen.child'
    _description = 'Payslip figure guarded by the payslip freeze'
    _nc_slip_field = 'payslip_id'

    def _nc_slips(self, vals_list=None):
        slips = self.mapped(self._nc_slip_field)
        ids = [v.get(self._nc_slip_field) for v in vals_list or [] if v.get(self._nc_slip_field)]
        return slips | self.env['hr.payslip'].browse(ids)

    @api.model_create_multi
    def create(self, vals_list):
        self._nc_slips(vals_list)._nc_check_not_frozen()
        return super().create(vals_list)

    def write(self, vals):
        self._nc_slips([vals])._nc_check_not_frozen()
        return super().write(vals)

    def unlink(self):
        self._nc_slips()._nc_check_not_frozen()
        return super().unlink()


class HrPayslipInput(models.Model):
    _name = 'hr.payslip.input'
    _inherit = ['hr.payslip.input', 'ncollection.payroll.frozen.child']


class HrPayslipWorkedDays(models.Model):
    _name = 'hr.payslip.worked_days'
    _inherit = ['hr.payslip.worked_days', 'ncollection.payroll.frozen.child']


class HrPayslipLineFrozen(models.Model):
    _name = 'hr.payslip.line'
    _inherit = ['hr.payslip.line', 'ncollection.payroll.frozen.child']
    _nc_slip_field = 'slip_id'
