# -*- coding: utf-8 -*-
"""UAE payroll on an installed database: the gratuity moves to the End of service category (a child of Allowance, so
gross and net are the same) and the pension rules join the UAE structure. They only touch citizens of the UAE; their
parameters are unverified, so a batch that uses them cannot be approved before somebody checks them."""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {'active_test': False})
    ref = env.ref
    gratuity = ref('ncollection_payroll_uae.rule_gratuity', raise_if_not_found=False)
    if gratuity and gratuity.category_id == ref('ncollection_payroll.cat_alw'):
        gratuity.category_id = ref('ncollection_payroll.cat_eos')
    structure = ref('ncollection_payroll_uae.structure_uae', raise_if_not_found=False)
    if structure:
        structure.rule_ids = [(4, ref('ncollection_payroll.' + name).id)
                              for name in ('rule_insurance_employee', 'rule_insurance_employer')]
