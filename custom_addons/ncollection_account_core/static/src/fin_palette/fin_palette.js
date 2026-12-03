/** @odoo-module **/
// Request 09.2 + Financial Appearance: the company's colours and zero display, from the session, on the document
// root (CSS custom properties + data attributes); fin_palette.scss does the styling. Presentation only.
import { markup } from "@odoo/owl";
import { escape } from "@web/core/utils/strings";
import { session } from "@web/session";
import { patch } from "@web/core/utils/patch";
import { ListRenderer } from "@web/views/list/list_renderer";
import { MonetaryField } from "@web/views/fields/monetary/monetary_field";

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

// zero amounts: "—" instead of 0.00 when the company chose it, ONLY in the cells of the financial tables (never in
// totals / aggregates, pivots, kanban, reports or while editing: there a zero stays 0.00)
export const FIN_ZERO_MODELS = new Set([
    "account.move", "account.move.line", "account.payment", "account.bank.statement.line",
    "ncollection.journal.transaction",
]);

function dashZero(resModel, fieldType, value) {
    return root.dataset.ncFinZero === "dash" && FIN_ZERO_MODELS.has(resModel) && fieldType === "monetary"
        && value === 0;
}

patch(ListRenderer.prototype, {
    getFormattedValue(column, record) {
        const field = record.fields[column.name];
        if (field && dashZero(record.resModel, field.type, record.data[column.name])) {
            // the dash is what is seen; the real value (0.00) is what assistive technology reads
            const real = super.getFormattedValue(column, record);
            return markup(`<span aria-hidden="true">—</span><span class="visually-hidden">${escape(real)}</span>`);
        }
        return super.getFormattedValue(column, record);
    },
});

patch(MonetaryField.prototype, {
    // read by fin_palette.xml: the dash is shown, formattedValue (0.00) stays what is read aloud
    get ncZeroDash() {
        const record = this.props.record;
        return Boolean(this.props.readonly && record && dashZero(record.resModel, "monetary", this.value)
            && this.env.config?.viewType === "list");
    },
});

// R06 (release twelve): the three business transaction types (Payment / Receipt / Internal Transfer) of the bank /
// cash journal Transactions, each in its own company colour - with or without "Custom colours".
const TXN_TOKENS = {
    txn_payment_color: "--nc-txn-payment", txn_receipt_color: "--nc-txn-receipt",
    txn_transfer_color: "--nc-txn-transfer",
};
for (const [key, token] of Object.entries(TXN_TOKENS)) {
    const value = (appearance.txn || {})[key];
    if (HEX.test(value || "")) {
        root.style.setProperty(token, value);
    }
}
