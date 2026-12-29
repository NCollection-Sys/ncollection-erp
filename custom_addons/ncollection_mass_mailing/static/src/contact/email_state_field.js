/** @odoo-module **/
// Mailing List Contacts: the state of the last e-mail sent to each contact (models/email_tracking.py). A replied
// e-mail was read, so both are said. Nothing is shown for a contact who was never written to.
import { Component } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { formatDateTime } from "@web/core/l10n/dates";
import { registry } from "@web/core/registry";
import { standardFieldProps } from "@web/views/fields/standard_field_props";

const PILLS = {
    read: () => [{ text: _t("Read"), tone: "info" }],
    unread: () => [{ text: _t("Unread"), tone: "neutral" }],
    replied: () => [
        { text: _t("Replied"), tone: "success" },
        { text: _t("Read"), tone: "info" },
    ],
    sent: () => [{ text: _t("E-mail sent"), tone: "neutral" }],
    failed: () => [{ text: _t("Not delivered"), tone: "error" }],
};

export function emailStatePills(state) {
    const make = PILLS[state];
    return make ? make() : [];
}

function hint(data) {
    const lines = [];
    if (data.nc_email_sent_on) {
        lines.push(_t("Sent on %s", formatDateTime(data.nc_email_sent_on)));
    }
    if (data.nc_email_opened_on) {
        lines.push(_t("Opened on %s", formatDateTime(data.nc_email_opened_on)));
    }
    if (data.nc_email_state === "sent") {
        lines.push(_t("Opening is not known for this e-mail"));
    }
    return lines.join("\n");
}

export class NcEmailStateField extends Component {
    static template = "ncollection_mass_mailing.NcEmailStateField";
    static props = { ...standardFieldProps };
    get pills() {
        return emailStatePills(this.props.record.data[this.props.name]);
    }
    get hint() {
        return hint(this.props.record.data);
    }
}

const fieldDependencies = [
    { name: "nc_email_sent_on", type: "datetime", readonly: true },
    { name: "nc_email_opened_on", type: "datetime", readonly: true },
];
registry.category("fields").add("nc_email_state", {
    component: NcEmailStateField,
    displayName: _t("Email Status"),
    listViewWidth: 140, // two pills side by side
    supportedTypes: ["selection"],
    fieldDependencies,
});
