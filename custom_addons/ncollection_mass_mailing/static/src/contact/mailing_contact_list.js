/** @odoo-module **/
// Email Marketing R03 (after e3c808bb): a row of Mailing List Contacts opens the CONTACT's complete form (every
// standard, custom and module field, with its stored values) - the server decides where a click goes
// (mailing.contact.action_nc_open_contact: the linked Contact; a pre-filled new Contact when none has the e-mail;
// the mailing-contact form when the Contact cannot be chosen safely). Coming from a Contact's own "Email Marketing"
// button, a click stays on the mailing record (subscriptions, opt-out, campaign history).
import { registry } from "@web/core/registry";
import { listView } from "@web/views/list/list_view";
import { ListController } from "@web/views/list/list_controller";

export class NcMailingContactListController extends ListController {
    async openRecord(record) {
        if (this.props.context.nc_stay_on_mailing_contact || !record.resId) {
            return super.openRecord(...arguments);
        }
        const action = await this.orm.call("mailing.contact", "action_nc_open_contact", [[record.resId]]);
        if (action.res_model === "mailing.contact") {
            return super.openRecord(...arguments); // keep Odoo's own navigation (pager over the list) for this case
        }
        return this.actionService.doAction(action);
    }
}

registry.category("views").add("nc_mailing_contact_list", {
    ...listView,
    Controller: NcMailingContactListController,
});
