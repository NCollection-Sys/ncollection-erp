# -*- coding: utf-8 -*-
"""19.0.1.8.0: a received e-invoice remembers the environment it came from.

A provider that received from ONE environment says it for its documents. With several, which is whose is not known: a
sandbox among them marks them all, because a real document called a test is noticed and the opposite is not."""


def migrate(cr, version):
    if not version:
        return
    cr.execute("""
        UPDATE ncollection_einvoice_inbound i
           SET environment = COALESCE((SELECT e FROM unnest(string_to_array(p.nc_inbound_environment, ',')) e
                                        ORDER BY (e LIKE '%:sandbox') DESC LIMIT 1), p.adapter)
          FROM ncollection_einvoice_provider p
         WHERE p.id = i.provider_id AND i.environment IS NULL""")
