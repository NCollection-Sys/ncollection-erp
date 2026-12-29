import { Composer } from "@mail/core/common/composer";
import { registerComposerAction } from "@mail/core/common/composer_actions";
import { _t } from "@web/core/l10n/translation";
import { patch } from "@web/core/utils/patch";

async function openFrom(owner, thread, method) {
    const action = await owner.env.services.orm.call("discuss.channel", method, [thread.id]);
    owner.env.services.action.doAction(action);
}

patch(Composer.prototype, {
    get placeholder() {
        return this.thread?.isWhatsapp ? _t("Answer on WhatsApp…") : super.placeholder;
    },
    get isWhatsappClosed() {
        return !this.props.composer.message && Boolean(this.thread?.isWhatsappClosed);
    },
    onClickWhatsappTemplate() {
        openFrom(this, this.thread, "action_nc_wa_template");
    },
});

registerComposerAction("nc-whatsapp-template", {
    condition: ({ composer, owner }) => !composer.message && Boolean(owner.thread?.isWhatsapp),
    icon: "fa fa-file-text-o",
    name: _t("Send a Template"),
    onSelected: ({ owner }) => openFrom(owner, owner.thread, "action_nc_wa_template"),
    sequence: 30,
});
registerComposerAction("nc-whatsapp-interactive", {
    condition: ({ composer, owner }) => !composer.message && Boolean(owner.thread?.isWhatsapp),
    icon: "fa fa-list-ul",
    name: _t("Send an Interactive Message"),
    onSelected: ({ owner }) => openFrom(owner, owner.thread, "action_nc_wa_interactive"),
    sequence: 40,
});
