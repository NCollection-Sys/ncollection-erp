# -*- coding: utf-8 -*-
from odoo import fields, models

_PAYROLL = 'payroll.group_payroll_manager,hr.group_hr_manager'   # not every officer (confidentiality)


class HrVersion(models.Model):
    _inherit = 'hr.version'

    # salary components are confidential: payroll / HR managers only (the field-level group is enforced by the ORM)
    nc_housing_allowance = fields.Monetary('Housing allowance', groups=_PAYROLL, tracking=True)
    nc_transport_allowance = fields.Monetary('Transport allowance', groups=_PAYROLL, tracking=True)
    nc_other_allowance = fields.Monetary('Other allowance', groups=_PAYROLL, tracking=True)
