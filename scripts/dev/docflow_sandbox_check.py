# -*- coding: utf-8 -*-
"""Ask the real DocFlow SANDBOX who we are. Read only: it logs in, reads one company, and lists its invoices once.
It never sends a document, and it answers none of the open questions of docs/markdown/UAE_EINVOICING_PROVIDERS.md §4
that need one.

Opt-in: it refuses to run unless DOCFLOW_SANDBOX=1. The login is read from the environment, never
printed and never stored. Run it in an Odoo shell of a throwaway database that has the DocFlow module and ONE connection
(sandbox, with its company ID), as:  odoo shell -d <db> < scripts/dev/docflow_sandbox_check.py
"""
import os

from odoo.addons.ncollection_uae_einvoicing.lib import adapter_contract as contract
from odoo.addons.ncollection_uae_einvoicing_docflow.lib import docflow

if os.environ.get('DOCFLOW_SANDBOX') != '1':
    raise SystemExit('Set DOCFLOW_SANDBOX=1 to contact the DocFlow sandbox.')
login = {'email': os.environ.get('DOCFLOW_EMAIL'), 'password': os.environ.get('DOCFLOW_PASSWORD')}
if not all(login.values()):
    raise SystemExit('Set DOCFLOW_EMAIL and DOCFLOW_PASSWORD in this terminal only.')
connection = env['ncollection.einvoice.provider'].search([('adapter', '=', 'docflow')])  # noqa: F821
if len(connection) != 1 or connection.nc_docflow_environment != 'sandbox':
    raise SystemExit('This database needs exactly one DocFlow connection, in the sandbox.')
adapter = docflow.DocflowAdapter(connection, login.__getitem__)
try:
    print('PARTICIPANT', adapter.check_connection() or 'not registered on the network yet')
    listed = adapter._data(adapter._get('/api/v1/invoices', {
        'companyId': adapter.company, 'page': 1, 'pageSize': 1}), 'list')
    print('LIST', sorted(listed), 'total', listed.get('total'))
except contract.AdapterError as exc:
    print('FAILED', exc.category.value, exc.code, exc.http_status)
