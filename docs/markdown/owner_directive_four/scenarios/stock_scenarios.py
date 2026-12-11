# Directive four, requirement 3: the mandatory stock scenarios through REAL Odoo business workflows, on an isolated
# dev database (odoo shell). Every scenario runs inside a savepoint that is rolled back: nothing persists.
# Prints one NCJSON line with every measured result.
import json
from odoo import Command, fields

R = {}
env = env  # noqa: F821  (odoo shell)
company = env.company
wh = env['stock.warehouse'].search([('company_id', '=', company.id)], limit=1)
partner = env['res.partner'].create({'name': 'Scenario Partner'})


def onhand(product, warehouse=None):
    return product.with_context(location=(warehouse or wh).lot_stock_id.id).qty_available


def product(name, tracking='none'):
    return env['product.product'].create({'name': name, 'is_storable': True, 'type': 'consu', 'tracking': tracking,
                                          'standard_price': 10, 'list_price': 25})


def doc(move_type, prod, qty, **kw):
    m = env['account.move'].create({'move_type': move_type, 'partner_id': partner.id,
                                    'invoice_date': fields.Date.today(), **kw,
                                    'invoice_line_ids': [Command.create({'product_id': prod.id, 'quantity': qty,
                                                                         'price_unit': 10, 'tax_ids': []})]})
    m.action_post()
    return m


def validate(picking, qty=None):
    for mv in picking.move_ids:
        mv.quantity = mv.product_uom_qty if qty is None else qty
        mv.picked = True
    res = picking.button_validate()
    if isinstance(res, dict) and res.get('res_model') == 'stock.backorder.confirmation':
        env['stock.backorder.confirmation'].with_context(res['context']).create({}).process()
    return picking


def run(name, fn):
    sp = env.cr.savepoint()
    try:
        R[name] = fn()
    except Exception as e:  # noqa: BLE001 - evidence must record the failure, not stop the run
        R[name] = {'ERROR': repr(e)[:300]}
    finally:
        sp.rollback()
        env.invalidate_all()


def s5():
    p = product('S5 goods')
    po = env['purchase.order'].create({'partner_id': partner.id, 'order_line': [Command.create(
        {'product_id': p.id, 'product_qty': 10, 'price_unit': 10})]})
    po.button_confirm()
    validate(po.picking_ids, 6)
    backorder = po.picking_ids.filtered(lambda x: x.state not in ('done', 'cancel'))
    # direct-stock mode ON for bills must NOT create a second receipt for an order-linked bill
    company.nc_invoice_stock_in_mode = 'immediate'
    po.action_create_invoice()
    bill = po.invoice_ids
    bill.invoice_date = fields.Date.today()
    bill.action_post()
    return {'onhand': onhand(p), 'remaining': sum(backorder.move_ids.mapped('product_uom_qty')),
            'receipts': len(po.picking_ids), 'nc_pickings_from_bill': len(bill.nc_picking_ids),
            'billed_qty': sum(bill.invoice_line_ids.mapped('quantity'))}


def s6():
    p = product('S6 goods')
    company.nc_invoice_stock_in_mode = 'immediate'
    doc('in_invoice', p, 10)
    so = env['sale.order'].create({'partner_id': partner.id, 'order_line': [Command.create(
        {'product_id': p.id, 'product_uom_qty': 10, 'price_unit': 25})]})
    so.action_confirm()
    validate(so.picking_ids, 6)
    backorder = so.picking_ids.filtered(lambda x: x.state not in ('done', 'cancel'))
    company.nc_invoice_stock_out_mode = 'immediate'
    inv = so._create_invoices()
    inv.action_post()
    return {'onhand': onhand(p), 'reduction': 10 - onhand(p), 'remaining': sum(backorder.move_ids.mapped('product_uom_qty')),
            'deliveries': len(so.picking_ids), 'nc_pickings_from_invoice': len(inv.nc_picking_ids)}


def return_of(picking, qty):
    wiz = env['stock.return.picking'].with_context(active_id=picking.id, active_ids=picking.ids,
                                                   active_model='stock.picking').create({})
    for line in wiz.product_return_moves:
        line.quantity = qty
    action = wiz.action_create_returns()
    ret = env['stock.picking'].browse(action['res_id'])
    return validate(ret)


def s7():
    p = product('S7 goods')
    company.nc_invoice_stock_in_mode = 'immediate'
    bill = doc('in_invoice', p, 10)
    return_of(bill.nc_picking_ids, 2)
    # vendor refund in 'prepare' refund mode: a return operation for the warehouse
    company.nc_invoice_stock_refund_mode = 'prepare'
    p2 = product('S7b goods')
    doc('in_invoice', p2, 10)
    refund = doc('in_refund', p2, 2)
    before = onhand(p2)
    validate(refund.nc_picking_ids)
    return {'onhand_after_return': onhand(p), 'refund_pickings': len(refund.nc_picking_ids),
            'refund_onhand_before_validation': before, 'refund_onhand_after_validation': onhand(p2)}


def s8():
    p = product('S8 goods')
    company.write({'nc_invoice_stock_in_mode': 'immediate', 'nc_invoice_stock_out_mode': 'immediate'})
    doc('in_invoice', p, 20)
    inv = doc('out_invoice', p, 10)
    after_delivery = onhand(p)
    return_of(inv.nc_picking_ids, 2)
    company.nc_invoice_stock_refund_mode = 'prepare'
    credit = doc('out_refund', p, 1)
    before = onhand(p)
    validate(credit.nc_picking_ids)
    return {'after_delivery': after_delivery, 'after_return': onhand(p), 'added_by_return': onhand(p) - after_delivery - 0,
            'credit_note_before_validation': before, 'credit_note_after_validation': onhand(p)}


def serial():
    p = product('Serial goods', tracking='serial')
    company.nc_invoice_stock_in_mode = 'immediate'
    bill = doc('in_invoice', p, 2)
    pending = bill.nc_picking_ids.state != 'done'
    lots = env['stock.lot'].search_count([('product_id', '=', p.id)])
    pick = bill.nc_picking_ids
    pick.move_ids.move_line_ids.unlink()
    for i in range(2):
        env['stock.move.line'].create({'move_id': pick.move_ids.id, 'picking_id': pick.id, 'product_id': p.id,
                                       'lot_name': f'SN-{i}', 'quantity': 1, 'location_id': pick.location_id.id,
                                       'location_dest_id': pick.location_dest_id.id})
    pick.move_ids.picked = True
    pick.button_validate()
    return {'pending_without_serials': pending, 'lots_invented': lots, 'onhand_after_warehouse': onhand(p),
            'lots_after': env['stock.lot'].search_count([('product_id', '=', p.id)])}


def multi_warehouse():
    p = product('MW goods')
    wh2 = env['stock.warehouse'].create({'name': 'Second WH', 'code': 'WH2', 'company_id': company.id})
    company.nc_invoice_stock_in_mode = 'immediate'
    bill = env['account.move'].create({'move_type': 'in_invoice', 'partner_id': partner.id,
                                       'invoice_date': fields.Date.today(), 'nc_stock_warehouse_id': wh2.id,
                                       'invoice_line_ids': [Command.create({'product_id': p.id, 'quantity': 4,
                                                                            'price_unit': 10, 'tax_ids': []})]})
    bill.action_post()
    return {'main_wh': onhand(p), 'second_wh': onhand(p, wh2)}


def multi_company():
    c2 = env['res.company'].create({'name': 'Scenario Co 2', 'currency_id': company.currency_id.id})
    return {'new_company_out': c2.nc_invoice_stock_out_mode, 'new_company_in': c2.nc_invoice_stock_in_mode,
            'main_out': company.nc_invoice_stock_out_mode, 'main_in': company.nc_invoice_stock_in_mode}


def valuation():
    p = product('Val goods')
    p.categ_id = env['product.category'].create({'name': 'Real-time', 'property_valuation': 'real_time',
                                                 'property_cost_method': 'fifo'})
    company.write({'nc_invoice_stock_in_mode': 'immediate', 'nc_invoice_stock_out_mode': 'immediate'})
    start = env['account.move'].search([], order='id desc', limit=1).id or 0
    bill = doc('in_invoice', p, 10)
    inv = doc('out_invoice', p, 3)
    created = env['account.move'].search([('id', '>', start)])
    unbalanced = [m.name for m in created if company.currency_id.compare_amounts(
        sum(m.line_ids.mapped('debit')), sum(m.line_ids.mapped('credit'))) != 0]
    names = sorted(created.mapped('name'))
    return {'onhand': onhand(p), 'entries_created': len(created), 'entries': names, 'unbalanced': unbalanced,
            'invoice_cogs_lines': len(inv.line_ids.filtered(lambda l: l.display_type == 'cogs')),
            'bill_receipt_done': bill.nc_picking_ids.state, 'invoice_delivery_done': inv.nc_picking_ids.state,
            'duplicate_entries_on_retry': (bill._nc_sync_stock(), inv._nc_sync_stock(),
                                           env['account.move'].search_count([('id', '>', start)]) - len(created))[2]}


for name, fn in (('S5_partial_purchase_receipt', s5), ('S6_partial_sales_delivery', s6), ('S7_purchase_return', s7),
                 ('S8_customer_return', s8), ('serial_tracking', serial), ('multi_warehouse', multi_warehouse),
                 ('multi_company_defaults', multi_company), ('valuation_balanced', valuation)):
    run(name, fn)
env.cr.rollback()
print('NCJSON' + json.dumps(R, default=str))
