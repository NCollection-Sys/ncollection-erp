/** @odoo-module **/
// Requirements 09 / 10 on invoice lines (customer invoices, vendor bills, credit notes):
// * Product Image column: the product's picture in a box of the configured size (Form Layout & Field Management,
//   default 30 x 20 mm), the WHOLE image fitted without distortion (object-fit: contain), centred, lazy-loaded; no
//   image = an empty cell, never a broken placeholder.
// * Default empty lines: a NEW draft invoice offers N empty, clickable rows. They are not records - nothing is saved,
//   posted, totalled or printed - until a row is clicked, which adds a real line through Odoo's own "Add a line".
// * Duplicate Line: copies the line's editable values (product, description, quantity, unit, unit price, discount,
//   taxes, analytic) into a NEW line right below it, on a draft invoice only; no id, journal or reconciliation link
//   is copied, and taxes / totals are recomputed by Odoo.
import { Component, onWillStart } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { patch } from "@web/core/utils/patch";
import { standardWidgetProps } from "@web/views/widgets/standard_widget_props";
import { standardFieldProps } from "@web/views/fields/standard_field_props";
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
            this.box = await lineSettings(this.orm, parent && parent.data && parent.data.move_type);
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

// default empty lines on a NEW draft invoice: clickable filler rows, never records
patch(ListRenderer.prototype, {
    setup() {
        super.setup(...arguments);
        this.ncEmptyLines = 0;
        if (this.ncIsInvoiceLines) {
            onWillStart(async () => {
                const parent = this.props.list.model.root;
                const s = await lineSettings(this.orm, parent && parent.data && parent.data.move_type);
                this.ncEmptyLines = (parent && parent.isNew && parent.data.state === "draft" && s.empty_lines) || 0;
            });
        }
    },
    get getEmptyRowIds() {
        const base = super.getEmptyRowIds;
        if (!this.ncIsInvoiceLines || !this.ncEmptyLines) {
            return base;
        }
        const wanted = Math.max(0, this.ncEmptyLines - this.props.list.records.length);
        return Array.from(Array(Math.max(wanted, base.length)).keys());
    },
    get ncAddLineLabel() {
        return _t("Add a line");
    },
    ncAddFromFiller() {
        if (this.ncIsInvoiceLines && this.ncEmptyLines && this.props.onAdd && !this.props.readonly) {
            this.props.onAdd({ context: {} });
        }
    },
});
