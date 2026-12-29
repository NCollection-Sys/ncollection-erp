/** @odoo-module **/
import { Component, onWillStart, useState } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { deserializeDateTime, formatDateTime } from "@web/core/l10n/dates";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardWidgetProps } from "@web/views/widgets/standard_widget_props";

const MODEL = "ncollection.einvoice.config";

/**
 * Settings > E-Invoicing. A switch or a choice is saved the moment it is changed; the company's identifiers have a Save
 * button of their own. The server (models/settings_page.py) decides who may read and change what.
 */
export class EinvoiceSettings extends Component {
    static template = "ncollection_uae_einvoicing.Settings";
    static props = { ...standardWidgetProps };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        this.state = useState({ data: null, details: {}, busy: false, checking: 0 });
        onWillStart(async () => this.take(await this.orm.call(MODEL, "nc_page_data", [])));
        this.sending = [
            { name: "auto_send", label: _t("Send automatically after posting"),
              help: _t("Nobody has to press Send. What the official rules refuse stays unsent and says why.") },
            { name: "email_pdf_copy", label: _t("E-mail the PDF to buyers who are not on e-invoicing"),
              help: _t("Sent once the provider has reported the invoice.") },
        ];
        this.identifiers = [
            { name: "nc_trn", label: _t("Tax Registration Number (TRN)"), length: 15 },
            { name: "nc_tin", label: _t("Tax Identification Number (TIN)"), length: 10 },
            { name: "company_registry", label: _t("Registration number"), length: 60 },
            { name: "nc_legal_reg_authority", label: _t("Registration authority"), length: 100 },
        ];
        this.lists = [
            { key: "tax_map", label: _t("Tax mapping") },
            { key: "payment_map", label: _t("Payment means mapping") },
            { key: "holidays", label: _t("Official holidays") },
            { key: "webhooks", label: _t("Webhook log") },
            { key: "monitoring", label: _t("Monitoring") },
            { key: "advanced", label: _t("Deadlines and other options") },
        ];
    }

    take(data) {
        this.state.data = data;
        this.state.details = { ...data.details };
    }

    get data() {
        return this.state.data;
    }

    get detailsChanged() {
        return Object.keys(this.data.details).some((name) => this.data.details[name] !== this.state.details[name]);
    }

    get endpoint() {
        return this.data.details.nc_tin ? `0235:${this.data.details.nc_tin}` : "-";
    }

    when(value) {
        return value ? formatDateTime(deserializeDateTime(value)) : _t("never");
    }

    async save(values) {
        if (this.state.busy) {
            return;
        }
        this.state.busy = true;
        try {
            this.take(await this.orm.call(MODEL, "nc_page_save", [values]));
            this.notification.add(_t("Saved"), { type: "success" });
        } finally {
            this.state.busy = false;
        }
    }

    /** The control goes back to what is stored when the server refuses. */
    async change(ev, name, value) {
        try {
            await this.save({ [name]: value });
        } finally {
            const stored = this.data.config[name];
            if (ev.target.type === "checkbox") {
                ev.target.checked = Boolean(stored);
            } else if (ev.target.type !== "radio") {
                ev.target.value = stored || "";
            }
        }
    }

    saveDetails() {
        const changed = {};
        for (const [name, value] of Object.entries(this.state.details)) {
            if (value !== this.data.details[name]) {
                changed[name] = value;
            }
        }
        return this.save(changed);
    }

    async check(provider) {
        await this.orm.call("ncollection.einvoice.provider", "action_nc_check", [[provider.id]]);
        this.notification.add(_t("The connection is being checked. The answer appears here in a moment."), { type: "info" });
        this.take(await this.orm.call(MODEL, "nc_page_data", []));
    }

    async refresh() {
        this.take(await this.orm.call(MODEL, "nc_page_data", []));
    }

    openProvider(provider) {
        return this.open("ncollection.einvoice.provider", provider.id);
    }

    openRecent(record) {
        return this.open("ncollection.einvoice", record.id);
    }

    open(model, id) {
        return this.action.doAction({ type: "ir.actions.act_window", res_model: model, res_id: id, views: [[false, "form"]] });
    }

    async link(key) {
        return this.action.doAction(await this.orm.call(MODEL, "nc_page_link", [key]));
    }

    async preview() {
        return this.action.doAction(await this.orm.call(MODEL, "nc_page_preview", []));
    }
}

registry.category("view_widgets").add("nc_einvoice_settings", { component: EinvoiceSettings });
