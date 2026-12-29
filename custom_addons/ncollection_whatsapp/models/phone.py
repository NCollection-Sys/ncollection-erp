# -*- coding: utf-8 -*-
"""One way to read a phone number: +<country><number>, or nothing. A number is never guessed into a country the
record does not have."""
from odoo.addons.phone_validation.tools import phone_validation


def wa_number(env, number, country=None):
    """E.164 or False. ``country``: res.country used for a number written without its country code."""
    text = ''.join(c for c in str(number or '') if c.isdigit() or c == '+')
    if not text:
        return False
    if text.startswith('00'):
        text = '+' + text[2:]
    country = country or env.company.country_id
    attempts = [(text, country)] if text.startswith('+') or country else []
    if not text.startswith('+'):
        attempts.append(('+' + text, country))      # 971501234567, written without the plus
    for value, where in attempts:
        formatted = phone_validation.phone_format(value, where.code or None, where.phone_code or None,
                                                  force_format='E164', raise_exception=False)
        # phone_format gives back what it was given when it cannot read it
        if formatted and formatted.startswith('+') and formatted[1:].isdigit() and _valid(formatted):
            return formatted
    return False


def _valid(number):
    try:
        phone_validation.phone_parse(number, None)
    except Exception:       # noqa: BLE001  phone_validation raises UserError for every unreadable number
        return False
    return True


def record_country(record):
    """The country of a document's customer, else of its company."""
    for name in ('country_id', 'partner_id', 'commercial_partner_id'):
        if name in record._fields:
            value = record[name]
            country = value if value._name == 'res.country' else ('country_id' in value._fields and value.country_id)
            if country:
                return country
    company = record.company_id if 'company_id' in record._fields and record._fields['company_id'].comodel_name == \
        'res.company' else False
    return (company or record.env.company).country_id


def country_code(number):
    """'AE' for +971..., or nothing."""
    return phone_validation.phone_get_region_data_for_number(number).get('code') or False
