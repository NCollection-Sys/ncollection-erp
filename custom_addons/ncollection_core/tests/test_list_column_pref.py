# -*- coding: utf-8 -*-
"""Requirements 09 / 11 / 13: the one column-arrangement preference - order (header drag-and-drop), frozen
columns, text display mode - per user and per list screen, with reset."""
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase, new_test_user

KEY = 'res.partner|123'


@tagged('post_install', '-at_install', 'nc_list_columns')
class TestListColumnPref(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.alice = new_test_user(cls.env, login='nc_cols_alice', groups='base.group_user')
        cls.bob = new_test_user(cls.env, login='nc_cols_bob', groups='base.group_user')
        cls.Pref = cls.env['ncollection.list.column.pref']

    def test_freeze_order_text_mode_per_user(self):
        pref = self.Pref.with_user(self.alice).nc_save(
            KEY, ['email', 'name', 'phone'], ['phone'], {'name': 200}, 'user', ['name'], 'wrap')
        self.assertEqual(pref['order'], ['email', 'name', 'phone'])
        self.assertEqual(pref['frozen'], ['name'])
        self.assertEqual(pref['text_mode'], 'wrap')
        self.assertEqual(pref['source'], 'user')
        # another user and another screen are untouched
        self.assertEqual(self.Pref.with_user(self.bob).nc_get(KEY)['source'], 'view')
        self.assertEqual(self.Pref.with_user(self.alice).nc_get('res.partner|999')['frozen'], [])

    def test_old_callers_keep_freeze_and_mode(self):
        alice = self.Pref.with_user(self.alice)
        alice.nc_save(KEY, ['name'], [], {}, 'user', ['name'], 'wrap')
        pref = alice.nc_save(KEY, ['email', 'name'], [], {})          # a caller that predates freeze / mode
        self.assertEqual(pref['frozen'], ['name'])
        self.assertEqual(pref['text_mode'], 'wrap')

    def test_values_are_sanitised(self):
        pref = self.Pref.with_user(self.alice).nc_save(
            KEY, ['name'], [], {}, 'user', ['a;drop', 'x' * 80, 'c1', 'c2', 'c3', 'c4', 'c5', 'c6', 'c7'], 'evil')
        self.assertEqual(pref['frozen'], ['c1', 'c2', 'c3', 'c4', 'c5', 'c6'])   # bad names dropped, at most 6
        self.assertEqual(pref['text_mode'], 'truncate')                          # unknown mode = default

    def test_reset_and_guards(self):
        alice = self.Pref.with_user(self.alice)
        alice.nc_save(KEY, ['name'], [], {}, 'user', ['name'], 'wrap')
        pref = alice.nc_reset(KEY)
        self.assertEqual((pref['source'], pref['frozen'], pref['text_mode']), ('view', [], 'truncate'))
        with self.assertRaises(ValidationError):
            alice.nc_save('no.such.model|1', [], [])
        with self.assertRaises(AccessError):
            alice.nc_save(KEY, ['name'], [], {}, 'company')
        # a user's row is invisible to another user's search (own rows only through the API)
        alice.nc_save(KEY, ['name'], [], {}, 'user', ['name'], 'wrap')
        self.assertEqual(self.Pref.with_user(self.bob).nc_get(KEY)['text_mode'], 'truncate')

    def test_a_field_shown_twice_has_its_own_key(self):
        pref = self.Pref.with_user(self.alice).nc_save(
            KEY, ['date~2', 'date', 'name'], ['date'], {'date~2': 120}, 'user', ['date~2'], 'truncate')
        self.assertEqual(pref['order'], ['date~2', 'date', 'name'])
        self.assertEqual((pref['hidden'], pref['frozen'], pref['widths']), (['date'], ['date~2'], {'date~2': 120}))
