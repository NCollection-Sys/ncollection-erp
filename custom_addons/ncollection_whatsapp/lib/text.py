# -*- coding: utf-8 -*-
"""WhatsApp's own text marks (*bold*, _italic_, ~strike~, ```code```) <-> safe HTML, and its placeholders {{...}}."""
import re

from markupsafe import Markup, escape

from odoo.tools import html2plaintext

POSITIONAL = re.compile(r'{{\s*([0-9]+)\s*}}')
PLACEHOLDER = re.compile(r'{{\s*([0-9]+|[a-z][a-z0-9_]*)\s*}}')
ANY_BRACES = re.compile(r'{{[^{}]*}}')
_URL = re.compile(r'(https?://[^\s<]+[^\s<.,;:!?)\]}\'"])')
_MARKS = (
    (re.compile(r'```(.+?)```', re.S), r'<code>\1</code>'),
    (re.compile(r'(?<![\w*])\*(?=\S)(.+?)(?<=\S)\*(?![\w*])'), r'<strong>\1</strong>'),
    (re.compile(r'(?<![\w/])_(?=\S)(.+?)(?<=\S)_(?![\w/])'), r'<em>\1</em>'),
    (re.compile(r'(?<![\w~])~(?=\S)(.+?)(?<=\S)~(?![\w~])'), r'<s>\1</s>'),
)


def to_html(text):
    """Escaped first, so nothing a customer writes can become markup of ours. A link stays as it is."""
    out = []
    for index, part in enumerate(_URL.split(text or '')):
        part = str(escape(part))
        if index % 2:
            part = f'<a href="{part}" target="_blank" rel="noreferrer noopener">{part}</a>'
        else:
            for pattern, replacement in _MARKS:
                part = pattern.sub(replacement, part)
            part = part.replace('\n', '<br>')
        out.append(part)
    return Markup(''.join(out))


def from_html(body):
    """The text of a message typed in Discuss, with WhatsApp's marks."""
    html = str(body or '')
    for tags, mark in ((('strong', 'b'), '*'), (('em', 'i'), '_'), (('s', 'strike', 'del'), '~'), (('code',), '```')):
        for tag in tags:
            html = re.sub(r'<%s(?:\s[^>]*)?>(\s*)(.*?)(\s*)</%s>' % (tag, tag),
                          lambda m: f'{m[1]}{mark}{m[2]}{mark}{m[3]}' if m[2] else '', html, flags=re.S | re.I)
    # the words of a link are its address in Discuss; keep the address alone, without html2plaintext's "[1]" notes
    html = re.sub(r'<a\s[^>]*?href="([^"]*)"[^>]*>(.*?)</a>',
                  lambda m: m[2] if re.sub(r'<[^>]+>', '', m[2]).strip() in ('', m[1]) or m[1].startswith('#')
                  or not m[1].startswith('http') else f'{m[2]} {m[1]}', html, flags=re.S | re.I)
    return html2plaintext(html).strip()


def placeholders(text):
    """The placeholders of a text in order, once each: ['1', '2'] or ['customer_name']."""
    return list(dict.fromkeys(PLACEHOLDER.findall(text or '')))


def fill(text, values):
    return PLACEHOLDER.sub(lambda m: str(values.get(m[1], m[0])), text or '')


def one_line(value):
    """A placeholder's value: Meta refuses new lines, tabs and more than four spaces in a row."""
    return re.sub(r'\s+', ' ', str(value or '')).strip()
