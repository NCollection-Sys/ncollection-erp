# N12: the list "Manage columns" dialog pins with a visible Pin / Unpin button, and the column preferences it
# caches for the whole page never depend on a component that may already be destroyed.
import re

from odoo.modules.module import get_module_path
from odoo.tests import TransactionCase, tagged


def _read(module, rel):
    with open(f"{get_module_path(module)}/{rel}", encoding="utf-8") as handle:
        return handle.read()


@tagged("post_install", "-at_install")
class TestListPinControl(TransactionCase):

    def test_pin_is_a_visible_button(self):
        xml = _read("ncollection_core", "static/src/list_columns/list_columns.xml")
        self.assertIn("nc-cols-pin", xml)
        self.assertIn("aria-pressed", xml)
        self.assertNotIn("nc-cols-freeze", xml, "the old checkbox is gone")

    def test_client_limit_matches_server(self):
        js = _read("ncollection_core", "static/src/list_columns/list_columns.js")
        limit = int(re.search(r"MAX_PINNED = (\d+)", js).group(1))
        pref = self.env["ncollection.list.column.pref"]
        key = "res.partner|nc_pin_test"
        names = ["name", "email", "phone", "city", "street", "zip", "vat", "website", "ref"][: limit + 3]
        pref.nc_save(key, names, [], {}, "user", names, "truncate")
        saved = pref.nc_get(key)
        self.assertEqual(len(saved["frozen"]), limit)

    def test_page_wide_caches_use_the_raw_orm(self):
        # a promise from the component-bound ORM never settles once that component is destroyed; cached in a
        # module-level Map it left the NEXT list stuck in willStart (blank Quotations list)
        for module, rel, cache in (
            ("ncollection_core", "static/src/list_columns/list_columns.js", "prefCache.set("),
        ):
            js = _read(module, rel)
            for line in js.splitlines():
                if cache in line:
                    self.assertIn("this.env.services.orm", line, line)
