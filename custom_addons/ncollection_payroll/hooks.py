# -*- coding: utf-8 -*-


def post_init_hook(env):
    """OCA payroll's data makes uid 2 a Payroll MANAGER on install, and in a workspace uid 2 is the first Owner.

    Owner decision (2026-12-23): an Owner gets Officer (ncollection_core links it to the Owner role), Manager is given per
    person in Settings > Application Permissions. Runs on installation only, so a level given later is never taken away.
    """
    admin = env.ref('base.user_admin', raise_if_not_found=False)
    if admin:
        admin.write({'group_ids': [(3, env.ref('payroll.group_payroll_manager').id)]})
