/** @odoo-module **/
/**
 * R04 (release twelve): "Cannot read properties of undefined (reading 'label')" in SelectMenu.onItemSelected when
 * an account type (Equity, ...) is picked on the Chart of Accounts.
 *
 * Root cause (Odoo 19 core): onWillUpdateProps replaces state.choices with props.choices whenever the field
 * re-renders while the menu is open. Grouped selectors (account.AccountTypeSelection passes every option through
 * `groups` and NO flat `choices`) are then left with an EMPTY list, and onItemSelected looks the clicked value up in
 * it to refresh the input text. The value was selected correctly; only the label lookup used the wrong list.
 * Fix: look the label up in the COMPLETE option list (flat choices + every group's choices). Nothing is swallowed:
 * a value that exists in no list still raises exactly as before.
 */
import { patch } from "@web/core/utils/patch";
import { SelectMenu } from "@web/core/select_menu/select_menu";

patch(SelectMenu.prototype, {
    onItemSelected(value) {
        if (!this.props.multiSelect && this.inputRef.el
                && !(this.state.choices || []).some((c) => c.value === value)) {
            const all = [...(this.props.choices || []),
                         ...(this.props.groups || []).flatMap((g) => g.choices || [])];
            const choice = all.find((c) => c.value === value);
            if (choice) {
                // the same steps as the core branch, with the label taken from the complete list
                if (!this.selectedChoice || this.selectedChoice.value !== value) {
                    this.props.onSelect(value);
                    this.inputRef.el.value = choice.label;
                }
                return;
            }
        }
        return super.onItemSelected(value);
    },
});
