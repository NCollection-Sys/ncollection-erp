/** @odoo-module **/
// Draft > Posted of an invoice as steps to click. A click does exactly what the header's own buttons do (Confirm and
// Edit), under the same conditions: no other step, and no write to the state itself.
import { ConfirmationDialog } from "@web/core/confirmation_dialog/confirmation_dialog";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { StatusBarField, statusBarField } from "@web/views/fields/statusbar/statusbar_field";

export class NcMoveStatusBar extends StatusBarField {
    setup() {
        super.setup();
        this.actionService = useService("action");
        this.dialog = useService("dialog");
    }

    async run(name) {
        const { record } = this.props;
        if (!(await record.save())) {
            return;
        }
        await this.actionService.doActionButton({
            type: "object", name, resModel: record.resModel, resId: record.resId, resIds: [record.resId],
            context: record.context, onClose: () => record.load(),
        });
        await record.load();
    }

    async selectItem(item) {
        const { data } = this.props.record;
        if (data.state === "draft" && item.value === "posted" && !data.hide_post_button) {
            this.dialog.add(ConfirmationDialog, {
                title: _t("Post this document?"),
                body: _t("It gets its number and enters the accounts."),
                confirmLabel: _t("Post"),
                confirm: () => this.run("action_post"),
                cancel: () => {},
            });
        } else if (data.state === "posted" && item.value === "draft" && data.show_reset_to_draft_button) {
            await this.run("button_draft");
        }
    }
}

registry.category("fields").add("nc_move_statusbar", {
    ...statusBarField,
    component: NcMoveStatusBar,
    additionalClasses: ["o_field_statusbar"],
    // the state is read-only on the model, which is why Odoo's own bar is not clickable here
    extractProps: (info, dynamicInfo) => ({ ...statusBarField.extractProps(info, dynamicInfo), isDisabled: !info.options.clickable }),
    fieldDependencies: [{ name: "hide_post_button", type: "boolean" }, { name: "show_reset_to_draft_button", type: "boolean" }],
});
