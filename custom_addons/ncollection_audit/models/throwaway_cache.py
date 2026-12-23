# -*- coding: utf-8 -*-
"""OCA auditlog reads the old and new values of an audited record inside ``ThrowAwayCache``, which lends the
transaction an empty cache and gives the real one back afterwards. It restores ``field_dirty`` on the transaction, but
an environment remembers the store it saw FIRST (``Environment._field_dirty`` is a cached property): one that is used
for the first time inside that window keeps the borrowed store for good. What is written later is then not flushed
before a search through that environment - a confirmed sales order left its delivery in Draft, an approval request was
lost. When the window closes, such an environment forgets the borrowed store and asks the transaction again."""
from odoo.addons.auditlog.models.auditlog_rule import ThrowAwayCache

_original_exit = ThrowAwayCache.__exit__


def _exit(self, exc_type, exc_val, exc_tb):
    borrowed = self._transaction.field_dirty
    result = _original_exit(self, exc_type, exc_val, exc_tb)
    for env in self._transaction.envs:
        if vars(env).get('_field_dirty') is borrowed:
            del vars(env)['_field_dirty']
    return result


if not getattr(ThrowAwayCache, '_nc_forgets_borrowed_store', False):
    ThrowAwayCache.__exit__ = _exit
    ThrowAwayCache._nc_forgets_borrowed_store = True
