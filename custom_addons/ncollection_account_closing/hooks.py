# -*- coding: utf-8 -*-


def post_init_hook(env):
    """The reminder levels ship for the first company; the others start with a copy of them."""
    env['res.company'].search([])._nc_default_followup_levels()
