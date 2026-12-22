# -*- coding: utf-8 -*-
"""A provider that already holds its own A-Cube login keeps using it: the new default is the platform account."""


def migrate(cr, version):
    cr.execute("""
        UPDATE ncollection_einvoice_provider provider
           SET nc_acube_account = 'own'
         WHERE adapter = 'acube'
           AND EXISTS (SELECT 1 FROM ncollection_einvoice_secret secret
                        WHERE secret.provider_id = provider.id AND secret.secret_name = 'email')
    """)
