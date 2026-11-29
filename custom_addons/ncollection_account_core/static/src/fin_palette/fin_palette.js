/** @odoo-module **/
// Request 09.2 + Financial Appearance: the company's colours and zero display, from the session, on the document
// root (CSS custom properties + data attributes); fin_palette.scss does the styling. Presentation only.
import { session } from "@web/session";
import { patch } from "@web/core/utils/patch";
import { ListRenderer } from "@web/views/list/list_renderer";
import { MonetaryField } from "@web/views/fields/monetary/monetary_field";
import { registry } from "@web/core/registry";

const root = document.documentElement;
root.dataset.ncFinPalette = session.nc_fin_palette || "blue_red";

const appearance = session.nc_fin_appearance || { custom: false, zero: "number", tint: false };
const TOKENS = {
    debit_color: "--nc-fin-debit", credit_color: "--nc-fin-credit", in_color: "--nc-fin-in",
    out_color: "--nc-fin-out", type_in_color: "--nc-fin-type-in", type_out_color: "--nc-fin-type-out",
    status_done_color: "--nc-fin-st-done", status_progress_color: "--nc-fin-st-progress",
    status_pending_color: "--nc-fin-st-pending", status_cancel_color: "--nc-fin-st-cancel",
};
const HEX = /^#[0-9a-fA-F]{6}$/;
if (appearance.custom) {
    root.dataset.ncFinCustom = "1";
    for (const [key, token] of Object.entries(TOKENS)) {
        if (HEX.test(appearance[key] || "")) {
            root.style.setProperty(token, appearance[key]); // validated server-side too: hex only
        }
    }
    if (appearance.tint) {
        root.dataset.ncFinTint = "1";
    }
}
if (appearance.zero === "dash") {
    root.dataset.ncFinZero = "dash";
}

// direction of a row, from its own data (no extra request): payments, journal items, bank transactions
export function finDirection(data) {
    if (!data) {
        return false;
    }
    if (data.payment_type === "inbound" || data.direction === "in" || data.amount_in > 0) {
        return "in";
    }
    if (data.payment_type === "outbound" || data.direction === "out" || data.amount_out > 0) {
        return "out";
    }
    if (typeof data.amount_signed === "number" && data.amount_signed !== 0) {
        return data.amount_signed > 0 ? "in" : "out"; // a payment's signed amount: positive received, negative paid
    }
    if (typeof data.debit === "number" && typeof data.credit === "number") {
        return data.debit > 0 ? "debit" : data.credit > 0 ? "credit" : false;
    }
    return false;
}

patch(ListRenderer.prototype, {
    getRowClass(record) {
        const classes = super.getRowClass(record);
        if (!root.dataset.ncFinCustom) {
            return classes;
        }
        const direction = finDirection(record.data);
        return direction ? `${classes} o_nc_fin_row_${direction}` : classes;
    },
});

// zero amounts: "—" instead of 0.00 when the company chose it, in read-only display only (editing shows the number)
patch(MonetaryField.prototype, {
    get formattedValue() {
        if (root.dataset.ncFinZero === "dash" && this.props.readonly && this.value === 0) {
            return "—";
        }
        return super.formattedValue;
    },
});

// read-only list cells and totals format through the shared "monetary" formatter (not the field component)
const formatters = registry.category("formatters");
const formatMonetary = formatters.get("monetary");
formatters.add("monetary", (value, options) => {
    if (root.dataset.ncFinZero === "dash" && value === 0) {
        return "—";
    }
    return formatMonetary(value, options);
}, { force: true });
