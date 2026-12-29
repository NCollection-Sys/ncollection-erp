# -*- coding: utf-8 -*-
from unittest.mock import MagicMock, patch

import requests

from odoo.tests import BaseCase, tagged

from ..lib.graph import Graph, GraphError
from ..lib import text


def answer(status=200, data=None):
    response = MagicMock(status_code=status)
    response.json.return_value = data if data is not None else {}
    return response


@tagged('post_install', '-at_install')
class TestGraphClient(BaseCase):

    def call(self, *, side_effect=None, **kwargs):
        client = Graph('TOKEN-X', '22', '33', '11', 'SECRET-X')
        with patch('odoo.addons.ncollection_whatsapp.lib.graph.requests.request',
                   side_effect=side_effect, return_value=kwargs.get('response')) as request:
            try:
                return client.send('+971501234567', {'type': 'text', 'text': {'body': 'Hi'}}), request
            except GraphError as error:
                return error, request

    def test_the_request(self):
        result, request = self.call(response=answer(data={'messages': [{'id': 'wamid.1'}]}))
        self.assertEqual(result[0], 'wamid.1')
        (method, url), options = request.call_args
        self.assertEqual(method, 'POST')
        self.assertTrue(url.startswith('https://graph.facebook.com/v'))
        self.assertTrue(url.endswith('/22/messages'))
        self.assertNotIn('TOKEN-X', url + str(options['params']))
        self.assertFalse(options['allow_redirects'])

    def test_failures(self):
        error, _r = self.call(response=answer(400, {'error': {
            'code': 190, 'message': 'Malformed access token TOKEN-X'}}))
        self.assertEqual((error.kind, error.unsure), ('account', False))
        self.assertNotIn('TOKEN-X', str(error))
        for problem, unsure in ((requests.exceptions.ReadTimeout(), True),
                                (requests.exceptions.ConnectTimeout(), False),
                                (requests.exceptions.ConnectionError(), True)):
            error, _r = self.call(side_effect=problem)
            self.assertEqual(error.unsure, unsure, problem)
        error, _r = self.call(response=answer(502))
        self.assertTrue(error.unsure)

    def test_files_only_from_meta(self):
        client = Graph('TOKEN-X', '22')
        for url in ('https://evil.example/x', 'http://lookaside.fbsbx.com/x', 'https://evilfbsbx.com/x'):
            with patch('odoo.addons.ncollection_whatsapp.lib.graph.requests.request',
                       return_value=answer(data={'url': url})), \
                    patch('odoo.addons.ncollection_whatsapp.lib.graph.requests.get') as get:
                with self.assertRaises(GraphError):
                    client.download('5')
                get.assert_not_called()

    def test_text(self):
        html = text.to_html('*bold* _it_ ~no~ <img src=x onerror=1>\nhttps://a.example/?q=1')
        self.assertIn('<strong>bold</strong>', html)
        self.assertNotIn('<img', html)
        self.assertEqual(text.from_html('<p>One <b>two</b></p><p>three</p>').split(), ['One', '*two*', 'three'])
        self.assertEqual(text.fill('{{1}} and {{ 2 }}', {'1': 'a {{2}}', '2': 'b'}), 'a {{2}} and b')
