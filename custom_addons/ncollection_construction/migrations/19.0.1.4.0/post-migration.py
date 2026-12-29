# -*- coding: utf-8 -*-
"""Owner decision 2026-12-29: every company starts with full rights, so *Separate construction duties* is a choice and
starts switched off. It was on by default, never a company's own choice. No document is changed."""


def migrate(cr, version):
    if version:
        cr.execute("UPDATE res_company SET nc_construction_segregation = FALSE WHERE nc_construction_segregation")
