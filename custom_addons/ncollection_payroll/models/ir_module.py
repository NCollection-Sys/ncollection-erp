from odoo import models

# OCA ships the Arabic application name "الأجور"; the owner's name is "الرواتب". OCA's privilege record is noupdate, so
# Odoo's translation import never overwrites it: rename it after each translation load, only while it still carries
# OCA's own value (a name a tenant changed is left alone).
OCA_AR = ('الأجور', 'Payroll')
NC_AR = 'الرواتب'


class IrModuleModule(models.Model):
    _inherit = 'ir.module.module'

    def _load_module_terms(self, modules, langs, overwrite=False):
        res = super()._load_module_terms(modules, langs, overwrite=overwrite)
        privilege = self.env.ref('payroll.res_groups_privilege_payroll', raise_if_not_found=False)
        changed = False
        for lang in langs:
            if privilege and lang.startswith('ar') and privilege.with_context(lang=lang).name in OCA_AR:
                privilege.sudo().with_context(lang=lang).name = NC_AR
                changed = True
        if changed and 'ncollection.permission.profile' in self.env:
            self.env['ncollection.permission.profile'].sudo()._nc_refresh_names()
        return res
