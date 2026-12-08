"""N06 guard: an override of an @api.model method must stay @api.model.

Odoo's RPC dispatcher (odoo/service/model.py call_kw) reads the decorator of the FINAL method in the class
hierarchy. An override that drops @api.model turns a model-level RPC into a record-level one: the client sends no
ids, ``ids, args = args[0], args[1:]`` raises IndexError and the user gets RPC_ERROR. That is how the Contacts
import broke in production. Odoo's own private (underscore) methods cannot be called over RPC and are not checked;
every public method an ncollection_* module overrides is."""
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestApiModelOverrides(TransactionCase):

    def test_no_ncollection_override_drops_api_model(self):
        lost = []
        for name in self.env.registry:
            cls = type(self.env[name])
            for attr in dir(cls):
                if attr.startswith('_'):
                    continue
                final = getattr(cls, attr, None)
                if not callable(final) or getattr(final, '_api_model', False):
                    continue
                owner = next((b for b in cls.__mro__ if attr in b.__dict__), None)
                if not (getattr(owner, '__module__', '') or '').startswith('odoo.addons.ncollection_'):
                    continue
                if any(getattr(b.__dict__.get(attr), '_api_model', False) for b in cls.__mro__[1:]):
                    lost.append('%s.%s (%s)' % (name, attr, owner.__module__))
        self.assertFalse(sorted(set(lost)), 'override(s) dropped @api.model: RPC calls without ids will crash')
