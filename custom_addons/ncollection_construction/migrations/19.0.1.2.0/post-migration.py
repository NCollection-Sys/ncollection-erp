# -*- coding: utf-8 -*-
"""Approved measurements now keep the figures they were signed with: the contract quantity of each item and what was
accepted before. The sheets approved earlier get them from the BOQ in force on their date and from each other, in the
order of their numbers. No quantity, amount or state is changed."""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    sheets = env['ncollection.construction.measurement'].search([('state', '=', 'approved')])
    for contract, documents in sheets.grouped('contract_id').items():
        accepted = {}
        for sheet in documents.sorted('id'):
            boq = contract._boq_at(sheet.date)
            planned = {row.item_id.id: row.quantity for row in boq.line_ids if row.item_id}
            before = dict(accepted)
            for line in sheet.line_ids:
                item = line.item_id.id
                cr.execute(
                    "UPDATE ncollection_construction_measurement_line SET approved_qty = %s, previous_qty = %s "
                    "WHERE id = %s", (planned.get(item, line.item_id.planned_qty), before.get(item, 0.0), line.id))
                accepted[item] = accepted.get(item, 0.0) + line.accepted_qty
    env.invalidate_all()
