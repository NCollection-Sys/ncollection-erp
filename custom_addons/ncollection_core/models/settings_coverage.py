# -*- coding: utf-8 -*-
"""Settings coverage: does a workspace administrator really get EVERY setting of every installed app?

Discovered from Odoo's own settings form (``res.config.settings``, every module's inherited view, combined), never
from a list of ours - so a module installed or updated later is measured the same way:

* applicable: each ``<setting>`` of each ``<app>`` of the combined form (before any ``groups`` is applied), with the
  fields and the buttons it holds;
* available: the same setting in the form AS THE USER (``get_views`` removes what the user's groups do not allow),
  with every field AND every button still there - a setting whose only button was removed is not usable;
* editable: available, and holding a field that is neither an app switch (``module_*``) nor platform-protected
  (module_settings.PROTECTED);
* save / reload (optional): each editable boolean / selection field is changed AS THE USER exactly as the page does
  it (open the form, change it - with the companion fields of the same setting when the change alone does nothing -,
  Save, open the form again on the same record selectors, e.g. the same Point of Sale), inside a savepoint that is
  ALWAYS rolled back.

Something the user does not get is "justified" only for a documented reason (JUSTIFIED below); anything else is
missing and fails the coverage. Used by the tests, by ``scripts/dev/settings_coverage.py`` (all databases) and by the
release checks after an install / upgrade, so a missing Settings page cannot pass silently again.
"""
from lxml import etree

from odoo import api, models

from .module_settings import PROTECTED

# groups whose settings a workspace administrator may legitimately not get, and why
JUSTIFIED = {
    'base.group_no_one': 'developer mode only (technical, hidden by Odoo from every non-debug user)',
    'base.group_system': 'platform administrator (system-wide, not one workspace)',
    'base.group_multi_company': 'multi-company is off (platform-protected)',
    'mail.group_mail_template_editor': 'dynamic template code (QWeb / inline expressions) is withheld from workspace '
                                       'administrators by the security design (role_groups.xml, ARCHITECTURE_SECURITY)',
    'base.group_erp_manager': "Odoo's Access Rights group, withheld from the Owner by Option A (least privilege; "
                              "ARCHITECTURE_SECURITY 4.4)",
}


class SettingsCoverage(models.AbstractModel):
    _name = 'ncollection.settings.coverage'
    _description = 'Settings coverage check'

    @api.model
    def _nc_settings_of(self, arch):
        """{app: {'string', 'settings': {key: {'fields', 'buttons', 'groups', 'string'}}}} of a settings arch."""
        root = etree.fromstring(arch) if isinstance(arch, (str, bytes)) else arch
        apps = {}
        for app in root.iter('app'):
            name = app.get('name')
            info = apps.setdefault(name, {'string': app.get('string') or name, 'settings': {}})
            for idx, setting in enumerate(app.iter('setting')):
                fields_ = [f.get('name') for f in setting.iter('field') if f.get('name')]
                buttons = [b.get('name') for b in setting.iter('button') if b.get('name')]
                button_groups = {}
                for button in setting.iter('button'):
                    if not button.get('name'):
                        continue
                    own, node = set(), button             # the button's groups and its containers' up to the setting
                    while node is not None and node is not setting:
                        own.update(g.strip() for g in (node.get('groups') or '').split(',') if g.strip())
                        node = node.getparent()
                    button_groups[button.get('name')] = own
                label = setting.get('string') or setting.get('title') or setting.get('help')
                key = setting.get('id') or setting.get('name') or label or (fields_[0] if fields_ else '#%d' % idx)
                groups = set()
                node = setting
                while node is not None:
                    groups.update(g.strip() for g in (node.get('groups') or '').split(',') if g.strip())
                    node = node.getparent()
                info['settings'][key] = {'fields': fields_, 'buttons': buttons, 'button_groups': button_groups,
                                         'groups': groups,
                                         'string': label or key}
        return apps

    @api.model
    def _nc_button_groups(self, name):
        """(groups, model) of the action a settings button opens (``%(xmlid)d`` is already an id in the arch)."""
        if not (name or '').isdigit():
            return set(), False
        action = self.env['ir.actions.actions'].sudo().browse(int(name)).exists()
        if not action:
            return set(), False
        action = self.env[action.type].sudo().browse(action.id)
        groups = action.group_ids if 'group_ids' in action._fields else action.groups_id
        model = action.res_model if 'res_model' in action._fields else False
        return {xid for xid in groups.get_external_id().values() if xid}, model

    @api.model
    def _nc_lost_button(self, user, setting, button):
        """('justified' | 'missing', reason) for a settings button Odoo removed for this user."""
        groups, model = self._nc_button_groups(button)
        groups |= setting['button_groups'].get(button, set()) | setting['groups']
        verdict, why = self._nc_why(user, groups)
        if verdict == 'missing' and model and model in self.env and \
                not self.env[model].with_user(user).has_access('read'):
            why = 'the user cannot open %s (no access right)' % model
        return verdict, why

    @api.model
    def _nc_why(self, user, groups):
        """('justified' | 'missing', reason) for a setting / button the user does not get. Groups on one node are
        alternatives: the user lacks ALL of them; justified only when one alternative is a documented reason."""
        lacking = sorted(g for g in groups if not user.has_group(g))
        reasons = [JUSTIFIED[g] for g in lacking if g in JUSTIFIED]
        if lacking and reasons:
            return 'justified', '; '.join(reasons)
        return 'missing', 'needs %s' % (' or '.join(lacking) or 'an unknown condition')

    @api.model
    def _nc_report(self, user, save_test=False):
        Settings = self.env['res.config.settings']
        full = self._nc_settings_of(Settings.sudo()._get_view(None, 'form')[0])
        as_user = self._nc_settings_of(Settings.with_user(user).get_views([(False, 'form')])['views']['form']['arch'])
        modules = {m.name: m.installed_version or m.latest_version for m in
                   self.env['ir.module.module'].sudo().search([('state', '=', 'installed')])}
        page_error = self._nc_page_save(user)
        report = []
        for app, info in full.items():
            seen = as_user.get(app, {'settings': {}})['settings']
            row = {'app': app, 'string': info['string'], 'version': modules.get(app, ''),
                   'applicable': len(info['settings']), 'available': 0, 'editable': 0, 'save_tested': 0,
                   'save_failed': [], 'missing': [], 'justified': []}
            testable = []
            for key, setting in info['settings'].items():
                got = seen.get(key)
                if got is None:
                    verdict, why = self._nc_why(user, setting['groups'])
                    row[verdict].append('%s: %s' % (setting['string'], why))
                    continue
                lost = [b for b in setting['buttons'] if b not in got['buttons']]
                usable = bool(got['fields']) or not setting['buttons'] or len(lost) < len(setting['buttons'])
                for button in lost:
                    verdict, why = self._nc_lost_button(user, setting, button)
                    row[verdict].append('%s (button): %s' % (setting['string'], why))
                if not usable:
                    continue
                row['available'] += 1
                editable = [f for f in got['fields'] if not f.startswith('module_') and f not in PROTECTED]
                if editable:
                    row['editable'] += 1
                    testable.append(editable)
            if save_test:
                row['save_tested'], row['save_failed'], row['save_na'] = self._nc_save_reload(user, testable)
            if page_error:
                row['save_failed'].append('the page itself cannot be saved: %s' % page_error)
            row['status'] = 'PASS' if not row['missing'] and not row['save_failed'] else 'FAIL'
            report.append(row)
        return report

    @api.model
    def _nc_page_save(self, user):
        """'' when the settings page's own Save round trip (web_save: create, then read back every field the form
        shows) works AS THE USER, else the error. Always rolled back."""
        Settings = self.env['res.config.settings'].with_user(user)
        spec = {name: {} for name, field in Settings._fields.items()
                if field.type not in ('one2many', 'many2many', 'binary')}
        spec.update({name: {'fields': {'display_name': {}}} for name, field in Settings._fields.items()
                     if field.type == 'many2many'})
        try:
            with self.env.cr.savepoint() as sp:
                Settings.web_save({}, spec)
                sp.rollback()
            return ''
        except Exception as error:  # noqa: BLE001 - a refusal is a result
            return str(error).splitlines()[0][:160]
        finally:
            self.env.invalidate_all()

    @api.model
    def _nc_selectors(self, Settings):
        """Fields the other settings hang from (``pos_config_id`` for every pos_* setting): kept on reload."""
        firsts = {f.related.split('.')[0] for f in Settings._fields.values()
                  if getattr(f, 'related', None) and isinstance(f.related, str)}
        return [n for n in firsts if n in Settings._fields and Settings._fields[n].type == 'many2one'
                and n != 'company_id' and not Settings._fields[n].related]

    @api.model
    def _nc_save_reload(self, user, settings_fields):
        """Change each editable boolean / selection setting AS THE USER through Odoo's own save, read it back.
        ``settings_fields`` = one list of field names per setting. Always rolled back.
        -> (tested, [failures], [not applicable here: e.g. Point of Sale settings on a database with no shop])"""
        Settings = self.env['res.config.settings'].with_user(user)
        selectors = self._nc_selectors(Settings)
        tested, failed, na, done = 0, [], [], set()
        for group in settings_fields:
            for name in group:
                field = Settings._fields.get(name)
                if (name in done or not field or field.readonly or field.type not in ('boolean', 'selection')):
                    continue
                done.add(name)
                outcome = self._nc_try_one(Settings, selectors, field, [f for f in group if f != name])
                if outcome is None:
                    continue
                if outcome == 'NA':
                    na.append(name)
                    continue
                tested += 1
                if outcome:
                    failed.append('%s: %s' % (name, outcome))
        return tested, failed, na

    @api.model
    def _nc_try_one(self, Settings, selectors, field, companions):
        """None = nothing to change; '' = saved and reloaded; else the failure."""
        name = field.name
        try:
            with self.env.cr.savepoint(flush=True) as sp:
                form = Settings.create({})
                # the record a setting hangs from: its related path, or what its compute depends on
                paths = [field.related] if isinstance(getattr(field, 'related', None), str) else []
                paths += [d for d in (self.env.registry.field_depends.get(field) or ()) if isinstance(d, str)]
                anchors = {p.split('.')[0] for p in paths} & set(selectors)
                if anchors and not all(form[a] for a in anchors):
                    sp.rollback()
                    return 'NA'                          # e.g. a shop setting with no shop: nothing to configure
                current = form[name]
                if field.type == 'boolean':
                    new = not current
                else:
                    options = [k for k, _l in field._description_selection(self.env) if k != current]
                    if not options:
                        sp.rollback()
                        return None
                    new = options[0]
                vals = {name: new}
                # a switch that only takes effect with a companion choice (2FA enforcement and its policy...)
                for companion in companions:
                    cfield = Settings._fields.get(companion)
                    if new and cfield and cfield.type == 'selection' and not form[companion] and not cfield.readonly:
                        first = [k for k, _l in cfield._description_selection(self.env) if k]
                        if first:
                            vals[companion] = first[0]
                form.write(vals)
                keep = {s: form[s].id for s in selectors if form[s]}
                form.execute()
                self.env.invalidate_all()
                got = self.env['res.config.settings'].with_user(Settings.env.user).create(keep)[name]
                sp.rollback()
            outcome = '' if (got or False) == (new or False) else 'saved %r, reloaded %r' % (new, got)
        except Exception as error:  # noqa: BLE001 - a refusal is a result, recorded as such
            outcome = str(error).splitlines()[0][:160]
        finally:
            self.env.invalidate_all()
        return outcome
