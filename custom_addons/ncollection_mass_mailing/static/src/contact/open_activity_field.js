/** @odoo-module **/
// Mailing List Contacts: the "Open Activity" column. A real column (header, sort) bound to the Last Activity
// timestamp, so sorting it sorts by the time of the last activity; each cell is an icon that opens that exact
// activity (mailing.contact.action_nc_open_last_activity: the contact's chatter, the message highlighted).
import { Component } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardFieldProps } from "@web/views/fields/standard_field_props";

export class NcOpenActivityField extends Component {
    static template = "ncollection_mass_mailing.NcOpenActivityField";
    static props = { ...standardFieldProps };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.title = _t("Open the last activity");
    }
    get hasActivity() {
        return !!this.props.record.data[this.props.name] && !!this.props.record.resId;
    }
    async open(ev) {
        ev.stopPropagation();                   // the icon, not the row: the row still opens the contact
        const action = await this.orm.call("mailing.contact", "action_nc_open_last_activity", [
            [this.props.record.resId],
        ]);
        await this.action.doAction(action);
    }
}

registry.category("fields").add("nc_open_activity", {
    component: NcOpenActivityField,
    displayName: _t("Open Activity"),
    supportedTypes: ["datetime"],
});
