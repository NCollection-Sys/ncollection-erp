/** @odoo-module **/
/*
 * Audit Log 2.0 - the History screen (one client action).
 *
 * It decides nothing. Every row, value, version and Undo verdict comes from the server
 * (`ncollection.audit.service` / `ncollection.audit.undo`), which runs as the user and applies the company rule, the
 * model rule and the field mask. This file lays results out, and an Undo is only ever SENT with the fingerprint of the
 * preview the user is looking at, so the server refuses it if the document changed in between.
 *
 * Nothing is stored: reopening the screen shows the defaults again (newest first, no filters).
 */
import { Component, onMounted, onWillStart, onWillUnmount, useExternalListener, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { _t } from "@web/core/l10n/translation";
import { deserializeDateTime, formatDateTime } from "@web/core/l10n/dates";
import { localization } from "@web/core/l10n/localization";
import { ConfirmationDialog } from "@web/core/confirmation_dialog/confirmation_dialog";
import { NcManageColumnsDialog } from "@ncollection_core/list_columns/list_columns";

// Requirement 15: the history's columns. Description = what the DOCUMENT said (its own description / memo at the
// time of the event); Changes = what the event changed. Manage Columns shows / hides / reorders them (and sets
// widths), saved per user like every list (ncollection.list.column.pref); sensitive values stay masked whatever is
// shown, because the server masks them in every column.
const AUDIT_COLUMN_KEY = "auditlog.log|audit_center";
const AUDIT_COLUMNS = [
    { key: "date", label: _t("Timestamp"), sort: "date" },
    { key: "user", label: _t("User"), sort: "user" },
    { key: "company", label: _t("Company"), sort: "company" },
    { key: "document", label: _t("Document"), sort: "document" },
    { key: "type", label: _t("Document Type"), sort: "type" },
    { key: "partner", label: _t("Partner") },
    { key: "action", label: _t("Action"), sort: "action" },
    { key: "description", label: _t("Original Description"), wrap: true },
    { key: "changes", label: _t("Changes"), wrap: true },
    { key: "before", label: _t("Previous Value"), wrap: true, hidden: true },
    { key: "after", label: _t("New Value"), wrap: true, hidden: true },
    { key: "status", label: _t("Status") },
];

const PAGE_SIZE = 50;
const PAGE_WIDTH = 960; // a printed page laid out on screen (px)
const EMPTY_FILTERS = () => ({
    date_from: "", date_to: "", user_ids: [], actions: [], doc_types: [], company_ids: [],
    reference: "", res_id: "", search: "", reversed: "",
});

export class NcAuditCenter extends Component {
    static template = "ncollection_audit.AuditCenter";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        useExternalListener(window, "resize", () => this.fitFrames());
        // the page's width also changes without a window resize (the application sidebar folds / unfolds)
        onMounted(() => {
            const area = document.querySelector(".o_action_manager");
            if (area && window.ResizeObserver) {
                this.areaObserver = new ResizeObserver(() => this.fitFrames());
                this.areaObserver.observe(area);
            }
        });
        onWillUnmount(() => this.areaObserver?.disconnect());
        this.action = useService("action");
        this.dialog = useService("dialog");
        this.notification = useService("notification");
        const record = this.props.action?.context?.nc_audit_record || null;
        this.state = useState({
            loading: true, options: null, rows: [], total: 0, offset: 0,
            sort: "date", direction: "desc",
            filters: EMPTY_FILTERS(), draft: EMPTY_FILTERS(), more: false,
            userQuery: "", typeQuery: "", userOpen: false, typeOpen: false,
            record, view: record ? "history" : "list",
            event: null, tab: "changes", showAllLines: false,
            history: null, compare: null, compareA: null, compareB: null, showUnchanged: false,
            undo: null, undoSelected: {}, undoBusy: false, undoDone: null, error: "",
            doc: null, docLoading: false, docMode: "document", printable: null, vcmp: null, vcmpLoading: false,
            restore: null, restoreBusy: false, restoreDone: null, pickFirst: null,
            // R12: the list shows ONE row per document by default; "All events" keeps the raw event list
            grouping: "document",
        });
        onWillStart(async () => {
            this.state.options = await this.orm.call("ncollection.audit.service", "nc_audit_options", []);
            if (record) {
                await this.openHistory(record.model, record.res_id);
            } else {
                await this.load();
            }
        });
    }

    // ---- formatting -------------------------------------------------------

    fmtDate(value) {
        if (!value) {
            return "";
        }
        // Always with seconds (two events in the same minute must be told apart), in the user's own time zone.
        let format = localization.dateTimeFormat;
        if (!/s/.test(format)) {
            format = format.replace(/mm/, "mm:ss");
        }
        return formatDateTime(deserializeDateTime(value), { format });
    }
    actionLabel(key) {
        return { create: _t("Create"), update: _t("Update"), delete: _t("Delete") }[key] || _t("Other");
    }
    get pageLabel() {
        if (!this.state.total) {
            return "";
        }
        const start = this.state.offset + 1;
        const end = Math.min(this.state.offset + PAGE_SIZE, this.state.total);
        return _t("%(start)s-%(end)s of %(total)s", { start, end, total: this.state.total });
    }
    get activeChips() {
        const f = this.state.filters;
        const opts = this.state.options || {};
        const chips = [];
        if (f.date_from || f.date_to) {
            chips.push({ key: "date", label: `${f.date_from || "…"} → ${f.date_to || "…"}` });
        }
        for (const id of f.user_ids) {
            const user = (opts.users || []).find((u) => u.id === id);
            chips.push({ key: "user", value: id, label: user ? user.name : `#${id}` });
        }
        for (const a of f.actions) {
            chips.push({ key: "action", value: a, label: this.actionLabel(a) });
        }
        for (const t of f.doc_types) {
            const type = (opts.doc_types || []).find((d) => d.key === t);
            chips.push({ key: "type", value: t, label: type ? type.label : t });
        }
        for (const id of f.company_ids) {
            const company = (opts.companies || []).find((c) => c.id === id);
            chips.push({ key: "company", value: id, label: company ? company.name : `#${id}` });
        }
        if (f.reference) {
            chips.push({ key: "reference", label: _t("Reference: %s", f.reference) });
        }
        if (f.res_id) {
            chips.push({ key: "res_id", label: _t("Record #%s", f.res_id) });
        }
        if (f.search) {
            chips.push({ key: "search", label: _t("Contains: %s", f.search) });
        }
        if (f.reversed) {
            const labels = { reversed: _t("Undone"), not_reversed: _t("Not undone"), undo_events: _t("Undo events") };
            chips.push({ key: "reversed", label: labels[f.reversed] });
        }
        return chips;
    }
    get moreCount() {
        const d = this.state.draft;
        return [d.company_ids.length, d.reference, d.res_id, d.search, d.reversed].filter(Boolean).length;
    }
    get filteredUsers() {
        const q = this.state.userQuery.toLowerCase();
        return (this.state.options?.users || []).filter((u) => !q || (u.name || "").toLowerCase().includes(q));
    }
    get filteredTypes() {
        const q = this.state.typeQuery.toLowerCase();
        return (this.state.options?.doc_types || []).filter((t) => !q || t.label.toLowerCase().includes(q));
    }
    get showCompany() {
        return !!this.state.options?.multi_company;
    }

    // ---- list -------------------------------------------------------------

    serverFilters() {
        const f = this.state.filters;
        const out = { ...f };
        out.res_id = f.res_id ? parseInt(f.res_id, 10) || undefined : undefined;
        for (const key of Object.keys(out)) {
            if (out[key] === "" || out[key] === undefined) {
                delete out[key];
            }
        }
        return out;
    }

    get auditColumns() {
        const pref = this.state.colPref || { source: "view", order: [], hidden: [] };
        let cols = AUDIT_COLUMNS.filter((c) => c.key !== "company" || this.showCompany);
        if (pref.source === "view") {
            return cols.filter((c) => !c.hidden);
        }
        const hidden = new Set(pref.hidden || []);
        cols = cols.filter((c) => !hidden.has(c.key));
        const order = pref.order || [];
        const rank = (c) => (order.includes(c.key) ? order.indexOf(c.key) : 1000 + AUDIT_COLUMNS.indexOf(c));
        return [...cols].sort((a, b) => rank(a) - rank(b));
    }

    colStyle(col) {
        const width = ((this.state.colPref || {}).widths || {})[col.key];
        return width ? `inline-size: ${width}px; min-inline-size: ${width}px;` : "";
    }

    async loadColumns() {
        try {
            this.state.colPref = await this.orm.call("ncollection.list.column.pref", "nc_get", [AUDIT_COLUMN_KEY]);
        } catch {
            this.state.colPref = null;
        }
    }

    openColumns() {
        const shown = new Set(this.auditColumns.map((c) => c.key));
        const visible = this.auditColumns.map((c) => c.key);
        const all = AUDIT_COLUMNS.filter((c) => c.key !== "company" || this.showCompany);
        const rows = [...all]
            .sort((a, b) => (visible.includes(a.key) ? visible.indexOf(a.key) : 1000) - (visible.includes(b.key) ? visible.indexOf(b.key) : 1000))
            .map((c) => ({ name: c.key, label: c.label, visible: shown.has(c.key),
                           width: ((this.state.colPref || {}).widths || {})[c.key] || null }));
        this.dialog.add(NcManageColumnsDialog, {
            rows,
            canCompany: !!(this.state.colPref && this.state.colPref.can_company),
            source: (this.state.colPref && this.state.colPref.source) || "view",
            onSave: async (payload, scope) => {
                this.state.colPref = await this.orm.call("ncollection.list.column.pref", "nc_save",
                    [AUDIT_COLUMN_KEY, payload.order, payload.hidden, payload.widths, scope]);
            },
            onReset: async (scope) => {
                this.state.colPref = await this.orm.call("ncollection.list.column.pref", "nc_reset", [AUDIT_COLUMN_KEY, scope]);
            },
        });
    }

    async load() {
        if (this.state.colPref === undefined) {
            this.state.colPref = null;
            await this.loadColumns();
        }
        this.state.loading = true;
        this.state.error = "";
        try {
            const result = this.state.grouping === "document"
                ? await this.orm.call("ncollection.audit.service", "nc_audit_documents", [], {
                    filters: this.serverFilters(), offset: this.state.offset, limit: PAGE_SIZE,
                })
                : await this.orm.call("ncollection.audit.service", "nc_audit_search", [], {
                    filters: this.serverFilters(), offset: this.state.offset, limit: PAGE_SIZE,
                    sort: this.state.sort, direction: this.state.direction,
                });
            this.state.rows = result.rows;
            this.state.total = result.total;
        } catch (error) {
            this.state.rows = [];
            this.state.total = 0;
            this.state.error = error.data?.message || error.message || String(error);
        } finally {
            this.state.loading = false;
        }
    }

    toggleDraft(key, value) {
        const list = this.state.draft[key];
        const index = list.indexOf(value);
        if (index >= 0) {
            list.splice(index, 1);
        } else {
            list.push(value);
        }
    }
    setAction(value) {
        this.state.draft.actions = value ? [value] : [];
    }
    isAction(value) {
        const actions = this.state.draft.actions;
        return value ? actions.length === 1 && actions[0] === value : actions.length === 0;
    }
    apply() {
        this.state.filters = JSON.parse(JSON.stringify(this.state.draft));
        this.state.offset = 0;
        this.state.userOpen = this.state.typeOpen = false;
        return this.load();
    }
    reset() {
        this.state.filters = EMPTY_FILTERS();
        this.state.draft = EMPTY_FILTERS();
        this.state.sort = "date";
        this.state.direction = "desc";
        this.state.offset = 0;
        return this.load();
    }
    removeChip(chip) {
        const d = this.state.draft;
        if (chip.key === "date") {
            d.date_from = d.date_to = "";
        } else if (chip.key === "user") {
            d.user_ids = d.user_ids.filter((v) => v !== chip.value);
        } else if (chip.key === "action") {
            d.actions = d.actions.filter((v) => v !== chip.value);
        } else if (chip.key === "type") {
            d.doc_types = d.doc_types.filter((v) => v !== chip.value);
        } else if (chip.key === "company") {
            d.company_ids = d.company_ids.filter((v) => v !== chip.value);
        } else {
            d[chip.key] = "";
        }
        return this.apply();
    }
    onKeyApply(ev) {
        if (ev.key === "Enter") {
            this.apply();
        }
    }
    sortBy(column) {
        if (this.state.sort === column) {
            this.state.direction = this.state.direction === "desc" ? "asc" : "desc";
        } else {
            this.state.sort = column;
            this.state.direction = column === "date" ? "desc" : "asc";
        }
        this.state.offset = 0;
        return this.load();
    }
    ariaSort(column) {
        if (this.state.sort !== column) {
            return "none";
        }
        return this.state.direction === "asc" ? "ascending" : "descending";
    }
    page(delta) {
        const next = this.state.offset + delta * PAGE_SIZE;
        if (next < 0 || next >= this.state.total) {
            return;
        }
        this.state.offset = next;
        return this.load();
    }

    // ---- one event --------------------------------------------------------

    async openEvent(id, tab = "changes") {
        this.state.error = "";
        try {
            this.state.event = await this.orm.call("ncollection.audit.service", "nc_audit_event", [id]);
        } catch (error) {
            this.notification.add(error.data?.message || String(error), { type: "danger" });
            return;
        }
        this.state.view = "event";
        this.state.showAllLines = false;
        this.state.history = null;
        this.state.compare = null;
        this.state.undo = null;
        this.state.undoDone = null;
        this.state.doc = null;
        this.state.docMode = "document";
        this.state.printable = null;
        this.state.vcmp = null;
        this.state.restore = null;
        this.state.restoreDone = null;
        await this.setTab(tab);
    }
    onSortKey(ev, column) {
        if (ev.key === "Enter" || ev.key === " ") {
            ev.preventDefault();
            this.sortBy(column);
        }
    }
    onPopKey(ev) {
        if (ev.key === "Escape") {
            this.state.userOpen = this.state.typeOpen = false;
        }
    }
    onRowKey(ev, row) {
        if (ev.key === "Enter" || ev.key === " ") {
            ev.preventDefault();
            this.openRow(row);
        }
    }
    /** R12: a document row opens that document's history (its saves as versions); an event row opens the event. */
    openRow(row) {
        if (this.state.grouping === "document" && row.master_model) {
            return this.openHistory(row.master_model, row.master_res_id);
        }
        return this.openEvent(row.id);
    }
    async setGrouping(grouping) {
        if (this.state.grouping === grouping) {
            return;
        }
        this.state.grouping = grouping;
        this.state.offset = 0;
        this.state.rows = [];
        await this.load();
    }
    async setTab(tab) {
        this.state.tab = tab;
        const event = this.state.event;
        if ((tab === "history" || tab === "compare") && !this.state.history && event) {
            this.state.history = await this.orm.call("ncollection.audit.service", "nc_audit_history",
                [event.history_model || event.model, event.history_res_id || event.res_id]);
            this.defaultCompare();
        }
        if ((tab === "history" || tab === "compare") && this.state.printable === null && event) {
            this.state.printable = await this.orm.call("ncollection.audit.document", "nc_audit_printable",
                [event.history_model || event.model, event.history_res_id || event.res_id]);
        }
        if (tab === "compare" && !this.state.compare) {
            await this.runCompare();
        }
        if (tab === "changes" && !this.state.doc && event) {
            await this.loadDocument();
        }
        if (tab === "undo" && !this.state.undo) {
            await this.previewUndo();
        }
    }
    backToList() {
        this.state.view = this.state.record && !this.state.event ? "history" : "list";
        this.state.event = null;
        if (this.state.view === "list" && !this.state.rows.length) {
            return this.load();
        }
    }
    async openDocument() {
        const action = await this.orm.call("ncollection.audit.service", "nc_audit_open_document",
            [this.state.event.id]);
        this.action.doAction(action);
    }
    get visibleLines() {
        const lines = this.state.event?.lines || [];
        return this.state.showAllLines ? lines : lines.slice(0, 12);
    }

    // ---- record timeline & versions --------------------------------------

    async openHistory(model, resId) {
        this.state.history = await this.orm.call("ncollection.audit.service", "nc_audit_history", [model, resId]);
        this.state.view = "history";
        this.state.compare = null;
        // the document's own history compares printed versions too (not only from an event's tabs)
        this.state.vcmp = null;
        this.state.printable = await this.orm.call("ncollection.audit.document", "nc_audit_printable", [model, resId]);
        this.defaultCompare();
    }
    defaultCompare() {
        const versions = this.state.history?.versions || [];
        if (versions.length >= 2) {
            const current = this.state.event && versions.find((v) => v.id === this.state.event.id);
            const b = current || versions[versions.length - 1];
            const index = versions.indexOf(b);
            this.state.compareB = b.id;
            this.state.compareA = versions[index > 0 ? index - 1 : 1].id;
        }
    }
    async runCompare() {
        const h = this.state.history;
        if (!h || h.versions.length < 2 || !this.state.compareA || !this.state.compareB) {
            this.state.compare = null;
            return;
        }
        this.state.compare = await this.orm.call("ncollection.audit.service", "nc_audit_compare",
            [h.model, h.res_id, parseInt(this.state.compareA, 10), parseInt(this.state.compareB, 10)]);
        this.state.restore = null;
        if (this.state.printable?.printable) {
            this.state.vcmpLoading = true;
            try {
                this.state.vcmp = await this.orm.call("ncollection.audit.document", "nc_audit_document_compare",
                    [h.model, h.res_id, parseInt(this.state.compareA, 10), parseInt(this.state.compareB, 10)]);
            } catch (error) {
                this.state.vcmp = { printable: false, reason: error.data?.message || String(error) };
            } finally {
                this.state.vcmpLoading = false;
            }
        }
    }

    // ---- documents (printable versions) and restoring a version ---------------

    async loadDocument() {
        this.state.docLoading = true;
        try {
            this.state.doc = await this.orm.call("ncollection.audit.document", "nc_audit_document_event",
                [this.state.event.id]);
        } catch (error) {
            this.state.doc = { printable: false, reason: error.data?.message || String(error) };
        } finally {
            this.state.docLoading = false;
        }
    }
    pickVersion(id) {
        // version cards: the first click chooses one version, the second the other (the older one becomes A)
        const versions = this.state.history?.versions || [];
        const order = (vid) => versions.findIndex((v) => v.id === vid);
        if (!this.state.pickFirst || this.state.pickFirst === id) {
            this.state.pickFirst = id;
            return;
        }
        const [a, b] = [this.state.pickFirst, id].sort((x, y) => order(x) - order(y));
        this.state.pickFirst = null;
        this.state.compareA = a;
        this.state.compareB = b;
        return this.runCompare();
    }
    isPicked(id) {
        return [this.state.pickFirst, this.state.compareA, this.state.compareB].map(String).includes(String(id));
    }
    onFrameLoad(ev) {
        // the frame is laid out at a printed page's width (PAGE_WIDTH: every column of the report shows, its
        // breakpoints follow the frame), then scaled down to the space on screen, never above 1:1
        this.fitFrame(ev.target);
    }
    fitFrames() {
        // the space on screen changed (window resized, phone rotated): every document frame is scaled again
        for (const frame of document.querySelectorAll(".nc-au-docview iframe")) {
            this.fitFrame(frame);
        }
    }
    fitFrame(frame) {
        const view = frame.parentElement;
        const root = frame.contentDocument?.documentElement;
        if (!root || !view) {
            return;
        }
        const scale = Math.min(1, view.clientWidth / PAGE_WIDTH);
        const height = root.scrollHeight;
        frame.style.height = `${height}px`;
        frame.style.transform = `scale(${scale})`;
        frame.style.marginBottom = `${height * scale - height}px`;
        frame.style.marginRight = `${PAGE_WIDTH * scale - PAGE_WIDTH}px`;
    }
    versionOf(id) {
        return (this.state.history?.versions || []).find((v) => String(v.id) === String(id));
    }
    async previewRestore(logId) {
        const h = this.state.history;
        this.state.restoreDone = null;
        try {
            const preview = await this.orm.call("ncollection.audit.undo", "nc_restore_preview",
                [h.model, h.res_id, parseInt(logId, 10)]);
            preview.logId = parseInt(logId, 10);
            this.state.restore = preview;
        } catch (error) {
            this.notification.add(error.data?.message || String(error), { type: "danger" });
        }
    }
    confirmRestore() {
        const r = this.state.restore;
        this.dialog.add(ConfirmationDialog, {
            title: _t("Restore version %s", r.version),
            body: _t("Restore the document to version %s for every field and line marked as restorable?", r.version),
            confirmLabel: _t("Restore"),
            confirm: () => this.applyRestore(),
            cancel: () => {},
        });
    }
    async applyRestore() {
        const h = this.state.history;
        const r = this.state.restore;
        this.state.restoreBusy = true;
        try {
            this.state.restoreDone = await this.orm.call("ncollection.audit.undo", "nc_restore_apply",
                [h.model, h.res_id, r.logId, r.fingerprint]);
            this.notification.add(_t("Version restored. It is recorded in the Audit Log."), { type: "success" });
            this.state.history = await this.orm.call("ncollection.audit.service", "nc_audit_history",
                [h.model, h.res_id]);
            this.defaultCompare();
            await this.runCompare();
            this.state.restore = r; // keep the result in view (runCompare closes the preview panel)
        } catch (error) {
            this.notification.add(error.data?.message || String(error), { type: "danger", sticky: true });
        } finally {
            this.state.restoreBusy = false;
        }
    }
    async compareFromTimeline(a, b) {
        this.state.compareA = a;
        this.state.compareB = b;
        await this.runCompare();
        if (this.state.view === "event") {
            this.state.tab = "compare";
        }
    }
    get timelineItems() {
        // recorded events and the Invoice Amount Audit rows of the same document, newest first (each with its own
        // timestamp; within one second, events before amounts)
        const h = this.state.history;
        if (!h) {
            return [];
        }
        const items = h.versions.map((v) => ({ key: "e" + v.id, kind: "event", date: v.date, v }));
        for (const hd of h.headers || []) {
            items.push({ key: "h" + hd.id, kind: "header", date: hd.tx || hd.date, hd });
        }
        for (const a of h.amounts || []) {
            items.push({ key: "a" + a.id, kind: "amount", date: a.tx || a.date, a });
        }
        // newest first; within one second the server's own version order decides (transaction time, the document
        // before its lines, then the event id): a timestamp rounded to the second is never the only key
        const rank = (item) => (item.kind === "event" ? item.v.version : -1);
        return items.sort((x, y) => {
            if (x.date !== y.date) {
                return x.date < y.date ? 1 : -1;
            }
            if (x.kind !== y.kind) {
                return x.kind === "event" ? 1 : y.kind === "event" ? -1 : x.kind === "amount" ? -1 : 1;
            }
            return rank(y) - rank(x) || (x.key < y.key ? 1 : -1);
        });
    }
    get compareRows() {
        const rows = this.state.compare?.rows || [];
        return this.state.showUnchanged ? rows : rows.filter((r) => r.status !== "unchanged");
    }
    statusLabel(status) {
        return {
            changed: _t("Changed"), added: _t("Added"), removed: _t("Removed"), unchanged: _t("Unchanged"),
            unknown: _t("Not recorded"),
        }[status];
    }

    // ---- undo -------------------------------------------------------------

    async previewUndo() {
        const event = this.state.event;
        this.state.undo = await this.orm.call("ncollection.audit.undo", "nc_undo_preview", [event.id]);
        const selected = {};
        for (const row of this.state.undo.rows || []) {
            selected[row.field] = !!row.restorable;
        }
        this.state.undoSelected = selected;
    }
    get selectedFields() {
        return Object.keys(this.state.undoSelected).filter((k) => this.state.undoSelected[k]);
    }
    confirmUndo() {
        const undo = this.state.undo;
        const kind = undo.kind;
        if (kind === "update" && !this.selectedFields.length) {
            this.notification.add(_t("Choose at least one field to restore."), { type: "warning" });
            return;
        }
        const body = {
            update: _t("Restore %s field(s) of this document to their earlier values?", this.selectedFields.length),
            create: undo.modes[0] === "archive" ? _t("Archive the document this event created?")
                : _t("Delete the document this event created?"),
            delete: _t("Recreate the deleted document as a new document?"),
        }[kind];
        this.dialog.add(ConfirmationDialog, {
            title: _t("Confirm Undo"),
            body,
            confirmLabel: _t("Undo"),
            confirm: () => this.applyUndo(),
            cancel: () => {},
        });
    }
    async applyUndo() {
        this.state.undoBusy = true;
        try {
            const result = await this.orm.call("ncollection.audit.undo", "nc_undo_apply",
                [this.state.event.id, this.selectedFields, this.state.undo.fingerprint, this.state.undo.modes[0]]);
            this.state.undoDone = result;
            this.notification.add(_t("Undo done. It is recorded in the Audit Log."), { type: "success" });
            const id = this.state.event.id;
            this.state.event = await this.orm.call("ncollection.audit.service", "nc_audit_event", [id]);
            this.state.history = null;
            this.state.compare = null;
            this.state.undo = await this.orm.call("ncollection.audit.undo", "nc_undo_preview", [id]);
        } catch (error) {
            this.notification.add(error.data?.message || String(error), { type: "danger", sticky: true });
            await this.previewUndo();
        } finally {
            this.state.undoBusy = false;
        }
    }
}

registry.category("actions").add("ncollection_audit.audit_center", NcAuditCenter);
