/** @odoo-module **/
// One contact, one form: a row or a card of the mailing contacts opens the CONTACT, in the same form as the Contacts
// application (mailing.contact.nc_open_contact decides, as the user), with the previous / next arrows over the rows
// shown. Only a mailing contact without a usable Contact keeps its own form.
import { registry } from "@web/core/registry";
import { listView } from "@web/views/list/list_view";
import { ListController } from "@web/views/list/list_controller";
import { kanbanView } from "@web/views/kanban/kanban_view";
import { KanbanController } from "@web/views/kanban/kanban_controller";

async function openContact(controller, record, newWindow) {
    if (controller.env.inDialog || !record.resId) {
        return false; // a dialog selects the row, it does not open it
    }
    const { orm, action } = controller.env.services;
    const shown = controller.model.root.records.map((r) => r.resId);
    const res = await orm.call("mailing.contact", "nc_open_contact", [record.resId, shown]);
    if (!res.action) {
        return false;
    }
    await action.doAction(res.action, { newWindow, props: res.res_ids.length ? { resIds: res.res_ids } : {} });
    return true;
}

export class NcMailingContactListController extends ListController {
    async openRecord(record, options = {}) {
        if (await record.isDirty()) {
            await record.save();
        }
        if (!(await openContact(this, record, options.newWindow))) {
            return super.openRecord(record, options);
        }
    }
}

export class NcMailingContactKanbanController extends KanbanController {
    async openRecord(record, options = {}) {
        if (!(await openContact(this, record, options.newWindow))) {
            return super.openRecord(record, options);
        }
    }
}

registry.category("views").add("nc_mailing_contact_list", { ...listView, Controller: NcMailingContactListController });
registry.category("views").add("nc_mailing_contact_kanban", {
    ...kanbanView,
    Controller: NcMailingContactKanbanController,
});
