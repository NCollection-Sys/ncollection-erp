import { Chatter } from "@mail/chatter/web_portal/chatter";
import { _t } from "@web/core/l10n/translation";
import { patch } from "@web/core/utils/patch";

patch(Chatter.prototype, {
    async onClickWhatsapp() {
        const saved = await this.props.saveRecord?.();
        if (saved === false || !this.state.thread?.id) {
            return;
        }
        const { model, id } = this.state.thread;
        this.env.services.action.doAction(
            {
                type: "ir.actions.act_window",
                name: _t("Send WhatsApp Message"),
                res_model: "ncollection.whatsapp.composer",
                views: [[false, "form"]],
                target: "new",
                context: { active_model: model, active_id: id, active_ids: [id] },
            },
            { onClose: () => this.load(this.state.thread, ["messages"]) }
        );
    },
});
