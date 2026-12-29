import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { TextField, textField } from "@web/views/fields/text/text_field";

/** The message's text, with a button that adds the next placeholder where the cursor is. */
export class WhatsappBodyField extends TextField {
    static template = "ncollection_whatsapp.BodyField";

    addVariable() {
        const el = this.textareaRef.el;
        const text = el.value;
        const named = this.props.record.data.variable_type === "name";
        const used = [...text.matchAll(/{{\s*(\d+)\s*}}/g)].map((m) => Number(m[1]));
        let mark = `{{${Math.max(0, ...used) + 1}}}`;
        if (named) {
            let index = 1;
            while (text.includes(`{{value_${index}}}`)) {
                index++;
            }
            mark = `{{value_${index}}}`;
        }
        const start = el.selectionStart ?? text.length;
        const value = text.slice(0, start) + mark + text.slice(el.selectionEnd ?? start);
        this.props.record.update({ [this.props.name]: value });
        el.value = value;
        el.focus();
        el.setSelectionRange(start + mark.length, start + mark.length);
    }
}

export const whatsappBodyField = { ...textField, component: WhatsappBodyField, displayName: _t("WhatsApp text") };
registry.category("fields").add("nc_wa_body", whatsappBodyField);
