# -*- coding: utf-8 -*-
from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .common import M, ConstructionCommon


@tagged('post_install', '-at_install', 'nc_construction')
class TestQuality(ConstructionCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.contract = cls._make_contract([('A', 100, 100)])
        cls.plan = cls.env[M % 'itp'].with_user(cls.users['quality']).create({
            'project_id': cls.project.id, 'code': 'CONC', 'name': 'Concrete', 'specification': 'SP-1', 'check_ids': [
                Command.create({'code': '1', 'name': 'Slump', 'criteria': '75-100 mm', 'point': 'hold'}),
                Command.create({'code': '2', 'name': 'Cover', 'criteria': '40 mm'})]})
        cls.approve(cls.plan, 'quality')

    def inspect(self, results=('pass', 'pass'), decide=True, **values):
        doc = self.env[M % 'inspection'].with_user(self.users['site_engineer']).create({
            'project_id': self.project.id, 'scope': 'item', 'item_id': self.item(self.contract).id,
            'itp_id': self.plan.id, **values})
        return self.decide(doc, results) if decide else doc

    def decide(self, doc, results):
        for check, result in zip(doc.check_ids, results):
            check.write({'result': result, 'note': 'Too wet' if result == 'fail' else False})
        doc.with_user(self.users['quality']).action_decide()
        return doc

    def test_checks_come_from_the_plan_and_stay(self):
        doc = self.inspect()
        self.assertEqual((doc.state, doc.check_ids.mapped('criteria')), ('passed', ['75-100 mm', '40 mm']))
        new = self.plan.browse(self.plan.action_new_version()['res_id'])
        self.assertEqual((new.version, new.previous_id), (2, self.plan))
        new.check_ids[0].criteria = '50 mm'
        self.approve(new, 'quality')
        self.assertEqual((doc.itp_id.version, doc.check_ids[0].criteria), (1, '75-100 mm'))
        with self.assertRaises(UserError):
            doc.check_ids[0].result = 'fail'
        with self.assertRaises(UserError):
            doc.with_user(self.users['quality']).location = 'elsewhere'

    def test_who_decides(self):
        doc = self.inspect(decide=False)
        with self.assertRaises(UserError):
            doc.with_user(self.users['quality']).action_decide()        # nothing recorded yet
        doc.check_ids.result = 'pass'
        with self.assertRaises(AccessError):
            doc.action_decide()
        mine = self.env[M % 'inspection'].with_user(self.users['quality']).create({
            'project_id': self.project.id, 'item_id': self.item(self.contract).id, 'itp_id': self.plan.id})
        mine.check_ids.result = 'pass'
        with self.assertRaises(AccessError):
            mine.action_decide()

    def test_targets(self):
        task = self.env['project.task'].create({'name': 'Slab', 'project_id': self.project.id})
        phase = self.env['project.milestone'].create({'name': 'Phase', 'project_id': self.project.id})
        self.inspect(scope='activity', task_id=task.id)
        self.inspect(scope='phase', milestone_id=phase.id)
        with self.assertRaises(UserError):
            self.inspect(scope='activity')
        other = self._make_project('Other')
        with self.assertRaises(UserError):
            self.inspect(scope='activity',
                         task_id=self.env['project.task'].create({'name': 'x', 'project_id': other.id}).id)

    def test_gate(self):
        self.project.nc_require_inspection = True
        with self.assertRaises(UserError):
            self.measure(self.contract, 10)
        failed = self.inspect(('pass', 'fail'))
        self.assertEqual(failed.state, 'failed')
        with self.assertRaises(UserError):
            self.measure(self.contract, 10)
        again = failed.browse(failed.action_reinspect()['res_id'])
        self.assertEqual((again.reinspection_of_id, again.state), (failed, 'draft'))
        if not again.check_ids:
            again.action_load_checks()
        self.decide(again, ('pass', 'pass'))
        self.measure(self.contract, 10)
        self.assertEqual(self.item(self.contract).accepted_qty, 10)

    def test_ncr(self):
        failed = self.inspect(('pass', 'fail'))
        context = failed.action_open_ncr()['context']
        ncr = self.env[M % 'ncr'].with_user(self.users['site_engineer']).with_context(**context).create({})
        self.assertEqual((ncr.name, ncr.inspection_id, ncr.item_id), ('Cover', failed, self.item(self.contract)))
        with self.assertRaises(UserError):
            ncr.action_done()
        ncr.write({'corrective_action': 'Recast', 'corrective_done': '2026-03-02', 'preventive_action': 'Training',
                   'preventive_done': '2026-03-05'})
        ncr.action_done()
        with self.assertRaises(AccessError):
            ncr.action_close()
        quality = ncr.with_user(self.users['quality'])
        with self.assertRaises(UserError):
            quality.action_close()
        again = failed.browse(failed.action_reinspect()['res_id'])
        if not again.check_ids:
            again.action_load_checks()
        self.decide(again, ('pass', 'pass'))
        quality.action_close()
        self.assertEqual((ncr.state, ncr.verified_by_id), ('closed', self.users['quality']))
        with self.assertRaises(UserError):
            quality.severity = 'major'
        with self.assertRaises(UserError):
            ncr.unlink()
