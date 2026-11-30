/** @odoo-module **/
// Requirement 03: the "Add: Contacts" dialog of the Email Marketing pickers shows the search panel of its search view
// (Tags, multi-select, with counts). Odoo's SelectCreateDialog switches the panel off for every dialog; it is switched
// back on ONLY when the field asks for it (context nc_select_search_panel), so every other dialog is unchanged.
// The panel filters on the server: every page, the record count and "Select all" (Odoo's own domain selection, which
// fetches every matching id from the server) follow it - nothing is limited to the 80 rows of one page.
import { patch } from "@web/core/utils/patch";
import { SelectCreateDialog } from "@web/views/view_dialogs/select_create_dialog";

patch(SelectCreateDialog.prototype, {
    setup() {
        super.setup(...arguments);
        if (this.props.context && this.props.context.nc_select_search_panel) {
            this.baseViewProps.display = { ...this.baseViewProps.display, searchPanel: true };
        }
    },
});
