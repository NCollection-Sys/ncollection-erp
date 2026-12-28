# -*- coding: utf-8 -*-
from odoo import fields, models


class HrLeaveType(models.Model):
    _inherit = 'hr.leave.type'

    nc_sick_leave = fields.Boolean(
        'Sick leave paid by tiers',
        help="Payroll pays the days of this type by the legal tiers of the company's country (for example full pay, "
             "then half pay, then no pay), counted over the calendar year. Without tiers for the country the days stay "
             "fully paid.")
