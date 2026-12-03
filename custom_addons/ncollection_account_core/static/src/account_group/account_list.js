/** @odoo-module **/
// R05 (release twelve): the Chart of Accounts' New is a choice - New Account / New Account Group.
import { registry } from "@web/core/registry";
import { listView } from "@web/views/list/list_view";
import { ListController } from "@web/views/list/list_controller";
import { Dropdown } from "@web/core/dropdown/dropdown";
import { DropdownItem } from "@web/core/dropdown/dropdown_item";

export class NcAccountListController extends ListController {
    static template = "ncollection_account_core.NcAccountListController";
    static components = { ...ListController.components, Dropdown, DropdownItem };

    async onNcNewGroup() {
        await this.actionService.doAction({
            type: "ir.actions.act_window", res_model: "ncollection.account.group",
            views: [[false, "form"]], target: "current",
        });
    }
}

registry.category("views").add("nc_account_list", { ...listView, Controller: NcAccountListController });
