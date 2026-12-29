# -*- coding: utf-8 -*-


def set_time_types(env):
    """Odoo ships every time type at 100 %: unpaid days and days outside the contract are worth nothing here, and
    overtime comes on top of the salary. Only values still at Odoo's default are changed."""
    for name, field, value, untouched in (
            ('work_entry_type_unpaid_leave', 'amount_rate', 0.0, 1.0),
            ('hr_work_entry_type_out_of_contract', 'amount_rate', 0.0, 1.0),
            ('work_entry_type_overtime', 'is_extra_hours', True, False)):
        kind = env.ref('hr_work_entry.' + name, raise_if_not_found=False)
        if kind and kind[field] == untouched:
            kind[field] = value


def post_init_hook(env):
    """Every Owner is a Payroll Manager through the Owner role (ncollection_core.hooks, owner decision 2026-12-29)."""
    set_time_types(env)
