# -*- coding: utf-8 -*-
"""The multi-provider kit's reference tests, on the ported policy (lib/routing_policy.py), plus what was tightened."""

from dataclasses import replace

from odoo.tests import BaseCase, tagged

from ..lib.routing_policy import Blocked, Route, authorize_read, authorize_send, scope_of, switch

A = Route('tenant1', 1, 'production', 11, 'acube', 'a1', 1)
B = replace(A, connection=12, adapter='docflow', account='b1', generation=2)


@tagged('post_install', '-at_install')
class TestRoutingPolicy(BaseCase):

    def send(self, **kw):
        return authorize_send(**dict(dict(bound=A, target=A, active=A, state='never_attempted', enabled=True), **kw))

    def change(self, **kw):
        return switch(**dict(dict(current=A, candidate=B, last_generation=1, verified=True, approved=True,
                                  appointed=True, outstanding=0), **kw))

    def blocked(self, code, call, *args, **kw):
        with self.assertRaises(Blocked) as caught:
            call(*args, **kw)
        self.assertEqual(caught.exception.code, code)

    def test_cutover(self):
        self.assertEqual(self.send(), A)
        self.assertEqual(self.change(), B)
        self.assertEqual(self.send(bound=B, active=B, target=B), B)
        self.blocked('stale-route', self.send, active=B)
        self.blocked('other-destination', self.send, active=B, target=B)
        self.assertEqual(authorize_read(A, A), A, 'the old connection is asked about its own documents')
        self.blocked('other-destination', authorize_read, A, B)

    def test_identity(self):
        for key, value in vars(B).items():
            if getattr(A, key) != value:
                self.blocked('other-destination', self.send, target=replace(A, **{key: value}))
        for key, value in (('tenant', 'other'), ('company', 2), ('environment', 'sandbox')):
            self.blocked('other-scope', self.send, target=replace(A, **{key: value}))
            self.blocked('invalid-replacement', self.change, candidate=replace(B, **{key: value}))

    def test_unknown(self):
        for state in ('timeout', 'in_flight', 'accepted', 'rejected', None, 'unknown'):
            self.blocked('unresolved-outcome', self.send, state=state)
        self.assertEqual(self.send(state='confirmed_absent'), A)

    def test_controls(self):
        for value in (False, None, 1, 'yes'):
            self.blocked('disabled', self.send, enabled=value)
        self.blocked('stale-route', self.send, active=None)
        for code, arg in (('not-verified', dict(verified=False)), ('not-approved', dict(approved=1)),
                          ('not-appointed', dict(appointed=False)), ('outstanding', dict(outstanding=1)),
                          ('outstanding', dict(outstanding=None)), ('outstanding', dict(outstanding=False)),
                          ('invalid-replacement', dict(candidate=A)),
                          ('invalid-generation', dict(candidate=replace(B, generation=3)))):
            self.blocked(code, self.change, **arg)

    def test_the_first_activation_is_a_decision_too(self):
        first = replace(A, generation=1)
        self.assertEqual(self.change(current=None, candidate=first, last_generation=0), first)
        self.blocked('not-appointed', self.change, current=None, candidate=first, last_generation=0, appointed=False)
        sandbox = replace(first, environment='sandbox')
        self.assertEqual(
            self.change(current=None, candidate=sandbox, last_generation=0, appointed=False), sandbox)

    def test_going_back_is_a_new_generation(self):
        back = replace(A, generation=3)
        self.assertEqual(self.change(current=B, candidate=back, last_generation=2), back)
        self.blocked('stale-route', self.send, active=back)
        self.blocked('invalid-generation', self.change, current=B, candidate=A, last_generation=2)
        self.blocked('invalid-replacement', self.change, current=B, candidate=B, last_generation=1)

    def test_a_route_with_anything_missing_is_no_route(self):
        for key, value in (('tenant', ' '), ('account', ''), ('adapter', None), ('company', True), ('connection', 0),
                           ('generation', -1), ('environment', 'live')):
            broken = replace(A, **{key: value})
            self.blocked('invalid-route', self.send, bound=broken, target=broken, active=broken)

    def test_the_scope_of_an_environment(self):
        self.assertEqual([scope_of(name) for name in ('acube:production', 'acube:sandbox', 'fake', '', None)],
                         ['production', 'sandbox', 'sandbox', 'sandbox', 'sandbox'])
