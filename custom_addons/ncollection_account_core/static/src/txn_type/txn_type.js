/** @odoo-module **/
// R06 (release twelve): the Type badge of the journal Transactions (Payment / Receipt / Internal Transfer, each in its
// company colour) and the live colour preview on Financial Appearance. Presentation only: the value is the server's.
import { Component } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { _t } from "@web/core/l10n/translation";
import { standardFieldProps } from "@web/views/fields/standard_field_props";

const HEX = /^#[0-9a-fA-F]{6}$/;

export class NcTxnTypeBadge extends Component {
    static template = "ncollection_account_core.NcTxnTypeBadge";
    static props = { ...standardFieldProps };
    get value() {
        return this.props.record.data[this.props.name];
    }
    get label() {
        // the requested business wording (Arabic: دفع / قبض / تحويل داخلي), whatever other labels the module uses
        const labels = { payment: _t("Payment"), receipt: _t("Receipt"), transfer: _t("Internal Transfer") };
        if (labels[this.value]) {
            return labels[this.value];
        }
        const selection = this.props.record.fields[this.props.name].selection || [];
        const found = selection.find(([key]) => key === this.value);
        return found ? found[1] : "";
    }
}
registry.category("fields").add("nc_txn_type_badge", {
    component: NcTxnTypeBadge, supportedTypes: ["selection"],
});

export class NcTxnPreview extends Component {
    static template = "ncollection_account_core.NcTxnPreview";
    static props = { ...standardFieldProps };
    get style() {
        const value = this.props.record.data[this.props.name];
        return HEX.test(value || "") ? `background-color: ${value} !important;` : "";
    }
    get text() {
        // literal _t calls so the three words are extracted for translation
        const labels = {
            txn_payment_color: _t("Payment"), txn_receipt_color: _t("Receipt"),
            txn_transfer_color: _t("Internal Transfer"),
        };
        return labels[this.props.name] || "";
    }
}
registry.category("fields").add("nc_txn_preview", {
    component: NcTxnPreview, supportedTypes: ["char"],
});
