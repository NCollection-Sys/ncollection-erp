# -*- coding: utf-8 -*-
"""The rich text editor's AI requests go through this platform's own gateway, never to Odoo's paid service."""
from odoo import http
from odoo.http import request

from odoo.addons.html_editor.controllers.main import HTML_Editor


class NcEditorText(HTML_Editor):

    @http.route()
    def generate_text(self, prompt, conversation_history):
        text = next((str(m.get('content') or '') for m in conversation_history or []
                     if isinstance(m, dict) and m.get('role') == 'text'), '')
        return request.env['ncollection.ai.assistant'].write_text(*self._nc_split(str(prompt or ''), text))

    @staticmethod
    def _nc_split(prompt, text):
        """Odoo's translation dialog puts the text inside the request; apart, it is data and has its own length."""
        head, tag, rest = prompt.partition('<generated_text>')
        if not tag:
            return prompt, text
        body, _end, tail = rest.rpartition('</generated_text>')
        return '%s the text below%s.' % (head.strip(), tail), body
