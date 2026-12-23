# -*- coding: utf-8 -*-
from odoo.addons.auditlog.models.auditlog_rule import ThrowAwayCache
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestThrowAwayCache(TransactionCase):
    """An environment first used while auditlog reads its values must still see and flush later writes."""

    def _env_first_used_inside(self, key):
        env = self.env(context=dict(self.env.context, nc_probe=key))
        self.assertNotIn('_field_dirty', vars(env), "the environment is new")
        with ThrowAwayCache(self.env):
            env['res.partner.category'].search([], limit=1)
            self.assertIn('_field_dirty', vars(env), "it is used for the first time inside the window")
        return env

    def test_the_environment_returns_to_the_real_store(self):
        env = self._env_first_used_inside('store')
        self.assertIs(env._field_dirty, self.env.transaction.field_dirty)

    def test_a_later_write_is_found_by_a_search(self):
        tag = self.env['res.partner.category'].create({'name': 'NC before'})
        self.env.flush_all()
        env = self._env_first_used_inside('search')
        self.env['res.partner.category'].browse(tag.id).color = 7
        found = env['res.partner.category'].search([('id', '=', tag.id), ('color', '=', 7)])
        self.assertEqual(found.id, tag.id)

    def test_nested_windows(self):
        env = self.env(context=dict(self.env.context, nc_probe='nested'))
        with ThrowAwayCache(self.env):
            with ThrowAwayCache(self.env):
                env['res.partner.category'].search([], limit=1)
        self.assertIs(env._field_dirty, self.env.transaction.field_dirty)
