import { Failure } from "@mail/core/common/failure_model";
import { Message } from "@mail/core/common/message_model";
import { Notification } from "@mail/core/common/notification_model";
import { MessagingMenu } from "@mail/core/public_web/messaging_menu";
import { _t } from "@web/core/l10n/translation";
import { patch } from "@web/core/utils/patch";

const STATUS = {
    outgoing: ["fa fa-clock-o", _t("In queue")],
    sent: ["nc_wa_tick", _t("Sent")],
    delivered: ["nc_wa_ticks", _t("Delivered")],
    read: ["nc_wa_ticks", _t("Read")],
    replied: ["nc_wa_ticks", _t("Answered")],
    error: ["fa fa-exclamation-circle", _t("Not delivered")],
    bounced: ["fa fa-exclamation-circle", _t("Not delivered")],
    cancel: ["fa fa-ban", _t("Not sent")],
};
const REASONS = {
    nc_wa_account: _t("Account Error"),
    nc_wa_blocklist: _t("Blocklisted Phone Number"),
    nc_wa_network: _t("Network Error"),
    nc_wa_window: _t("The conversation is closed"),
    nc_wa_phone: _t("Wrong Number Format"),
    nc_wa_template: _t("Template Refused"),
    nc_wa_file: _t("File Not Accepted"),
    nc_wa_rate: _t("Sending Limit Reached"),
    nc_wa_unknown: _t("Unknown Error"),
};

patch(Message.prototype, {
    get whatsappFailed() {
        return ["error", "bounced", "cancel"].includes(this.nc_wa_status);
    },
    get whatsappIcon() {
        return STATUS[this.nc_wa_status]?.[0];
    },
    get whatsappTitle() {
        const title = STATUS[this.nc_wa_status]?.[1]?.toString();
        return this.nc_wa_reason ? `${title}: ${this.nc_wa_reason}` : title;
    },
});

patch(Notification.prototype, {
    get failureMessage() {
        return REASONS[this.failure_type]?.toString() ?? super.failureMessage;
    },
    get icon() {
        return this.notification_type === "whatsapp" ? "fa fa-whatsapp" : super.icon;
    },
    get label() {
        return this.notification_type === "whatsapp" ? _t("WhatsApp") : super.label;
    },
});

patch(Failure.prototype, {
    get iconSrc() {
        return this.type === "whatsapp"
            ? "/ncollection_whatsapp/static/description/icon.png"
            : super.iconSrc;
    },
    get body() {
        if (this.type !== "whatsapp") {
            return super.body;
        }
        return this.notifications.length === 1 && this.lastMessage?.thread
            ? _t("A WhatsApp message could not be sent on “%(record_name)s”", {
                  record_name: this.lastMessage.thread.display_name,
              })
            : _t("Some WhatsApp messages could not be sent");
    },
});

patch(MessagingMenu.prototype, {
    getFailureNotificationName(failure) {
        return failure.type === "whatsapp"
            ? _t("WhatsApp Failure: %(modelName)s", { modelName: failure.modelName })
            : super.getFailureNotificationName(...arguments);
    },
    openFailureView(failure) {
        if (failure.type !== "whatsapp") {
            return super.openFailureView(failure);
        }
        this.env.services.action.doAction({
            name: _t("WhatsApp Failures"),
            type: "ir.actions.act_window",
            res_model: failure.resModel,
            views: [
                [false, "list"],
                [false, "form"],
            ],
            target: "current",
            domain: [["message_ids.notification_ids", "any", [
                ["notification_type", "=", "whatsapp"],
                ["notification_status", "in", ["exception", "bounce"]],
            ]]],
            context: { create: false },
        });
        this.dropdown.close();
    },
});
