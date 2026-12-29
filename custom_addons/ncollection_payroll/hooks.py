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
    """OCA payroll's data makes uid 2 a Payroll MANAGER on install, and in a workspace uid 2 is the first Owner.

    Owner decision (2026-12-23): an Owner gets Officer (ncollection_core links it to the Owner role), Manager is given
    per person in Settings > Application Permissions. Runs when this module is installed, never on an upgrade.
    """
    admin = env.ref('base.user_admin', raise_if_not_found=False)
    if admin:
        admin.write({'group_ids': [(3, env.ref('payroll.group_payroll_manager').id)]})
    set_time_types(env)
