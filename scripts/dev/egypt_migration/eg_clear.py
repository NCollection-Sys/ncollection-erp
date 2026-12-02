# Clears the ACCOUNTING of one tenant (moves, payments, reconciliations) so the Egyptian chart can load.
# Guard: NC_EG_CLEAR_CONFIRM must equal the database name. Nothing outside accounting is touched.
import os
db = env.cr.dbname  # noqa: F821
assert os.environ.get('NC_EG_CLEAR_CONFIRM') == db, 'REFUSED: NC_EG_CLEAR_CONFIRM must equal %s' % db
Move, Pay = env['account.move'], env['account.payment']  # noqa: F821
n_m, n_p = Move.search_count([]), Pay.search_count([])
if 'pos.session' in env:  # noqa: F821
    S = env['pos.session'].sudo().search([])  # noqa: F821
    assert not S.filtered(lambda s: s.order_ids or s.move_id), 'REFUSED: a POS session has orders or an entry'
    print('POS_EMPTY_SESSIONS_REMOVED=%s' % S.mapped('name'))
    S.write({'state': 'closed'})
    S.unlink()
Move.search([]).line_ids.remove_move_reconcile()
pays = Pay.search([])
pays.filtered(lambda p: p.state != 'draft').action_draft()
pays.with_context(force_delete=True).unlink()
moves = Move.search([])
moves.filtered(lambda m: m.state == 'posted').button_draft()
moves.with_context(force_delete=True).unlink()
env.cr.commit()  # noqa: F821
print('CLEARED moves=%s payments=%s left_moves=%s left_payments=%s' % (n_m, n_p, Move.search_count([]), Pay.search_count([])))
