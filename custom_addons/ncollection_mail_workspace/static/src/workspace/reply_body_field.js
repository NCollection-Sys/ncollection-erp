/** @odoo-module **/
/* REQ-002: the writing area of a reply. Odoo's own rich-text field, opened with the cursor on its first (empty) line,
   above the signature, so typing starts where the answer belongs. */
import { HtmlField, htmlField } from "@html_editor/fields/html_field";
import { registry } from "@web/core/registry";

export class ReplyBodyField extends HtmlField {
    onEditorLoad(editor) {
        super.onEditorLoad(editor);
        // the form itself focuses nothing (disable_autofocus): the editor only has to be on the page
        setTimeout(() => {
            const first = editor.editable?.isConnected && editor.editable.firstElementChild;
            if (first && !editor.isDestroyed) {
                editor.shared.selection.setCursorStart(first);
                editor.shared.selection.focusEditable();
            }
        }, 150);
    }
}

registry.category("fields").add("nc_reply_body", {
    ...htmlField,
    component: ReplyBodyField,
    additionalClasses: [...(htmlField.additionalClasses || []), "o_field_html"],  // Odoo's own layout of the editor
});
