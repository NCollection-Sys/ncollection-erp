/** @odoo-module **/
// The history of a Contact includes what was written on its mailing contact (models/mailing_contact_unified.py): those
// messages are its own, so they carry no "on <record>" mention and show their delivery status like the others.
import { Message } from "@mail/core/common/message";
import { patch } from "@web/core/utils/patch";

patch(Message.prototype, {
    get ncIsOwnMessage() {
        const { message, thread } = this.props;
        return Boolean(
            message.thread?.eq(thread) ||
                (thread?.model === "res.partner" && message.thread?.model === "mailing.contact")
        );
    },
    get isPersistentMessageFromAnotherThread() {
        return super.isPersistentMessageFromAnotherThread && !this.ncIsOwnMessage;
    },
});
