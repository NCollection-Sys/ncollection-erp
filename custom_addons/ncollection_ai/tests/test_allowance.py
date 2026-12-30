# -*- coding: utf-8 -*-
"""The monthly allowance: counted here, decided by the platform, checked before every call to the model."""
import io
import json
import os
import urllib.error
from unittest.mock import patch

from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.ncollection_ai import usage_ledger
from odoo.addons.ncollection_ai.models import gateway_client
from odoo.addons.ncollection_ai.models.usage import DEFAULT_LIMIT_USD, EXTERNAL_PARAM, FREE_TEXT_PARAM


class _Answer(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@tagged('post_install', '-at_install')
class TestAllowance(TransactionCase):

    def setUp(self):
        super().setUp()
        self.registry_enter_test_mode()     # the ledger writes with its own cursor
        patcher = patch.dict(os.environ, {gateway_client._GATEWAY_KEY_ENV: 'test-master-key'})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.Usage = self.env['ncollection.ai.usage']
        self.Config = self.env['ncollection.workspace.config']
        self.config = self.Config.sudo().get_config() or self.Config.sudo().create({})
        self.config.write({'ai_policy_received': False, 'ai_monthly_limit_usd': 0})
        # the platform's own account: it may write the workspace configuration and nothing else
        self.sync = new_test_user(self.env, 'aiallowsync', groups='base.group_user,ncollection_core.group_config_sync')
        self.env.cr.execute("DELETE FROM ncollection_ai_usage")
        self.sent = []

    def _provider(self, answer=None, error=None, cost=0.003):
        """The gateway: remembers what it was sent, answers ``answer`` or fails with ``error``."""
        usage = {'input_tokens': 1000, 'output_tokens': 100, 'cost_usd': cost}

        def urlopen(request, timeout=None):
            self.sent.append(json.loads(request.data.decode()))
            if error:
                raise urllib.error.HTTPError('x', error[0], 'x', {}, io.BytesIO(json.dumps(error[1]).encode()))
            if answer is not None:
                return _Answer(answer)
            if request.full_url.endswith('/v1/stream'):
                return _Answer(b''.join(json.dumps(event).encode() + b'\n' for event in (
                    {'start': True, 'reserve_usd': 0.5}, {'delta': 'ok'}, {'done': True, 'usage': usage})))
            return _Answer(json.dumps({'text': 'ok', 'content': [], 'usage': usage}).encode())
        return patch('urllib.request.urlopen', urlopen)

    def _all_doors(self):
        gateway = self.env['ncollection.ai.gateway']
        return (lambda: gateway._complete('p'), lambda: gateway._chat('s', [], []),
                lambda: list(gateway._stream('p')))

    def _push(self, limit=2.5, external=True, **extra):
        policy = dict({'limit_usd': limit, 'external': external}, **extra)
        return self.Config.with_user(self.sync).sync_from_platform({'nc_ai_policy': policy})

    # ------------------------------------------------------------ counting
    def test_every_call_is_counted_with_its_cost(self):
        with self._provider():
            for call in self._all_doors():
                call()
        month = self.Usage._summary()
        self.assertEqual((month['requests'], month['input_tokens'], month['output_tokens']), (3, 3000, 300))
        self.assertAlmostEqual(month['cost_usd'], 0.009)
        self.assertEqual([body['allowance_usd'] for body in self.sent],
                         [DEFAULT_LIMIT_USD, DEFAULT_LIMIT_USD - 0.003, DEFAULT_LIMIT_USD - 0.006],
                         'the gateway is told what is left, inside the signed body')

    def test_a_cut_stream_books_the_most_it_could_have_cost(self):
        cut = json.dumps({'start': True, 'reserve_usd': 0.25}).encode() + b'\n' + b'{"delta": "a"}\n'
        with self._provider(answer=cut), self.assertRaisesRegex(UserError, 'cut off'):
            list(self.env['ncollection.ai.gateway']._stream('p'))
        with self._provider(answer=cut):
            events = self.env['ncollection.ai.gateway']._stream('p')
            self.assertEqual(next(events), {'delta': 'a'})
            events.close()      # the person closed the page
        self.assertAlmostEqual(self.Usage._summary()['cost_usd'], 0.5)

    def test_a_failure_that_may_be_billed_is_booked_and_another_is_not(self):
        for cost, total in ((0.0, 0.0), (0.04, 0.04)):
            error = (502, {'error': 'ai_provider_error', 'message': 'no', 'usage': {'cost_usd': cost}})
            with self._provider(error=error), self.assertRaisesRegex(UserError, 'no'):
                self.env['ncollection.ai.gateway']._chat('s', [], [])
            self.assertAlmostEqual(self.Usage._summary()['cost_usd'], total)

    def test_figures_that_are_not_figures_count_nothing(self):
        for bad in (None, [], {'cost_usd': -5}, {'cost_usd': 'x'}, {'cost_usd': True}, {'cost_usd': float('nan')}):
            usage_ledger.add(self.env.registry, bad)
        month = self.Usage._summary()
        self.assertEqual((month['requests'], month['cost_usd']), (6, 0))

    # ------------------------------------------------------------ the limit
    def test_nothing_is_sent_once_the_month_is_used_up_and_raising_it_opens_it(self):
        self._push(limit=1)
        usage_ledger.add(self.env.registry, {'cost_usd': 1})
        with self._provider():
            for call in self._all_doors():
                with self.assertRaisesRegex(UserError, 'allowance for this month'):
                    call()
            self.assertEqual(self.sent, [])
            self._push(limit=3)
            self.env['ncollection.ai.gateway']._complete('p')
        self.assertEqual(self.sent[0]['allowance_usd'], 2)

    def test_zero_stops_the_assistant(self):
        self._push(limit=0)
        with self._provider():
            for call in self._all_doors():
                with self.assertRaisesRegex(UserError, 'stopped for this company'):
                    call()
        self.assertEqual(self.sent, [])

    def test_a_new_month_starts_at_zero(self):
        self._push(limit=1)
        usage_ledger.add(self.env.registry, {'cost_usd': 1})
        with patch.object(usage_ledger, 'this_month', lambda: '2999-01'):
            self.assertEqual(self.Usage._left(), 1)
            usage_ledger.add(self.env.registry, {'cost_usd': 0.4})
            self.assertAlmostEqual(self.Usage._left(), 0.6)
        self.assertEqual(self.Usage.search_count([]), 2)

    def test_the_gateways_own_refusal_reads_the_same(self):
        with self._provider(error=(429, {'error': 'ai_allowance_exhausted', 'message': 'english'})):
            for call in self._all_doors():
                with self.assertRaisesRegex(UserError, 'allowance for this month'):
                    call()

    # ------------------------------------------------------------ who decides
    def test_the_platforms_push_sets_it_and_gets_the_figures_back(self):
        usage_ledger.add(self.env.registry, {'cost_usd': 0.2, 'input_tokens': 10, 'output_tokens': 5})
        answer = self._push(limit=7.5)
        self.assertEqual(self.Usage._limit(), 7.5)
        self.assertTrue(answer['accepts_ai_policy'])
        self.assertEqual(answer['ai_usage'], {'month': usage_ledger.this_month(), 'cost_usd': 0.2, 'requests': 1,
                                              'input_tokens': 10, 'output_tokens': 5})

    def test_a_malformed_push_changes_nothing(self):
        self._push(limit=7.5)
        for bad in (None, {}, {'limit_usd': 9}, {'limit_usd': -1, 'external': True},
                    {'limit_usd': float('inf'), 'external': True}, {'limit_usd': True, 'external': True},
                    {'limit_usd': 9, 'external': 'True'}):
            with self.assertRaises(UserError):
                self.Config.sync_from_platform({'nc_ai_policy': bad})
        with self.assertRaises(UserError):
            self._push(limit=9, key='x')
        self.assertEqual(self.Usage._limit(), 7.5)

    def test_typing_opens_with_the_real_model_once(self):
        params = self.env['ir.config_parameter'].sudo()
        params.set_param(EXTERNAL_PARAM, False)
        params.set_param(FREE_TEXT_PARAM, False)
        self._push(external=False)
        self.assertFalse(self.env['ncollection.ai.question']._free_text_enabled())
        self._push()
        self.assertTrue(self.env['ncollection.ai.gateway']._external_ok())
        self.assertTrue(self.env['ncollection.ai.question']._free_text_enabled())
        params.set_param(FREE_TEXT_PARAM, 'False')
        self._push()
        self.assertFalse(self.env['ncollection.ai.question']._free_text_enabled(), "the workspace's own choice stays")
        self._push(external=False)
        self.assertFalse(self.env['ncollection.ai.gateway']._external_ok())

    def test_nobody_inside_the_workspace_can_change_it_or_the_count(self):
        self._push(limit=1)
        usage_ledger.add(self.env.registry, {'cost_usd': 1})
        row = self.Usage.search([])
        people = [new_test_user(self.env, 'aiallow%d' % index, groups=groups) for index, groups in enumerate((
            'base.group_user', 'base.group_user,ncollection_core.group_role_owner',
            'base.group_user,base.group_system,ncollection_core.group_role_owner',
            'base.group_user,ncollection_core.group_config_sync'))]
        for person in people:
            for vals in ({'ai_monthly_limit_usd': 99}, {'ai_policy_received': False}):
                with self.assertRaises(AccessError):
                    self.config.with_user(person).write(vals)
            with self.assertRaises(AccessError):
                row.with_user(person).write({'cost_usd': 0})
            with self.assertRaises(AccessError):
                row.with_user(person).unlink()
            with self.assertRaises(AccessError):
                self.Usage.with_user(person).create({'month': '2000-01'})
        with self.assertRaises(AccessError):
            row.with_user(people[0]).read(['cost_usd'])
        self.assertEqual(self.Usage._limit(), 1)

    def test_the_administrator_sees_it(self):
        self._push(limit=4)
        usage_ledger.add(self.env.registry, {'cost_usd': 1.25})
        with patch('urllib.request.urlopen', side_effect=OSError):
            state = self.env['ncollection.ai.readiness']._nc_probe()
        self.assertEqual((state['limit_usd'], state['used_usd'], state['requests']), (4, 1.25, 1))
