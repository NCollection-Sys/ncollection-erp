# -*- coding: utf-8 -*-
"""Which connection may send a document, and when a company may move to another one. Pure: no Odoo, no network.

Ported from the multi-provider kit (routing_policy.py) and tightened:

* the FIRST activation of a scope is a decision too, so :func:`switch` accepts no current route;
* the generation is compared with the last one the SCOPE ever had, not with the current route's: going back to an
  earlier connection is a new generation, so its old queued work stays stale;
* reading (:func:`authorize_read`) and sending are two functions: a lookup can never be turned into a send by a wrong
  argument, and reading asks neither for the route to be active nor for new sending to be enabled;
* every refusal carries a stable ``code``; the sentence shown to a person is the caller's.

This module decides; it does not enforce. The caller derives EVERY argument on the server from rows it holds a lock on
(models/connection.py): nothing here may come from a request, a context or a form."""

from dataclasses import dataclass

ENVIRONMENTS = ('sandbox', 'production')
# the only two states of an earlier attempt after which a document may leave: nothing ever left, or it is proven that
# the provider holds nothing
SENDABLE = ('never_attempted', 'confirmed_absent')


class Blocked(ValueError):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Route:
    tenant: str  # which database: a copy of it is another tenant
    company: int
    environment: str
    connection: int
    adapter: str
    account: str  # whose account, as proven at the provider
    generation: int

    def scope(self):
        """``(tenant, company, environment)``; refuses a route with anything missing."""
        if (self.environment not in ENVIRONMENTS
                or not all(isinstance(value, str) and value.strip()
                           for value in (self.tenant, self.adapter, self.account))
                or not all(type(value) is int and value > 0  # noqa: E721 - True is an int, and no id
                           for value in (self.company, self.connection, self.generation))):
            raise Blocked('invalid-route')
        return self.tenant, self.company, self.environment


def authorize_read(bound, target):
    """May ``target`` be ASKED about a document bound to ``bound``? Only where it was sent, whatever is active now."""
    if bound.scope() != target.scope():
        raise Blocked('other-scope')
    if bound != target:
        raise Blocked('other-destination')
    return bound


def authorize_send(bound, target, active, *, state, enabled):
    """May a document bound to ``bound`` leave through ``target`` now? ``active`` is the scope's route, or None."""
    authorize_read(bound, target)
    if active is None or bound != active:
        raise Blocked('stale-route')
    if enabled is not True:
        raise Blocked('disabled')
    if state not in SENDABLE:
        raise Blocked('unresolved-outcome')
    return bound


def switch(current, candidate, *, last_generation, verified, approved, outstanding, appointed):
    """The route that replaces ``current`` (None: the first one of its scope). ``outstanding`` counts what the current
    connection still has to send or whose outcome is unknown."""
    scope = candidate.scope()
    if current is not None and (current.scope() != scope or current.connection == candidate.connection):
        raise Blocked('invalid-replacement')
    if type(last_generation) is not int or last_generation < 0 \
            or current is not None and current.generation > last_generation \
            or candidate.generation != last_generation + 1:  # noqa: E721
        raise Blocked('invalid-generation')
    if verified is not True:
        raise Blocked('not-verified')
    if approved is not True:
        raise Blocked('not-approved')
    if type(outstanding) is not int or outstanding != 0:  # noqa: E721
        raise Blocked('outstanding')
    if candidate.environment == 'production' and appointed is not True:
        raise Blocked('not-appointed')
    return candidate


# --- the words the engine and this module share
OUTGOING = ('active', 'draining')  # connection states that send
LISTENING = ('active', 'draining', 'retired')  # connection states whose documents are read by the schedule
# approved again, to be used again: what it sent before is still followed meanwhile
LISTENING_DOMAIN = ['|', ('nc_link_state', 'in', LISTENING),
                    '&', ('nc_link_state', '=', 'approved'), ('nc_generation', '>', 0)]


def scope_of(environment):
    """'sandbox' or 'production' of an environment name. A provider without named environments issues nothing."""
    return 'production' if ':' in (environment or '') and not environment.endswith(':sandbox') else 'sandbox'
