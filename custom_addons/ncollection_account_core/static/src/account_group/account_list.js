/** @odoo-module **/
// R05 (release twelve): the Chart of Accounts' New is a choice - New Account / New Account Group.
// R01: when the company's Financial Appearance says "Hierarchical Tree View", the same action shows the accounts as a
// tree (NcCoaTree) instead of the table; "Classic List View" (the default) keeps Odoo's table exactly as it was.
import { onWillStart, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { listView } from "@web/views/list/list_view";
import { ListController } from "@web/views/list/list_controller";
import { Dropdown } from "@web/core/dropdown/dropdown";
import { DropdownItem } from "@web/core/dropdown/dropdown_item";
import { NcCoaTree } from "./coa_tree";

export class NcAccountListController extends ListController {
    static template = "ncollection_account_core.NcAccountListController";
    static components = { ...ListController.components, Dropdown, DropdownItem, NcCoaTree };

    setup() {
        super.setup();
        this.ncCoa = useState({ mode: "classic" });
        onWillStart(async () => {
            // a selection dialog (pick an account) always keeps the table
            if (!this.env.inDialog) {
                this.ncCoa.mode = await this.orm.call("ncollection.fin.appearance", "nc_coa_mode", []);
            }
        });
    }

    // N05: the 1-9 code panel (Odoo's search panel) belongs to the table; the tree has its own search and grouping,
    // so it is not shown in Tree mode (Classic keeps it exactly as before).
    get display() {
        const display = super.display;
        return this.ncCoa.mode === "tree" ? { ...display, searchPanel: false } : display;
    }

    async onNcNewGroup() {
        await this.actionService.doAction({
            type: "ir.actions.act_window", res_model: "ncollection.account.group",
            views: [[false, "form"]], target: "current",
        });
    }
}

registry.category("views").add("nc_account_list", { ...listView, Controller: NcAccountListController });
