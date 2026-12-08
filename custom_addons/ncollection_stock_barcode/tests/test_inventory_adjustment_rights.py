# -*- coding: utf-8 -*-
"""N10: a stock user cannot change on-hand stock through the ORM / RPC / import; an Apply holder can."""
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestInventoryAdjustmentRights(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.location = cls.env.ref('stock.stock_location_stock')
        cls.product = cls.env['product.product'].create({'name': 'N10 widget', 'is_storable': True})
        cls.env['stock.quant']._update_available_quantity(cls.product, cls.location, 5)
        users = cls.env['res.users'].with_context(no_reset_password=True)
        cls.worker = users.create({'name': 'N10 worker', 'login': 'n10worker',
                                   'group_ids': [(6, 0, [cls.env.ref('stock.group_stock_user').id])]})
        cls.applier = users.create({'name': 'N10 applier', 'login': 'n10applier', 'group_ids': [(6, 0, [
            cls.env.ref('stock.group_stock_user').id,
            cls.env.ref('ncollection_stock_barcode.group_inventory_adjustment_apply').id])]})

    def _quant(self, user):
        return self.env['stock.quant'].with_user(user).with_context(inventory_mode=True).search(
            [('product_id', '=', self.product.id), ('location_id', '=', self.location.id)])

    def _on_hand(self):
        return self.product.with_context(location=self.location.id).qty_available

    def test_stock_user_can_count_but_not_apply(self):
        quant = self._quant(self.worker)
        quant.inventory_quantity = 9                      # counting stays allowed (Odoo's own split)
        with self.assertRaises(AccessError):
            quant.action_apply_inventory()
        with self.assertRaises(AccessError):
            quant._apply_inventory()
        with self.assertRaises(AccessError):
            quant.write({'inventory_quantity_auto_apply': 50})
        with self.assertRaises(AccessError):
            self.env['stock.quant'].with_user(self.worker).with_context(inventory_mode=True).create({
                'product_id': self.product.id, 'location_id': self.location.id, 'inventory_quantity_auto_apply': 50})
        self.assertEqual(self._on_hand(), 5)

    def test_rpc_and_import_are_refused(self):
        Quant = self.env['stock.quant'].with_user(self.worker).with_context(inventory_mode=True)
        with self.assertRaises(AccessError):
            Quant.action_apply_all()
        result = Quant.load(['product_id/.id', 'location_id/.id', 'inventory_quantity_auto_apply'],
                            [[str(self.product.id), str(self.location.id), '77']])
        self.assertFalse(result.get('ids'))
        self.assertEqual(self._on_hand(), 5)

    def test_applier_applies_and_the_move_is_the_audit(self):
        quant = self._quant(self.applier)
        quant.inventory_quantity = 8
        quant.action_apply_inventory()
        self.assertEqual(self._on_hand(), 8)
        move = self.env['stock.move'].search([('product_id', '=', self.product.id), ('is_inventory', '=', True)])
        self.assertTrue(move)
        self.assertEqual(move.state, 'done')

    def test_manager_keeps_apply_and_profiles_offer_the_levels(self):
        self.assertIn(self.env.ref('ncollection_stock_barcode.group_inventory_adjustment_apply'),
                      self.env.ref('stock.group_stock_manager').all_implied_ids)
        privilege = self.env.ref('ncollection_stock_barcode.privilege_inventory_adjustment')
        self.assertEqual(privilege.category_id, self.env.ref('stock.res_groups_privilege_inventory').category_id)

    def test_raw_quantity_in_inventory_mode_needs_apply(self):
        """Review LOW: a payload with ``quantity`` and no count field used to skip the check."""
        quant = self._quant(self.worker)
        with self.assertRaises(AccessError):
            quant.write({'quantity': 99})
        self.assertEqual(self._on_hand(), 5)
