/** @odoo-module **/
// Requirement 04: "Send Email" in the chatter bar of a mailing contact, beside Send message / Log note / Activity.
// It saves the record if needed and opens Odoo's own composer through mailing.contact.action_nc_send_email (the
// server decides the recipient and refuses an invalid or blacklisted address). Nothing is sent before Send.
import { Chatter } from "@mail/chatter/web_portal/chatter";
import { patch } from "@web/core/utils/patch";

patch(Chatter.prototype, {
    get ncCanSendEmail() {
        return this.props.threadModel === "mailing.contact" && !!this.props.threadId;
    },
    async ncSendEmail() {
        if (this.props.saveRecord) {
            await this.props.saveRecord();
        }
        const action = await this.env.services.orm.call("mailing.contact", "action_nc_send_email", [
            [this.props.threadId],
        ]);
        await this.env.services.action.doAction(action, {
            onClose: () => this.load?.(this.state.thread, ["messages"]),
        });
    },
});
