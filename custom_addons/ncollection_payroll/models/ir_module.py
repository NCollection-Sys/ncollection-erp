from odoo import models

# OCA ships the Arabic application name "الأجور"; the owner's name is "الرواتب". OCA's privilege record is noupdate, so
# Odoo's translation import never overwrites it; and when several modules install at once OCA's file can win over ours
# for the root menu too. So after each translation load both are renamed, only while they still carry OCA's own value
# (a name a tenant changed is left alone).
OCA_AR = ('الأجور', 'Payroll')
NC_AR = 'الرواتب'


class IrModuleModule(models.Model):
    _inherit = 'ir.module.module'

    def _load_module_terms(self, modules, langs, overwrite=False):
        res = super()._load_module_terms(modules, langs, overwrite=overwrite)
        changed = False
        for xmlid in ('payroll.res_groups_privilege_payroll', 'payroll.payroll_menu_root'):
            record = self.env.ref(xmlid, raise_if_not_found=False)
            for lang in langs:
                if record and lang.startswith('ar') and record.with_context(lang=lang).name in OCA_AR:
                    record.sudo().with_context(lang=lang).name = NC_AR
                    changed = True
        if changed and 'ncollection.permission.profile' in self.env:
            self.env['ncollection.permission.profile'].sudo()._nc_refresh_names()
        return res
