/** @odoo-module **/
// Requirement 08: the visual Field Manager. Populated on open from the REAL form of the document type
// (ncollection.form.layout.nc_manager_data); nothing has to be "loaded" or added by hand. Every change is local until
// Save, which stores the whole arrangement in one validated call (nc_manager_save).
import { Component, onWillStart, useState } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardWidgetProps } from "@web/views/widgets/standard_widget_props";
import { ConfirmationDialog } from "@web/core/confirmation_dialog/confirmation_dialog";
import { rpcBus } from "@web/core/network/rpc";

const KINDS = [
    ["field", _t("Fields")],
    ["tab", _t("Tabs")],
    ["line_column", _t("Invoice Line Columns")],
];

export class NcFieldManager extends Component {
    static template = "ncollection_account_invoice_layout.FieldManager";
    static props = { ...standardWidgetProps };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        this.dialog = useService("dialog");
        this.state = useState({
            loading: true, items: [], kind: "field", search: "", dirty: false, saving: false,
            advanced: false, error: "", dragKey: null, suggestions: {}, active: {}, title: "", isMove: false,
        });
        onWillStart(() => this.load());
    }
    get resId() {
        return this.props.record.resId;
    }
    get kinds() {
        return KINDS.filter(([k]) => k !== "line_column" || this.state.isMove).map(([k, label]) => ({
            key: k, label, count: this.state.items.filter((i) => i.kind === k).length,
        }));
    }
    async load() {
        this.state.loading = true;
        this.state.error = "";
        if (!this.resId) {
            this.state.loading = false;
            return;
        }
        try {
            const data = await this.orm.call("ncollection.form.layout", "nc_manager_data", [[this.resId]]);
            this.apply(data);
        } catch (e) {
            this.state.error = (e.data && e.data.message) || e.message || String(e);
        }
        this.state.loading = false;
    }
    apply(data) {
        this.state.items = data.items.map((i) => ({ ...i, key: `${i.kind}:${i.name}` }));
        this.state.title = data.title;
        this.state.isMove = data.is_move;
        this.state.dirty = false;
    }
    get visibleItems() {
        const q = this.state.search.trim().toLowerCase();
        return this.state.items.filter((i) => i.kind === this.state.kind && (!q ||
            (i.label || i.original_label).toLowerCase().includes(q) || i.original_label.toLowerCase().includes(q) ||
            (this.state.advanced && i.name.toLowerCase().includes(q))));
    }
    get groups() {
        const out = [];
        for (const item of this.visibleItems) {
            const section = this.state.kind === "field" ? item.section || _t("Main") : "";
            let group = out.find((g) => g.section === section);
            if (!group) {
                group = { section, items: [] };
                out.push(group);
            }
            group.items.push(item);
        }
        return out;
    }
    touch() {
        this.state.dirty = true;
    }
    setLabel(item, ev) {
        item.label = ev.target.value;
        this.touch();
    }
    toggle(item) {
        if (item.protected) {
            return;
        }
        item.hidden = !item.hidden;
        this.touch();
    }
    resetRow(item) {
        item.label = "";
        item.hidden = false;
        item.default_value = "";
        item.default_display = "";
        this.touch();
    }
    // order: within the same kind AND the same section (a field moves inside its own group of the form)
    siblings(item) {
        return this.state.items.filter((i) => i.kind === item.kind &&
            (item.kind !== "field" || (i.section || "") === (item.section || "")));
    }
    move(item, delta) {
        const sibs = this.siblings(item);
        const idx = sibs.indexOf(item);
        const other = sibs[idx + delta];
        if (!other) {
            return;
        }
        this.swap(item, other);
    }
    swap(a, b) {
        const items = this.state.items;
        const ia = items.indexOf(a);
        const ib = items.indexOf(b);
        items[ia] = b;
        items[ib] = a;
        this.touch();
    }
    onDragStart(item, ev) {
        this.state.dragKey = item.key;
        ev.dataTransfer.effectAllowed = "move";
        ev.dataTransfer.setData("text/plain", item.key);
    }
    onDrop(target, ev) {
        ev.preventDefault();
        const source = this.state.items.find((i) => i.key === this.state.dragKey);
        this.state.dragKey = null;
        if (!source || source === target || !this.siblings(source).includes(target)) {
            return;
        }
        const items = this.state.items;
        items.splice(items.indexOf(source), 1);
        items.splice(items.indexOf(target) + (ev.offsetY > ev.currentTarget.offsetHeight / 2 ? 1 : 0), 0, source);
        this.touch();
    }
    canMove(item, delta) {
        const sibs = this.siblings(item);
        const idx = sibs.indexOf(item) + delta;
        return idx >= 0 && idx < sibs.length;
    }
    // defaults
    setDefault(item, ev) {
        item.default_value = ev.target.value;
        this.touch();
    }
    async searchDefault(item, ev) {
        const term = ev.target.value;
        item.default_display = term;
        if (!term) {
            item.default_value = "";
            this.state.suggestions[item.key] = [];
            this.touch();
            return;
        }
        const res = await this.orm.call(item.relation, "name_search", [], { name: term, limit: 8 });
        this.state.suggestions[item.key] = res.map(([id, name]) => ({ id, name }));
    }
    onDefaultKey(item, ev) {
        const list = this.state.suggestions[item.key] || [];
        if (!list.length) {
            return;
        }
        const cur = this.state.active[item.key];
        if (ev.key === "ArrowDown" || ev.key === "ArrowUp") {
            ev.preventDefault();
            const step = ev.key === "ArrowDown" ? 1 : -1;
            this.state.active[item.key] = cur === undefined ? (step > 0 ? 0 : list.length - 1) : (cur + step + list.length) % list.length;
        } else if (ev.key === "Enter" && cur !== undefined) {
            ev.preventDefault();
            this.pickDefault(item, list[cur]);
        } else if (ev.key === "Escape") {
            this.state.suggestions[item.key] = [];
            delete this.state.active[item.key];
        }
    }
    pickDefault(item, option) {
        delete this.state.active[item.key];
        item.default_value = String(option.id);
        item.default_display = option.name;
        this.state.suggestions[item.key] = [];
        this.touch();
    }
    async save() {
        this.state.saving = true;
        this.state.error = "";
        try {
            const payload = this.state.items.map((i) => ({
                kind: i.kind, name: i.name, label: i.label, hidden: i.hidden, default_value: i.default_value,
            }));
            const data = await this.orm.call("ncollection.form.layout", "nc_manager_save", [[this.resId], payload]);
            this.apply(data);
            // the web client keeps forms in a disk cache (refreshed behind): this session sees the new form now
            rpcBus.trigger("CLEAR-CACHES", "get_views");
            this.notification.add(_t("Layout saved. New and reopened documents use it."), { type: "success" });
        } catch (e) {
            this.state.error = (e.data && e.data.message) || e.message || String(e);
        }
        this.state.saving = false;
    }
    discard() {
        this.load();
    }
    resetAll() {
        this.dialog.add(ConfirmationDialog, {
            title: _t("Restore defaults"),
            body: _t("Back to the document's standard form: original labels, every field shown, original order, no defaults?"),
            confirmLabel: _t("Restore defaults"),
            confirm: async () => {
                await this.orm.call("ncollection.form.layout", "action_reset_layout", [[this.resId]]);
                rpcBus.trigger("CLEAR-CACHES", "get_views");
                await this.load();
                await this.props.record.load();
                this.notification.add(_t("The standard layout is back."), { type: "info" });
            },
            cancel: () => {},
        });
    }
    async preview() {
        if (this.state.dirty) {
            await this.save();
        }
        const action = await this.orm.call("ncollection.form.layout", "action_preview", [[this.resId]]);
        this.action.doAction(action);
    }
}

registry.category("view_widgets").add("nc_field_manager", { component: NcFieldManager });
