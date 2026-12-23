# -*- coding: utf-8 -*-
"""One pace per A-Cube account across processes and databases, and what our own gate means for a document."""

import os
import tempfile
from unittest.mock import patch

from odoo.tests import BaseCase, tagged

from odoo.addons.ncollection_uae_einvoicing.lib import adapter_contract as contract

from ..lib import acube
from ..lib.call_gate import CallGate, MAX_WAIT


class Clock:
    def __init__(self):
        self.now, self.slept = 1000000.0, []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(round(seconds, 3))
        self.now += seconds


@tagged('post_install', '-at_install')
class TestCallGate(BaseCase):

    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder, self.clock = folder.name, Clock()

    def gate(self, account='a', per_minute=0):
        return CallGate(account, per_minute, self.folder, self.clock, self.clock.sleep)

    def test_two_workers_share_one_pace(self):
        first, second = self.gate(per_minute=12), self.gate(per_minute=12)
        for gate in (first, second, first):
            gate.wait()
        self.assertEqual(self.clock.slept, [5.0, 5.0])

    def test_another_account_is_not_slowed_down(self):
        self.gate(per_minute=1).wait()
        self.gate('b', per_minute=1).wait()
        self.assertEqual(self.clock.slept, [])

    def test_a_long_wait_is_the_engines(self):
        gate = self.gate(per_minute=1)
        gate.wait()
        with self.assertRaises(contract.AdapterError) as caught:
            gate.wait()
        self.assertEqual((caught.exception.code, caught.exception.retryable), ('rate-limited', True))
        self.assertGreater(caught.exception.retry_after, MAX_WAIT)
        self.assertEqual(contract.failure_kind(caught.exception), 'rate_limited')

    def test_a_429_holds_the_account_for_everybody(self):
        calls = []

        def transport(method, url, headers=None, body=None):
            calls.append(url)
            return acube.HttpResponse(429, b'', {'Retry-After': '120'})
        self.gate().guard(transport)('GET', 'u')
        with self.assertRaises(contract.AdapterError) as caught:
            self.gate().guard(transport)('GET', 'u')
        self.assertEqual((len(calls), caught.exception.retry_after), (1, 121))
        self.clock.now += 121
        self.gate().wait()

    def test_a_damaged_file_or_a_wrong_clock_does_not_close_it(self):
        gate = self.gate()
        gate.wait()
        for content in ('{nope', '{"hold": 9e12, "next": 9e12}'):
            with open(gate.path, 'w', encoding='utf-8') as handle:
                handle.write(content)
            try:
                gate.wait()
            except contract.AdapterError as exc:
                self.assertLessEqual(exc.retry_after, 3601)

    def test_the_file_is_the_users_own_and_names_no_account(self):
        gate = self.gate('acube-production-platform')
        gate.wait()
        self.assertEqual(os.stat(gate.path).st_mode & 0o077, 0)
        self.assertNotIn('acube', os.path.basename(gate.path))

    def test_a_folder_somebody_else_prepared_is_refused(self):
        os.chmod(self.folder, 0o777)
        with self.assertRaises(contract.AdapterError):
            self.gate().wait()
        os.chmod(self.folder, 0o700)
        target = os.path.join(self.folder, 'victim')
        with open(target, 'w', encoding='utf-8') as handle:
            handle.write('kept')
        os.symlink(target, self.gate().path)
        with self.assertRaises(OSError):
            self.gate().wait()
        with open(target, encoding='utf-8') as handle:
            self.assertEqual(handle.read(), 'kept')

    def test_the_platform_account_has_the_operators_limit_only(self):
        provider = type('P', (), {'nc_acube_environment': 'sandbox', 'nc_acube_account': 'platform', 'id': 7,
                                  'nc_calls_per_minute': 6000, 'database': 'one'})()
        with patch.dict(os.environ, {acube.CALLS_ENV: '30', 'NC_EINVOICE_GATE_DIR': self.folder}):
            mine = acube.AcubeAdapter(provider, dict.get)
            provider.database, provider.id = 'two', 9
            theirs = acube.AcubeAdapter(provider, dict.get)
            self.assertEqual((mine.gate.per_minute, mine.gate.path), (30, theirs.gate.path))
            provider.nc_acube_account = 'own'
            own = acube.AcubeAdapter(provider, dict.get)
            self.assertEqual(own.gate.per_minute, 6000)
            self.assertNotEqual(own.gate.path, mine.gate.path)
