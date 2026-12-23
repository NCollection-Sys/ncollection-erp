/** @odoo-module **/
// Requirement 04: Manage Columns on every main list screen (registers, transaction lists, journal items, ...).
//
// A patch of Odoo's own ListRenderer, never a fork: it only changes WHICH columns are active, in WHAT order and how
// WIDE (getActiveColumns: Odoo's width engine honours a column's width attribute), and adds one entry to the
// existing column menu. Cells, editing, grouping, sorting, export and every other list feature stay Odoo's own.
// Odoo's Export uses the active columns in their order, so the arrangement carries into the exported spreadsheet.
// It never adds a column: only the columns the server sent (access rules already applied) can be shown or hidden.
// One-to-many lists inside forms are left alone (invoice lines have their own arrangement: ncollection_account_
// invoice_layout); so are dialogs. REQ-006 B1: the lines of a quotation / order / RFQ opt in (ncIsOrderLines), with
// the same preference model and dialog; a column the document needs (one Odoo does not make optional) can be moved,
// sized and pinned there but not hidden.
import { Component, onWillStart, useEffect, useState } from "@odoo/owl";
import { DropdownItem } from "@web/core/dropdown/dropdown_item";
import { registry } from "@web/core/registry";
import { useBus } from "@web/core/utils/hooks";
import { _t } from "@web/core/l10n/translation";
import { Dialog } from "@web/core/dialog/dialog";
import { patch } from "@web/core/utils/patch";
import { useService } from "@web/core/utils/hooks";
import { ListRenderer } from "@web/views/list/list_renderer";

const MODEL = "ncollection.list.column.pref";
const ORDER_LINE_MODELS = new Set(["sale.order.line", "purchase.order.line"]);
export const MAX_PINNED = 6; // the server keeps at most 6 too (list_column_pref.nc_save)
// R01: the narrowest a column of an ARRANGED list gets before the table scrolls sideways (Odoo's own floor is 80px)
const READABLE_MIN = { char: 140, many2one: 150, many2many: 170, one2many: 150, selection: 130, text: 170, html: 170,
                       properties: 160, reference: 150 };

export class NcManageColumnsDialog extends Component {
    static template = "ncollection_core.ManageColumnsDialog";
    static components = { Dialog };
    static props = {
        rows: Array,
        textMode: { type: String, optional: true },
        canCompany: Boolean,
        source: String,
        onSave: Function,
        onReset: Function,
        close: Function,
    };

    setup() {
        this.state = useState({ rows: this.props.rows.map((r) => ({ ...r })), textMode: this.props.textMode || "truncate" });
        this.dragIndex = null;
    }
    get title() {
        return _t("Manage Columns");
    }
    moveLabel(row, delta) {
        return delta < 0 ? _t("Move %s up", row.label) : _t("Move %s down", row.label);
    }
    freezeLabel(row) {
        if (!row.visible) {
            return _t("Show %s to pin it", row.label);
        }
        if (!row.frozen && this.pinLimitReached) {
            return _t("At most %s columns can be pinned", MAX_PINNED);
        }
        return row.frozen ? _t("Unpin %s", row.label) : _t("Pin %s (keep it in view while scrolling sideways)", row.label);
    }
    get pinLimitReached() {
        return this.state.rows.filter((r) => r.frozen && r.visible).length >= MAX_PINNED;
    }
    togglePin(row) {
        if (row.visible && (row.frozen || !this.pinLimitReached)) {
            row.frozen = !row.frozen;
        }
    }
    widthLabel(row) {
        return _t("Width of %s in pixels", row.label);
    }
    move(index, delta) {
        const target = index + delta;
        const rows = this.state.rows;
        if (target >= 0 && target < rows.length) {
            [rows[index], rows[target]] = [rows[target], rows[index]];
        }
    }
    onDragStart(ev, index) {
        this.dragIndex = index;
        ev.dataTransfer.effectAllowed = "move";
        ev.dataTransfer.setData("text/plain", String(index));
    }
    onDrop(ev, index) {
        ev.preventDefault();
        const from = this.dragIndex;
        this.dragIndex = null;
        if (from !== null && from !== index) {
            const [row] = this.state.rows.splice(from, 1);
            this.state.rows.splice(index, 0, row);
        }
    }
    onWidth(row, ev) {
        const value = parseInt(ev.target.value, 10);
        row.width = Number.isFinite(value) && value >= 40 && value <= 1200 ? value : null;
    }
    get payload() {
        const widths = {};
        for (const row of this.state.rows) {
            if (row.width) {
                widths[row.name] = row.width;
            }
        }
        return {
            order: this.state.rows.map((r) => r.name),
            hidden: this.state.rows.filter((r) => !r.visible).map((r) => r.name),
            widths,
            frozen: this.state.rows.filter((r) => r.frozen && r.visible).map((r) => r.name),
            textMode: this.state.textMode,
        };
    }
    async save(scope) {
        if (!this.state.rows.some((r) => r.visible)) {
            return; // a list keeps at least one column
        }
        await this.props.onSave(this.payload, scope);
        this.props.close();
    }
    async reset(scope) {
        await this.props.onReset(scope);
        this.props.close();
    }
}

const prefCache = new Map(); // list key -> promise; replaced after every save / reset

patch(ListRenderer.prototype, {
    setup() {
        super.setup(...arguments);
        this.ncColPref = null;
        this.ncColDialog = useService("dialog");
        if (this.ncManagesColumns) {
            onWillStart(async () => {
                this.ncColPref = await this.ncLoadColPref();
            });
            // the gear menu of the view (every list screen, whatever its template) asks for the dialog
            useBus(this.env.bus, "NC:MANAGE_COLUMNS", () => this.ncIsOrderLines || this.ncOpenManageColumns());
            // after EVERY render: text mode, frozen columns' sticky offsets, header drag-and-drop
            useEffect(() => this.ncDecorateTable());
        }
    },

    /** Requirements 09 / 11 / 13 on the rendered table - presentation only, never data. */
    ncDecorateTable() {
        const table = this.tableRef && this.tableRef.el;
        if (!table) {
            return;
        }
        const pref = this.ncColPref || {};
        table.classList.toggle("o_nc_text_wrap", pref.text_mode === "wrap");
        table.classList.toggle("o_nc_text_truncate", pref.text_mode !== "wrap");
        // freeze: the record selector plus the frozen columns (they are first: getActiveColumns) stick to the
        // inline-start edge; offsets summed from the real header widths, so LTR and RTL both work
        const frozen = new Set(pref.frozen || []);
        const headers = [...table.querySelectorAll("thead tr:first-child > th")];
        for (const cell of table.querySelectorAll(".o_nc_frozen")) {
            if (cell.colSpan !== 1 || cell.parentElement.children.length !== headers.length) {
                cell.classList.remove("o_nc_frozen");
                cell.style.insetInlineStart = "";
                cell.style.removeProperty("position");
            }
        }
        // each named header -> its column key (a field shown twice gets name~2: getActiveColumns records the keys)
        const named = headers.filter((th) => th.dataset.name);
        const keys = this.ncActiveKeys && this.ncActiveKeys.length === named.length ? this.ncActiveKeys : null;
        named.forEach((th, i) => {
            th.dataset.ncKey = keys ? keys[i] : th.dataset.name;
        });
        let offset = 0;
        let freezing = frozen.size > 0;
        headers.forEach((th, index) => {
            const name = th.dataset.ncKey;
            const sticks = freezing && (th.classList.contains("o_list_record_selector") || frozen.has(name));
            if (!sticks) {
                freezing = false;
            }
            // only rows laid out like the header: a group / footer / empty row merges cells (colspan) and must not
            // have one of its cells pinned
            const cells = [...table.querySelectorAll(`tr > :nth-child(${index + 1})`)].filter(
                (cell) => cell.colSpan === 1 && cell.parentElement.children.length === headers.length);
            for (const cell of cells) {
                cell.classList.toggle("o_nc_frozen", sticks);
                cell.style.insetInlineStart = sticks ? `${offset}px` : "";
                // inline and important: Odoo's headers carry Bootstrap's position-relative !important
                if (sticks) {
                    cell.style.setProperty("position", "sticky", "important");
                } else {
                    cell.style.removeProperty("position");
                }
            }
            if (sticks) {
                offset += th.getBoundingClientRect().width;
            }
            // header drag-and-drop reordering (a resize grip keeps resizing: drag starts only off the grip)
            if (name && !th.dataset.ncDrag) {
                th.dataset.ncDrag = "1";
                // draggable only for the press that starts a drag: a header left draggable steals the resize grip
                th.addEventListener("pointerdown", (ev) => {
                    th.draggable = ev.button === 0 && !ev.target.closest(".o_resize");
                }, true);
                th.addEventListener("pointerup", () => {
                    th.draggable = false;
                });
                th.addEventListener("dragstart", (ev) => {
                    ev.dataTransfer.effectAllowed = "move";
                    ev.dataTransfer.setData("application/x-nc-column", th.dataset.ncKey);
                    th.classList.add("o_nc_dragging");
                });
                th.addEventListener("dragend", () => {
                    th.classList.remove("o_nc_dragging");
                    th.draggable = false;
                });
                th.addEventListener("dragover", (ev) => {
                    if (ev.dataTransfer.types.includes("application/x-nc-column")) {
                        ev.preventDefault();
                        th.classList.add("o_nc_drop_target");
                    }
                });
                th.addEventListener("dragleave", () => th.classList.remove("o_nc_drop_target"));
                th.addEventListener("drop", (ev) => {
                    ev.preventDefault();
                    th.classList.remove("o_nc_drop_target");
                    const source = ev.dataTransfer.getData("application/x-nc-column");
                    if (source && source !== th.dataset.ncKey) {
                        this.ncMoveColumn(source, th.dataset.ncKey);
                    }
                });
            }
        });
    },

    /** Header drop: the dragged column takes the target's place; saved for this user on this screen. */
    async ncMoveColumn(source, target) {
        const rows = this.ncColumnRows();
        const from = rows.findIndex((r) => r.name === source);
        const to = rows.findIndex((r) => r.name === target);
        if (from < 0 || to < 0) {
            return;
        }
        const [row] = rows.splice(from, 1);
        rows.splice(to, 0, row);
        await this.ncSaveColumns(this.ncPayloadFromRows(rows), "user");
    },

    ncPayloadFromRows(rows, extra = {}) {
        const pref = this.ncColPref || {};
        const widths = {};
        for (const row of rows) {
            if (row.width) {
                widths[row.name] = row.width;
            }
        }
        return {
            order: rows.map((r) => r.name),
            hidden: rows.filter((r) => !r.visible).map((r) => r.name),
            widths,
            frozen: pref.frozen || [],
            textMode: pref.text_mode || "truncate",
            ...extra,
        };
    },

    async ncSetTextMode(mode) {
        await this.ncSaveColumns(this.ncPayloadFromRows(this.ncColumnRows(), { textMode: mode }), "user");
    },

    get ncManagesColumns() {
        return (!this.isX2Many || this.ncIsOrderLines) && !this.env.inDialog && !!this.props.list && !!this.ncColumnKey;
    },

    get ncIsOrderLines() {
        const { list, archInfo } = this.props;
        return !!(list && this.isX2Many && ORDER_LINE_MODELS.has(list.resModel) &&
            archInfo.columns.some((col) => col.type === "field" && col.name === "nc_amount"));
    },

    get ncColumnKey() {
        const resModel = this.props.list && this.props.list.resModel;
        if (this.ncIsOrderLines) {
            return `${resModel}|order_lines`; // one arrangement, whichever menu opened the order
        }
        const screen = (this.env.config && (this.env.config.actionId || this.env.config.viewId)) || "";
        return resModel && screen ? `${resModel}|${screen}` : "";
    },

    ncLoadColPref() {
        const key = this.ncColumnKey;
        if (!prefCache.has(key)) {
            // the cache outlives this renderer: use the raw ORM service, never the component-bound one (whose promise
            // stays pending forever once its component is destroyed, leaving the NEXT list stuck in willStart)
            prefCache.set(key, this.env.services.orm.call(MODEL, "nc_get", [key]).catch(() => null));
        }
        return prefCache.get(key);
    },

    /** A column's key: its field name, or name~2, name~3... when the view shows the same field more than once. */
    ncKeyOf(col) {
        if (this.ncKeysFor !== this.allColumns) {
            this.ncKeysFor = this.allColumns;
            this.ncKeys = new WeakMap();
            const seen = {};
            for (const c of this.allColumns) {
                if (c.type === "field") {
                    seen[c.name] = (seen[c.name] || 0) + 1;
                    this.ncKeys.set(c, seen[c.name] === 1 ? c.name : `${c.name}~${seen[c.name]}`);
                }
            }
        }
        return this.ncKeys.get(col) || col.name;
    },

    /** Is this column shown under the saved arrangement? The arrangement decides, not Odoo's per-browser optional
     * memory: a column ticked in Manage Columns appears on every browser and after every login (Email Marketing
     * R01 - the optional memory used to drop it first, so a ticked "Phone" or "Mailing Lists" never rendered). */
    ncShownByPref(col, pref, odooShown) {
        if (col.type !== "field") {
            return odooShown.has(col);
        }
        if (this.evalColumnInvisible(col.column_invisible)) {
            return false;
        }
        const k = this.ncKeyOf(col);
        if (this.ncIsOrderLines && !col.optional) {
            return true;
        }
        if ((pref.hidden || []).includes(k)) {
            return false;
        }
        if ((pref.order || []).includes(k)) {
            return true;
        }
        return odooShown.has(col); // a column added to the view after the arrangement was saved: the view's default
    },

    getActiveColumns() {
        const odoo = super.getActiveColumns(...arguments);
        const pref = this.ncManagesColumns && this.ncColPref;
        const key = (col) => this.ncKeyOf(col);
        if (!pref || pref.source === "view") {
            this.ncActiveKeys = odoo.filter((c) => c.type === "field").map(key);
            return odoo;
        }
        const odooShown = new Set(odoo);
        const columns = this.allColumns.filter((col) => this.ncShownByPref(col, pref, odooShown));
        let result = columns;
        const order = pref.order || [];
        if (order.length) {
            const movable = (col) => col.type === "field" && order.includes(key(col));
            const picked = result.filter(movable).sort((a, b) => order.indexOf(key(a)) - order.indexOf(key(b)));
            let i = 0;
            result = result.map((col) => (movable(col) ? picked[i++] : col));
        }
        // frozen columns lead (in the user's order), so they can stick to the inline-start edge
        const frozen = pref.frozen || [];
        const isFrozen = (c) => c.type === "field" && frozen.includes(key(c));
        if (result.some(isFrozen)) {
            const first = result.findIndex((c) => c.type === "field");
            const lead = result.filter(isFrozen);
            const rest = result.filter((c) => !isFrozen(c));
            result = [...rest.slice(0, first), ...lead, ...rest.slice(first)];
        }
        this.ncActiveKeys = result.filter((c) => c.type === "field").map(key);
        const widths = pref.widths || {};
        return result.map((col) => {
            if (col.type !== "field") {
                return col;
            }
            if (widths[key(col)]) {
                return { ...col, attrs: { ...(col.attrs || {}), width: `${widths[key(col)]}px` } };
            }
            // R01: an arranged list scrolls sideways rather than squeezing every column to Odoo's 80px minimum.
            // Only the MINIMUM is raised (content still sizes the column); the column's own copy, never the shared
            // field descriptor; types with their own fixed spec (dates, booleans, numbers) are left as they are.
            const own = col.field && col.field.listViewWidth;
            if (!own && !(col.attrs && col.attrs.width) && READABLE_MIN[col.fieldType]) {
                return { ...col, field: { ...col.field, listViewWidth: [READABLE_MIN[col.fieldType]] } };
            }
            return col;
        });
    },

    ncColumnRows() {
        const pref = this.ncColPref || {};
        const hidden = new Set(pref.hidden || []);
        const widths = pref.widths || {};
        const cols = this.allColumns.filter(
            (col) => col.type === "field" && col.widget !== "handle" && !this.evalColumnInvisible(col.column_invisible)
        );
        const order = pref.order || [];
        const key = (col) => this.ncKeyOf(col);
        const sorted = order.length
            ? [...cols].sort((a, b) => {
                  const ia = order.indexOf(key(a));
                  const ib = order.indexOf(key(b));
                  return (ia < 0 ? 1e6 : ia) - (ib < 0 ? 1e6 : ib);
              })
            : cols;
        const managed = pref.source && pref.source !== "view";
        return sorted.map((col) => ({
            name: key(col),
            label: col.label || col.name,
            // the same rule as getActiveColumns: what the dialog shows ticked is exactly what the table renders
            visible: managed && order.includes(key(col))
                ? !hidden.has(key(col))
                : !hidden.has(key(col)) && (!col.optional || !!this.optionalActiveFields[col.name]),
            locked: this.ncIsOrderLines && !col.optional,
            width: widths[key(col)] || null,
            frozen: (pref.frozen || []).includes(key(col)),
        }));
    },

    async ncSaveColumns(payload, scope) {
        // an optional column the user ticks must also be active in Odoo's own optional-field memory
        for (const name of Object.keys(this.optionalActiveFields)) {
            this.optionalActiveFields[name] = !payload.hidden.includes(name);
        }
        if (this.saveOptionalActiveFields) {
            this.saveOptionalActiveFields();
        }
        const key = this.ncColumnKey;
        prefCache.set(key, this.env.services.orm.call(MODEL, "nc_save", [key, payload.order, payload.hidden, payload.widths, scope, payload.frozen || [], payload.textMode || "truncate"]));
        this.ncColPref = await prefCache.get(key);
        this.render(true);
    },

    async ncResetColumns(scope) {
        const key = this.ncColumnKey;
        prefCache.set(key, this.env.services.orm.call(MODEL, "nc_reset", [key, scope]));
        this.ncColPref = await prefCache.get(key);
        this.render(true);
    },

    ncOpenManageColumns() {
        this.ncColDialog.add(NcManageColumnsDialog, {
            rows: this.ncColumnRows(),
            textMode: (this.ncColPref && this.ncColPref.text_mode) || "truncate",
            canCompany: !!(this.ncColPref && this.ncColPref.can_company),
            source: (this.ncColPref && this.ncColPref.source) || "view",
            onSave: (payload, scope) => this.ncSaveColumns(payload, scope),
            onReset: (scope) => this.ncResetColumns(scope),
        });
    },
});

// The entry itself lives in the view's gear (cog) menu: present on every list screen, independent of the list
// template a module may have copied.
export class NcManageColumnsCogItem extends Component {
    static template = "ncollection_core.ManageColumnsCogItem";
    static components = { DropdownItem };
    static props = {};
    open() {
        this.env.bus.trigger("NC:MANAGE_COLUMNS");
    }
}
registry.category("cogMenu").add("nc-manage-columns", {
    Component: NcManageColumnsCogItem,
    groupNumber: 40,
    isDisplayed: (env) => env.config && env.config.viewType === "list" && !env.inDialog && !!env.config.actionId,
}, { sequence: 5 });
