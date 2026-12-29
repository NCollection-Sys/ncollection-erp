import { fields } from "@mail/core/common/record";
import { Thread } from "@mail/core/common/thread_model";
import { patch } from "@web/core/utils/patch";

patch(Thread.prototype, {
    setup() {
        super.setup(...arguments);
        this.nc_wa_offered = false;
        this.nc_wa_number = undefined;
        this.nc_wa_partner_id = fields.One("res.partner");
        this.nc_wa_valid_until = fields.Datetime();
    },
    get isWhatsapp() {
        return this.channel_type === "whatsapp";
    },
    /** 24 hours after the customer's last message only a template may be sent. */
    get isWhatsappClosed() {
        return this.isWhatsapp && (!this.nc_wa_valid_until || this.nc_wa_valid_until < luxon.DateTime.now());
    },
    _computeDiscussAppCategory() {
        return this.isWhatsapp ? this.store.discuss.whatsappCategory : super._computeDiscussAppCategory();
    },
    get avatarUrl() {
        return this.isWhatsapp
            ? this.nc_wa_partner_id?.avatarUrl ?? this.store.DEFAULT_AVATAR
            : super.avatarUrl;
    },
    get hasMemberList() {
        return this.isWhatsapp || super.hasMemberList;
    },
    get allowedToLeaveChannelTypes() {
        return [...super.allowedToLeaveChannelTypes, "whatsapp"];
    },
    get allowCalls() {
        return !this.isWhatsapp && super.allowCalls;
    },
    get composerDisabled() {
        return this.isWhatsappClosed || super.composerDisabled;
    },
    setAsDiscussThread() {
        super.setAsDiscussThread(...arguments);
        if (this.store.env.services.ui.isSmall && this.isWhatsapp) {
            this.store.discuss.activeTab = "whatsapp";
        }
    },
});
