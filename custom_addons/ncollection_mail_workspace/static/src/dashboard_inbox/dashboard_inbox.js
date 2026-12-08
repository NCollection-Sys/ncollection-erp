/** @odoo-module **/
// N03: the Email Marketing dashboard opens the real Inbox (the mail workspace), for mailbox users only.
import { onWillStart } from "@odoo/owl";
import { patch } from "@web/core/utils/patch";
import { user } from "@web/core/user";
import { NcMarketingDashboard } from "@ncollection_mass_mailing/dashboard/dashboard";

patch(NcMarketingDashboard.prototype, {
    setup() {
        super.setup(...arguments);
        this.ncCanInbox = false;
        onWillStart(async () => {
            this.ncCanInbox = await user.hasGroup("ncollection_mail_workspace.group_mail_workspace_user");
        });
    },
    openInbox() {
        return this.action.doAction("ncollection_mail_workspace.action_nc_mail_workspace");
    },
});
