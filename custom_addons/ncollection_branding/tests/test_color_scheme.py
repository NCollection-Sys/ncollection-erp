# -*- coding: utf-8 -*-
"""The moon / sun changes the page's stylesheet in place: the server names the same files a page load would."""
import re

from odoo.exceptions import ValidationError
from odoo.tests import HttpCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestColorScheme(HttpCase):

    def _styles(self, scheme):
        return self.make_jsonrpc_request('/web/dataset/call_kw/res.users/nc_color_scheme_styles', {
            'model': 'res.users', 'method': 'nc_color_scheme_styles', 'args': [scheme], 'kwargs': {}})

    def _page_styles(self):
        page = self.url_open('/odoo').text
        return re.findall(r'href="([^"]*web\.assets_web(?:_dark)?\.[^"]*css)"', page)

    def test_the_named_files_are_the_ones_of_the_page(self):
        user = new_test_user(self.env, login='cs_person', groups='base.group_user')
        self.authenticate('cs_person', 'cs_person')
        for scheme in ('light', 'dark'):
            user.nc_color_scheme = scheme
            self.assertTrue(self._styles(scheme))
            self.assertEqual(self._styles(scheme), self._page_styles())
        self.assertNotEqual(self._styles('light'), self._styles('dark'))

    def test_only_the_two_schemes_exist(self):
        with self.assertRaises(ValidationError):
            self.env['res.users'].nc_color_scheme_styles('web.assets_frontend')
        with self.assertRaises(ValidationError):
            self.env['res.users'].nc_set_color_scheme('blue')
