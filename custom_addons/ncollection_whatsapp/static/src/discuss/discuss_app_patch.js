import { fields } from "@mail/core/common/record";
import { DiscussApp } from "@mail/core/public_web/discuss_app_model";
import { MessagingMenu } from "@mail/core/public_web/messaging_menu";
import { _t } from "@web/core/l10n/translation";
import { patch } from "@web/core/utils/patch";

patch(DiscussApp.prototype, {
    setup() {
        super.setup(...arguments);
        this.whatsappCategory = fields.One("DiscussAppCategory", {
            compute() {
                return {
                    extraClass: "o-mail-DiscussSidebarCategory-whatsapp",
                    hideWhenEmpty: true,
                    icon: "fa fa-whatsapp",
                    id: "ncollection_whatsapp.category",
                    name: _t("WhatsApp"),
                    sequence: 20,
                };
            },
            eager: true,
        });
    },
});

patch(MessagingMenu.prototype, {
    get _tabs() {
        const items = super._tabs;
        const conversations = Object.values(this.store.Thread.records).filter(
            (thread) => thread.channel_type === "whatsapp"
        );
        if (conversations.length) {
            items.push({
                counter: conversations.filter((t) => t.self_member_id?.message_unread_counter > 0).length,
                id: "whatsapp",
                icon: "fa fa-whatsapp",
                activeIcon: "fa fa-whatsapp",
                label: _t("WhatsApp"),
                sequence: 55,
            });
        }
        return items;
    },
});
