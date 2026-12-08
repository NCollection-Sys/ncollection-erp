/** @odoo-module **/
// Requirements 09 / 10 on invoice lines (customer invoices, vendor bills, credit notes):
// * Product Image column: the product's picture in a box of the configured size (Form Layout & Field Management,
//   default 30 x 20 mm), the WHOLE image fitted without distortion (object-fit: contain), centred, lazy-loaded; no
//   image = an empty cell, never a broken placeholder.
// * Default lines: a NEW invoice opens with N REAL editable lines (see the patch at the end of this file).
// * Duplicate Line: copies the line's editable values (product, description, quantity, unit, unit price, discount,
//   taxes, analytic) into a NEW line right below it, on a draft invoice only; no id, journal or reconciliation link
//   is copied, and taxes / totals are recomputed by Odoo.
import { Component, onMounted, onWillStart } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { patch } from "@web/core/utils/patch";
import { standardWidgetProps } from "@web/views/widgets/standard_widget_props";
import { standardFieldProps } from "@web/views/fields/standard_field_props";
import { Record } from "@web/model/relational_model/record";
import { ListRenderer } from "@web/views/list/list_renderer";

const settings = new Map(); // document type -> promise (per page load; a failure is never cached)
function lineSettings(orm, moveType) {
    const key = moveType || "out_invoice";
    if (!settings.has(key)) {
        settings.set(key, orm.call("ncollection.form.layout", "nc_line_settings", [key]).catch(() => {
            settings.delete(key);
            return { empty_lines: 0, image_width_px: 113, image_height_px: 76 };
        }));
    }
    return settings.get(key);
}

export class NcLineImage extends Component {
    static template = "ncollection_account_invoice_layout.LineImage";
    static props = { ...standardFieldProps };

    setup() {
        this.orm = useService("orm");
        this.box = { image_width_px: 113, image_height_px: 76 };
        onWillStart(async () => {
            const parent = this.props.record.model.root;
            this.box = await lineSettings(this.env.services.orm, parent && parent.data && parent.data.move_type);
        });
    }
    get productId() {
        const product = this.props.record.data.product_id;
        return product && product.id;
    }
    get hasImage() {
        return !!this.props.record.data[this.props.name];
    }
    get src() {
        return `/web/image/product.product/${this.productId}/image_512`;
    }
    get style() {
        return `inline-size: ${this.box.image_width_px}px; block-size: ${this.box.image_height_px}px;`;
    }
}
registry.category("fields").add("nc_line_image", {
    component: NcLineImage,
    displayName: _t("Product image"),
    supportedTypes: ["binary"],
    listViewWidth: [120, 600], // room for the default 30 mm box
});

export class NcDuplicateLine extends Component {
    static template = "ncollection_account_invoice_layout.DuplicateLine";
    static props = { ...standardWidgetProps };

    get canDuplicate() {
        const parent = this.props.record._parentRecord;
        const type = this.props.record.data.display_type;
        return !!parent && parent.data.state === "draft" && (!type || type === "product") && !this.props.readonly;
    }
    async duplicate(ev) {
        ev.stopPropagation();
        const record = this.props.record;
        const parent = record._parentRecord;
        const list = parent.data.invoice_line_ids;
        const index = list.records.indexOf(record);
        const d = record.data;
        const m2o = (v) => (v && v.id) || false;
        const context = {
            default_product_id: m2o(d.product_id),
            default_name: d.name || "",
            default_quantity: d.quantity,
            default_product_uom_id: m2o(d.product_uom_id),
            default_price_unit: d.price_unit,
            default_discount: d.discount,
            default_tax_ids: [[6, 0, d.tax_ids ? d.tax_ids.currentIds : []]],
            default_sequence: d.sequence,
        };
        if (d.analytic_distribution) {
            context.default_analytic_distribution = d.analytic_distribution;
        }
        if (d.account_id) {
            context.default_account_id = m2o(d.account_id);
        }
        await list.addNewRecordAtIndex(index + 1, { context, mode: "readonly" });
    }
}
registry.category("view_widgets").add("nc_duplicate_line", {
    component: NcDuplicateLine,
    listViewWidth: 32,
});

// Requirement 09: the default lines of a NEW invoice are REAL lines (models/placeholder_lines.py) flagged
// nc_placeholder. Any edit the user makes to one clears its flag, so the server keeps it; a line still flagged when
// the invoice is saved is discarded there. Reordering alone (sequence) is not an edit.
patch(Record.prototype, {
    async update(changes, options) {
        if (
            this.resModel === "account.move.line" &&
            this.data.nc_placeholder &&
            !("nc_placeholder" in changes) &&
            Object.keys(changes).some((name) => name !== "sequence")
        ) {
            changes = { ...changes, nc_placeholder: false };
        }
        return super.update(changes, options);
    },
});

// Requirements 09 / 11: a draft invoice / bill / credit note offers the configured number of REAL editable lines.
// * ONE onchange (the list's own _loadNewRecord, with the parent's values and default_nc_placeholder) gives the values
//   of one blank line; the N lines are then applied in ONE applyCommands: one render, no rows appearing one by one,
//   no request per line.
// * NEW document: N lines. Saved DRAFT reopened: topped up to N lines (saved lines are never duplicated or touched).
// * The flag is cleared by any edit (Record.update patch above); a line still flagged is discarded on save by the
//   server (placeholder_lines.py). Adding them never makes the document dirty: leaving saves nothing extra.
patch(ListRenderer.prototype, {
    setup() {
        super.setup(...arguments);
        if (this.ncIsInvoiceLines) {
            onMounted(() => this.ncAddPlaceholderLines());
        }
    },
    async ncAddPlaceholderLines() {
        const list = this.props.list;
        const root = list.model.root;
        if (!root || root._ncPlaceholdersDone || root.data.state !== "draft" || this.props.readonly) {
            return;
        }
        root._ncPlaceholdersDone = true;
        const s = await lineSettings(this.env.services.orm, root.data.move_type);
        const wanted = Math.min(s.empty_lines || 0, 30);
        const missing = wanted - list.records.length;
        if (missing <= 0) {
            return;
        }
        const t0 = performance.now();
        const wasDirty = root.dirty;
        try {
            const changes = {};
            if (list.config.relationField) {
                changes[list.config.relationField] = root._getChanges();
                if (!root.isNew) {
                    changes[list.config.relationField].id = root.resId;
                }
            }
            const values = await list.model._loadNewRecord(
                {
                    resModel: list.resModel,
                    activeFields: list.activeFields,
                    fields: list.fields,
                    context: Object.assign({}, list.context, { default_nc_placeholder: true }),
                },
                { changes, evalContext: list.evalContext }
            );
            const handle = list.handleField;
            let seq = handle && list.records.length ? list.records[list.records.length - 1].data[handle] || 0 : 0;
            const commands = [];
            for (let i = 0; i < missing; i++) {
                const line = { ...values, nc_placeholder: true };
                if (handle) {
                    line[handle] = ++seq;
                }
                commands.push([0, 0, line]);
            }
            await list.applyCommands(commands);
            await list.model.mutex.exec(() => {}); // the parent update of the lines has settled
        } finally {
            root.dirty = wasDirty;
        }
        // measurable in the browser (performance timeline), never shown to the user
        performance.mark?.("nc_default_lines_ready", { detail: { lines: missing, ms: performance.now() - t0 } });
    },
});
