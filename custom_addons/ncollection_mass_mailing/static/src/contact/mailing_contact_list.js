/** @odoo-module **/
// REQ-003 (supersedes Email Marketing R03): a row of Mailing List Contacts opens the SAME mailing-contact form as
// the Kanban card, the search result and the smart buttons - one experience for one record: the mailing identity
// (lists, opt-out, bounces, campaign history, Last Activity, the marketing chatter with Send Email) plus the linked
// Contact's values. The complete Contacts form stays one click away ("Open Contact" in the form header,
// mailing.contact.action_nc_open_contact, which still decides safely which Contact that is). Nothing is linked by
// e-mail on the way. The view is kept registered so the js_class of existing list views stays valid.
import { registry } from "@web/core/registry";
import { listView } from "@web/views/list/list_view";
import { ListController } from "@web/views/list/list_controller";

export class NcMailingContactListController extends ListController {}

registry.category("views").add("nc_mailing_contact_list", {
    ...listView,
    Controller: NcMailingContactListController,
});
