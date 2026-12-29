/** @odoo-module **/
/*
 * The NCollection report viewer: ONE client action that renders every engine
 * report (Trial Balance, General Ledger, Balance Sheet, P&L, Partner Ledger,
 * Aged, ...). The report is chosen by `action.context.nc_report_model`.
 *
 * It decides NOTHING about accounting. The numbers are the engine's own rows
 * (`ncollection.report.service.nc_report_run` -> the same wizard that backs
 * the PDF and XLSX exports); this file only lays them out and links them.
 * Nothing is recomputed here except presentation sums of figures already on
 * screen (a ledger section's total), exactly as a list view's footer does.
 *
 * Every link is a real record: the row carries the id, and a click opens
 * that record's own form through the action service, so access control is
 * Odoo's. A value with no id is rendered as plain text, never as a link.
 *
 * State lives in the URL (?nc_df=...), so a reload - including the reload
 * Odoo does when the user switches language - comes back to the same report
 * with the same filters. A per-tab in-memory copy covers the breadcrumb "back"
 * from a drilled record (that route no longer carries our parameters). It is
 * never written to storage.
 */
import {
    Component, onMounted, onWillStart, onWillUnmount, useExternalListener, useState,
} from "@odoo/owl";
import { Dialog } from "@web/core/dialog/dialog";
import { registry } from "@web/core/registry";
import { useAutofocus, useService } from "@web/core/utils/hooks";
import { router } from "@web/core/browser/router";
import { browser } from "@web/core/browser/browser";
import { _t } from "@web/core/l10n/translation";
import { formatFloat } from "@web/core/utils/numbers";
import { formatDate, deserializeDate } from "@web/core/l10n/dates";
import { user } from "@web/core/user";
import { NcManageColumnsDialog } from "@ncollection_core/list_columns/list_columns";

const { DateTime } = luxon;

// url key <- filter name
const URL_KEYS = {
    date_from: "nc_df", date_to: "nc_dt", target_move: "nc_tm", company_id: "nc_co",
    comparison_type: "nc_cmp", comparison_count: "nc_cn", basis: "nc_bs", amount_unit: "nc_au", comparison_date_from: "nc_cf", comparison_date_to: "nc_ct",
    journal_ids: "nc_j", account_ids: "nc_a", partner_ids: "nc_p",
};
const M2M = ["journal_ids", "account_ids", "partner_ids"];
// per-tab memory for breadcrumb "back"; module scope on purpose, never stored
const LAST = {};
const PAGE = 2000; // rows shown per section before a visible "show more" (Requirement 12: never a silent cut)

const PCT_KEYS = ["variance_pct", "ratio_pct"];
const DATE_KEYS = ["date", "date_maturity"];

// The amount columns whose figure IS the sum of the journal items a drill opens (the report's own period / date range).
const DRILL_COLUMNS = ["current_amount", "debit", "credit", "balance"];
// R03: the tax report figures that open their source journal items (the report marks the rows: nc_cell_drill).
const CELL_DRILL_COLUMNS = ["balance", "vat_amount", "recoverable_vat", "base", "tax_amount"];

// Filters the bar shows by themselves; everything else a report offers goes under Options.
const BAR_FILTERS = ["company_id", "date_from", "date_to", "target_move", "comparison_type", "comparison_count",
                     "comparison_date_from", "comparison_date_to", "partner_scope"];
const PICKER_ICONS = { journal_ids: "fa-book", account_ids: "fa-list-ol", partner_ids: "fa-users" };
// A drill hands its filters over once; after that the report keeps the user's own (breadcrumb "back").
const USED_PRESETS = new WeakSet();

export class NcReportNoteDialog extends Component {
    static template = "ncollection_account_reports.NoteDialog";
    static components = { Dialog };
    static props = { label: String, text: String, onSave: Function, close: Function };

    setup() {
        this.state = useState({ text: this.props.text });
        useAutofocus({ refName: "autofocus" });
    }

    async save(text) {
        await this.props.onSave(text);
        this.props.close();
    }
}

export class NcReportViewer extends Component {
    static template = "ncollection_account_reports.ReportViewer";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.dialog = useService("dialog");
        this.notification = useService("notification");
        this.model = this.props.action.context.nc_report_model;
        this.state = useState({
            loading: true,
            error: "",
            data: null,
            values: {},
            collapsed: {},   // group/row key -> true
            shown: {},       // group key -> rows shown
            picker: { field: "", term: "", options: [], active: -1, more: false, loading: false, open: false },
            pop: "",          // the one open panel: period | cmp | opts | more | report | pick_<field> | row_<key>
            popStyle: "",
            catalog: null,    // the other reports, read when the switcher is first opened
            hideUnposted: false,
            q: "",            // search in the report
            xbrlHelp: false,
            details: {},     // partner id -> { open, loading, rows }
        });
        this.mounted = false;
        this.pendingState = null;
        useExternalListener(window, "pointerdown", (ev) => this.onWindowPointerDown(ev), { capture: true });
        useExternalListener(window, "keydown", (ev) => this.onWindowKeydown(ev));
        onWillUnmount(() => browser.clearTimeout(this.searchTimer));
        onWillStart(async () => {
            await this.run(this.initialFilters());
        });
        onMounted(() => {
            // The action manager only writes the URL for a MOUNTED controller.
            this.mounted = true;
            if (this.pendingState) {
                this.props.updateActionState(this.pendingState);
            }
        });
    }

    // ------------------------------------------------------------ state
    initialFilters() {
        // A drill from another report hands its run's filters over (e.g. Account Balances -> the account's ledger).
        const preset = this.props.action.context && this.props.action.context.nc_report_filters;
        if (preset && typeof preset === "object" && !USED_PRESETS.has(preset)) {
            USED_PRESETS.add(preset);
            return { ...preset };
        }
        const cur = router.current || {};
        const filters = {};
        let any = false;
        if (cur.nc_x) {
            try {
                Object.assign(filters, JSON.parse(cur.nc_x));
                any = true;
            } catch {
                // a hand-edited URL: ignore the extras, keep the rest
            }
        }
        for (const [name, key] of Object.entries(URL_KEYS)) {
            if (cur[key] === undefined) {
                continue;
            }
            any = true;
            filters[name] = M2M.includes(name)
                ? String(cur[key]).split(",").filter(Boolean).map(Number)
                : cur[key];
        }
        if (any) {
            return filters;
        }
        return LAST[this.model] ? { ...LAST[this.model] } : {};
    }

    isM2M(name) {
        const meta = this.state.data && this.state.data.filters.find((f) => f.name === name);
        return meta ? meta.type === "many2many" : M2M.includes(name);
    }

    filtersFromValues(values) {
        const out = {};
        for (const [name, v] of Object.entries(values)) {
            out[name] = this.isM2M(name) ? v.map((r) => r.id) : v;
        }
        return out;
    }

    async run(filters) {
        this.state.loading = true;
        this.state.error = "";
        let data;
        try {
            data = await this.orm.call("ncollection.report.service", "nc_report_run", [this.model, filters]);
        } catch (error) {
            // the bar goes back to what is on the screen, so closing a panel does not send the failed choice again
            this.state.loading = false;
            if (this.state.data) {
                this.state.values = JSON.parse(JSON.stringify(this.state.data.values));
            }
            throw error;
        }
        if (data.error) {
            this.state.error = data.error;
            this.state.loading = false;
            return;
        }
        this.state.data = data;
        this.state.values = JSON.parse(JSON.stringify(data.values));
        this.state.collapsed = {};
        this.state.shown = {};
        this.state.details = {};
        this.applyDefaultCollapse();
        this.persist(this.filtersFromValues(data.values));
        this.state.loading = false;
    }

    persist(filters) {
        LAST[this.model] = filters;
        const state = {};
        for (const [name, key] of Object.entries(URL_KEYS)) {
            const v = filters[name];
            state[key] = Array.isArray(v) ? (v.length ? v.join(",") : undefined) : v || undefined;
        }
        const extras = {};
        for (const [name, v] of Object.entries(filters)) {
            if (!(name in URL_KEYS)) {
                extras[name] = v;
            }
        }
        state.nc_x = Object.keys(extras).length ? JSON.stringify(extras) : undefined;
        // Through the action's own state channel, so Odoo writes OUR keys next to
        // its own (action id) instead of one overwriting the other.
        this.pendingState = state;
        if (this.mounted) {
            this.props.updateActionState(state);
        }
    }

    applyDefaultCollapse() {
        // Requirement 12: every group, account and nested level opens EXPANDED - also after a filter change or a
        // refresh, and also for a large ledger (each section renders up to PAGE rows, then says how many remain).
        this.state.collapsed = {};
    }

    /** Request 09.2: a ledger's Debit / Credit cells in the company's Financial Colours, from the report's own
     *  perspective: on a receivable (or any non-payable) ledger a debit adds, on a supplier ledger a credit adds. */
    finClass(col, row) {
        if (!row || !row[col.key] || (col.key !== "debit" && col.key !== "credit")) {
            return "";
        }
        const payable = this.state.values && this.state.values.partner_scope === "payable";
        const adds = payable ? col.key === "credit" : col.key === "debit";
        return adds ? "o_nc_fin_in" : "o_nc_fin_out";
    }

    async apply() {
        await this.run(this.filtersFromValues(this.state.values));
    }

    /** Request 04: switching Scope clears the partners picked for the other scope, so no hidden stale filter ever
     *  narrows the new run. The server enforces the same rule (nc_report_run drops ineligible partners). */
    onScopeChange() {
        if (this.state.values.partner_ids && this.state.values.partner_ids.length) {
            this.state.values.partner_ids = [];
            this.notification.add(_t("Partners cleared: pick them again for this scope."), { type: "info" });
        }
    }

    async reset() {
        this.state.pop = "";
        await this.run({});
    }

    // ------------------------------------------------------ the filter bar
    get dirty() {
        const shown = this.filtersFromValues(this.state.data.values);
        return JSON.stringify(this.filtersFromValues(this.state.values)) !== JSON.stringify(shown);
    }

    /** Run again only if a choice really changed something. */
    async applyIfChanged() {
        const v = this.state.values;
        if (v.comparison_type === "custom" && !(v.comparison_date_from && v.comparison_date_to)) {
            return;                       // still being typed
        }
        if (this.dirty) {
            await this.apply();
        }
    }

    async setValue(name, value) {
        this.state.values[name] = value;
        await this.applyIfChanged();
    }

    /** Month, quarter and year around the end of the period on the screen; each steps back and forward. */
    get periodRows() {
        const v = this.state.values;
        const end = DateTime.fromISO(v.date_to || DateTime.local().toISODate());
        const locale = String(user.lang || "en").startsWith("ar") ? "ar-u-nu-latn" : undefined;
        const name = {
            month: (d) => d.toFormat("LLLL yyyy", locale ? { locale } : {}),
            quarter: (d) => _t("Q%(quarter)s %(year)s", { quarter: d.quarter, year: d.year }),
            year: (d) => String(d.year),
        };
        return ["month", "quarter", "year"].map((unit) => {
            const from = end.startOf(unit), to = end.endOf(unit);
            return {
                unit, from, label: name[unit](from),
                active: v.date_from === from.toISODate() && v.date_to === to.toISODate(),
            };
        });
    }

    async stepPeriod(row, step) {
        const day = row.from.plus({ [row.unit + "s"]: step });
        this.state.values.date_from = day.startOf(row.unit).toISODate();
        this.state.values.date_to = day.endOf(row.unit).toISODate();
        await this.applyIfChanged();
    }

    async setComparison(value) {
        this.state.values.comparison_type = value;
        await this.applyIfChanged();
    }

    get comparisonText() {
        const v = this.state.data.values;
        const option = this.field("comparison_type").options.find((o) => o[0] === v.comparison_type);
        const text = option ? option[1] : "";
        return v.comparison_count > 1 && ["previous_period", "previous_year"].includes(v.comparison_type)
            ? `${text} × ${v.comparison_count}` : text;
    }

    /** The Customers / Suppliers / All switch of the statement (the report's own partner_scope filter). */
    get scopeFilter() {
        return this.state.data ? this.state.data.filters.find((f) => f.name === "partner_scope" && f.type === "selection") : null;
    }

    async setScope(value) {
        if (this.state.values.partner_scope !== value) {
            this.state.values.partner_scope = value;
            this.onScopeChange();
            await this.applyIfChanged();
        }
    }

    get pickerFields() {
        return this.state.data.filters.filter((f) => f.type === "many2many");
    }

    pickerIcon(field) {
        return PICKER_ICONS[field.name] || "fa-filter";
    }

    pickerText(field) {
        const chosen = this.state.data.values[field.name] || [];
        if (!chosen.length) {
            return field.label;
        }
        return chosen.length === 1 ? chosen[0].name : `${field.label}: ${chosen.length}`;
    }

    get optionFields() {
        return this.state.data.filters.filter((f) => !BAR_FILTERS.includes(f.name) && f.type !== "many2many"
            && !(f.name === "comparison_count"));
    }

    /** How many options differ from the report's own default (sent by the server per filter), so a closed panel never
     *  hides an active one. */
    get optionsCount() {
        const v = this.state.data.values;
        const names = this.optionFields.map((f) => f.name).concat(["target_move"]);
        if (this.multiCompany) {
            names.push("company_id");
        }
        return this.state.data.filters.filter((f) => names.includes(f.name) && "default" in f
            && (v[f.name] || false) !== (f.default || false)).length;
    }

    // ------------------------------------------------------ panels
    async togglePop(name, ev) {
        const open = this.state.pop === name;
        // a line's menu is placed beside its button on the screen, so the table's own scrolling never cuts it
        const box = ev && ev.currentTarget.getBoundingClientRect();
        await this.closePop();
        if (open) {
            return;
        }
        if (box) {
            const x = Math.max(8, Math.min(box.left, window.innerWidth - 210));
            const y = Math.min(box.bottom + 4, window.innerHeight - 190);
            this.state.popStyle = `--nc-pop-x: ${x}px; --nc-pop-y: ${y}px`;
        }
        this.state.pop = name;
        this.state.xbrlHelp = false;
        if (name === "report" && !this.state.catalog) {
            const data = await this.orm.call("ncollection.report.service", "nc_report_catalog", []);
            this.state.catalog = data.categories
                .map((c) => ({ ...c, reports: c.reports.filter((r) => r.action_type === "ir.actions.client") }))
                .filter((c) => c.reports.length);
        }
    }

    /** Close the open panel; typed values that changed run the report. */
    async closePop() {
        if (!this.state.pop) {
            return;
        }
        this.state.pop = "";
        this.closePicker();
        await this.applyIfChanged();
    }

    async togglePicker(field) {
        const open = this.state.pop === "pick_" + field.name;
        await this.togglePop("pick_" + field.name);
        if (!open) {
            this.openPicker(field);
            browser.setTimeout(() => document.getElementById("f_pick_" + field.name)?.focus(), 0);
        }
    }

    openReport(report) {
        this.state.pop = "";
        return this.action.doAction(report.action_id, { stackPosition: "replaceCurrentAction" });
    }

    // ------------------------------------------------------ what one line offers
    noteOf(row) {
        return row.note_key && this.state.data.notes.find((n) => n.key === row.note_key);
    }

    rowActions(row) {
        const out = [];
        const add = (id, label, run) => out.push({ id, label, run });
        const v = this.state.data.values;
        const same = { date_from: v.date_from, date_to: v.date_to, target_move: v.target_move, company_id: v.company_id };
        if (row.move_line_id) {                    // a ledger's line: what it comes from
            this.sources(row).forEach((src) => add(src.model, src.label, () => this.openRecord(src)));
            add("item", _t("Journal Item"), () => this.openMoveLine(row));
            return out;
        }
        if (row.account_id && !row.partner_id) {
            if (!this.isLedger) {
                add("gl", _t("General Ledger"), () => this.openEngine("general_ledger", { ...same, account_ids: [row.account_id] }));
                add("items", _t("Journal Items"), () => this.drillRow(row));
            }
            add("account", _t("Open account"), () => this.openRecord({ model: "account.account", id: row.account_id }));
        }
        if (row.partner_id && !row.account_id) {
            const scope = v.partner_scope ? { partner_scope: v.partner_scope } : {};
            if (!this.isLedger) {
                add("pl", _t("Partner Ledger"), () => this.openEngine("partner_ledger", { ...same, ...scope, partner_ids: [row.partner_id] }));
            }
            add("partner", _t("Open contact"), () => this.openRecord({ model: "res.partner", id: row.partner_id }));
        }
        if (row.tax_id) {
            add("tax", _t("Open tax"), () => this.openRecord({ model: "account.tax", id: row.tax_id }));
        }
        if (row.note_key && this.state.data.can_note) {
            add("note", this.noteOf(row) ? _t("Edit note") : _t("Add a note"), () => this.editNote(row));
        }
        return out;
    }

    runRowAction(entry) {
        this.state.pop = "";
        return entry.run();
    }

    openEngine(name, filters) {
        return this.action.doAction("ncollection_account_reports.action_nc_view_" + name,
                                    { additionalContext: { nc_report_filters: filters } });
    }

    openStatement(row) {
        const v = this.state.data.values;
        return this.openEngine("partner_statement", {
            date_from: v.date_from, date_to: v.date_to, target_move: v.target_move, company_id: v.company_id,
            partner_scope: v.partner_scope, partner_ids: [row.partner_id],
        });
    }

    get isStatement() {
        return this.model === "ncollection.account.report.statement";
    }

    editNote(row) {
        const { model, id } = this.state.data.wizard;
        this.dialog.add(NcReportNoteDialog, {
            label: row.account_id ? this.accountLabel(row.account_id) : row.partner_id ? this.partnerLabel(row.partner_id) : String(row.label || ""),
            text: (this.noteOf(row) || {}).text || "",
            onSave: async (text) => {
                this.state.data.notes = await this.orm.call("ncollection.report.service", "nc_report_note_save",
                                                            [model, id, row.note_key, text]);
            },
        });
    }

    async openUnposted() {
        const { model, id } = this.state.data.wizard;
        return this.action.doAction(await this.orm.call("ncollection.report.service", "nc_report_unposted", [model, id]));
    }

    /** Scope as toggle buttons: Left / Right (mirrored in RTL) move the choice, like a segmented control. */
    onScopeKeydown(ev) {
        const opts = this.scopeFilter ? this.scopeFilter.options.map((o) => o[0]) : [];
        const i = opts.indexOf(this.state.values.partner_scope);
        const rtl = getComputedStyle(ev.currentTarget).direction === "rtl";
        const step = { ArrowRight: rtl ? -1 : 1, ArrowLeft: rtl ? 1 : -1 }[ev.key];
        if (!step || i < 0) {
            return;
        }
        ev.preventDefault();
        const next = opts[(i + step + opts.length) % opts.length];
        this.setScope(next);
        const btn = ev.currentTarget.querySelector(`[data-scope="${next}"]`);
        if (btn) {
            btn.focus();
        }
    }

    // ------------------------------------------------------ Requirement 04: Columns
    /** The report's own columns, shown / hidden / reordered and saved per user (or as the company default); the server
     * applies the same arrangement to the screen, the PDF and the XLSX, so the report is simply run again. */
    async openColumns() {
        const d = this.state.data;
        const key = d.column_key;
        const pref = await this.orm.call("ncollection.list.column.pref", "nc_get", [key]);
        const shown = new Set(d.columns.map((c) => c.key));
        const rank = new Map(d.columns.map((c, i) => [c.key, i]));
        const rows = [...d.all_columns]
            .sort((a, b) => (rank.has(a.key) ? rank.get(a.key) : 1e6) - (rank.has(b.key) ? rank.get(b.key) : 1e6))
            .map((c) => ({ name: c.key, label: c.label, visible: shown.has(c.key), width: (pref.widths || {})[c.key] || null }));
        this.dialog.add(NcManageColumnsDialog, {
            rows,
            canCompany: !!pref.can_company,
            source: pref.source || "view",
            onSave: async (payload, scope) => {
                await this.orm.call("ncollection.list.column.pref", "nc_save",
                                    [key, payload.order, payload.hidden, payload.widths, scope]);
                await this.apply();
            },
            onReset: async (scope) => {
                await this.orm.call("ncollection.list.column.pref", "nc_reset", [key, scope]);
                await this.apply();
            },
        });
    }

    // ------------------------------------------------------ report shape
    /** The row above the headings that names each pair of columns (Trial Balance); empty when no column has one. */
    get headerGroups() {
        const out = [];
        for (const col of this.columns) {
            const last = out[out.length - 1];
            if (last && last.label === (col.group || "")) {
                last.span++;
            } else {
                out.push({ label: col.group || "", span: 1 });
            }
        }
        return out.some((g) => g.label) ? out : [];
    }

    get columns() {
        return this.state.data ? this.state.data.columns : [];
    }

    /** The column that carries "Opening balance" / "Total": the description if shown, else the first text column. */
    get summaryLabelKey() {
        const cols = this.columns;
        if (cols.some((c) => c.key === "label")) {
            return "label";
        }
        const text = cols.find((c) => !this.isMoney(c));
        return text ? text.key : "";
    }

    get isLedger() {
        const d = this.state.data;
        return !!d && d.rows.some((r) => "is_initial" in r);
    }

    get groupBy() {
        // a ledger is "of" an account (General Ledger) or of a partner (Partner
        // Ledger / Statement, which list an Account column instead)
        // (read from what the report offers, so hiding that column does not change how the ledger is grouped)
        return this.state.data.all_columns.some((c) => c.key === "account_name") ? "partner_id" : "account_id";
    }

    get groupKeys() {
        const keys = [];
        for (const r of this.state.data.rows) {
            if (r.is_initial) {
                keys.push(this.gkey(r));
            }
        }
        return keys;
    }

    gkey(row) {
        return "g" + row[this.groupBy];
    }

    /** Visible table body: [{kind, row, key, ...}] */
    get body() {
        const d = this.state.data;
        if (!d) {
            return [];
        }
        return this.isLedger ? this.ledgerBody() : this.treeBody();
    }

    get query() {
        return this.state.q.trim().toLowerCase();
    }

    ledgerBody() {
        const out = [];
        const rows = this.state.data.rows;
        const all = { debit: 0, credit: 0, closing: 0 };
        let i = 0;
        while (i < rows.length) {
            const head = rows[i];
            const key = this.gkey(head);
            const items = [];
            i++;
            while (i < rows.length && !rows[i].is_initial) {
                items.push(rows[i]);
                i++;
            }
            const closed = !!this.state.collapsed[key];
            const closing = items.length ? items[items.length - 1].running_balance : head.running_balance;
            const debit = items.reduce((s, r) => s + (r.debit || 0), 0);
            const credit = items.reduce((s, r) => s + (r.credit || 0), 0);
            if (this.query && !this.sectionLabel(head).toLowerCase().includes(this.query)) {
                continue;
            }
            all.debit += debit;
            all.credit += credit;
            all.closing += closing;
            out.push({ kind: "section", key, row: head, count: items.length, closed, closing, debit, credit });
            if (!closed) {
                if (head.running_balance) {
                    out.push({ kind: "opening", key: key + "o", row: head });
                }
                const limit = this.state.shown[key] || PAGE;
                items.slice(0, limit).forEach((r, n) => out.push({ kind: "line", key: key + "l" + n, row: r }));
                if (items.length > limit) {
                    out.push({ kind: "more", key: key + "m", group: key, left: items.length - limit });
                }
                out.push({ kind: "total", key: key + "t", head, debit, credit, closing });
            }
        }
        if (out.filter((r) => r.kind === "section").length > 1) {
            out.push({ kind: "ledgergrand", key: "all", ...all });
        }
        return out;
    }

    treeBody() {
        // rows carry `level`; a row owns the following rows of a deeper level
        const rows = this.state.data.rows;
        const out = [];
        if (this.state.data.detail) {
            return this.detailBody(rows);
        }
        let hideBelow = null;
        rows.forEach((row, idx) => {
            const level = row.level || 0;
            if (this.query && !(level && String(row.label || row.partner_name || "").toLowerCase().includes(this.query))) {
                return;                       // searching: only the lines that match, whatever is folded
            }
            if (hideBelow !== null && !this.query) {
                if (level > hideBelow) {
                    return;
                }
                hideBelow = null;
            }
            const next = rows[idx + 1];
            const hasChildren = !!next && (next.level || 0) > level;
            const key = "r" + idx;
            out.push({ kind: "row", key, row, level, hasChildren, closed: !!this.state.collapsed[key] });
            if (hasChildren && this.state.collapsed[key]) {
                hideBelow = level;
            }
        });
        return out;
    }

    /** Summary rows that expand into their documents (Aged: open invoices). */
    detailBody(rows) {
        const out = [];
        for (const row of rows) {
            if (this.query && !String(row.partner_name || row.label || "").toLowerCase().includes(this.query)) {
                continue;
            }
            const d = this.state.details[row.partner_id];
            out.push({ kind: "row", key: "p" + row.partner_id, row, level: 0, hasChildren: false,
                       hasDetail: true, closed: !(d && d.open) });
            if (d && d.open) {
                if (d.loading) {
                    out.push({ kind: "loading", key: "pl" + row.partner_id });
                }
                for (const line of d.rows || []) {
                    out.push({ kind: "detail", key: "pd" + row.partner_id + "_" + line.move_id + line.due, line });
                }
            }
        }
        return out;
    }

    async toggleDetail(row) {
        const id = row.partner_id;
        if (!this.state.details[id]) {
            this.state.details[id] = { open: false, loading: false, rows: null };
        }
        // re-read through the reactive state: mutating the object we just
        // assigned would not re-render
        const d = this.state.details[id];
        d.open = !d.open;
        if (d.open && d.rows === null) {
            d.loading = true;
            d.rows = await this.orm.call("ncollection.report.service", "nc_report_detail", [
                this.state.data.wizard.model, this.state.data.wizard.id, id,
            ]);
            d.loading = false;
        }
    }

    toggle(key) {
        this.state.collapsed[key] = !this.state.collapsed[key];
    }

    expandAll() {
        this.state.collapsed = {};
    }

    collapseAll() {
        const rows = this.state.data.rows;
        const next = {};
        if (this.isLedger) {
            for (const key of this.groupKeys) {
                next[key] = true;
            }
        } else {
            rows.forEach((row, idx) => {
                const n = rows[idx + 1];
                if (n && (n.level || 0) > (row.level || 0) && (row.level || 0) <= 1) {
                    next["r" + idx] = true;
                }
            });
        }
        this.state.collapsed = next;
    }

    get allFolded() {
        return Object.values(this.state.collapsed).some(Boolean);
    }

    showMore(group) {
        this.state.shown[group] = (this.state.shown[group] || PAGE) + PAGE;
    }

    // ------------------------------------------------------- formatting
    isMoney(col) {
        return col.type === "monetary" || PCT_KEYS.includes(col.key);
    }

    /** What a cell shows: nothing for a heading without a figure, brackets below zero, the chosen unit. */
    amount(value, col, row) {
        if (value === null || value === undefined) {
            return "";
        }
        if (PCT_KEYS.includes(col.key)) {
            if (col.key === "variance_pct" && row && (!row.previous_amount || row.style === "section")) {
                return "";                    // no percentage of nothing
            }
            return formatFloat(value || 0, { digits: [16, 1] }) + "%";
        }
        return this.money(value);
    }

    money(value) {
        const { factor, digits } = this.state.data.unit;
        const shown = Number(((value || 0) / factor).toFixed(digits)) || 0;
        const text = formatFloat(Math.abs(shown), { digits: [16, digits] });
        return shown < 0 ? `(${text})` : text;
    }

    /** Whether an open heading leaves its figure to the "Total" line that closes it. */
    leavesFigure(item) {
        return !!item.row.totalled && !(item.closed && item.level);
    }

    totalOf(name) {
        return _t("Total %s", name);
    }

    amountClass(row, col) {
        const value = row[col.key];
        if (col.key === "variance_pct") {
            return !value || !row.previous_amount ? " is-zero" : value * (row.trend || 1) > 0 ? " is-up" : " is-down";
        }
        return (value ? "" : " is-zero") + (this.isNegative(value) ? " is-neg" : "");
    }

    /** A ledger's balance on the other side (a customer in credit), a zero one muted. */
    balanceClass(value) {
        return Math.abs(value || 0) < 0.005 ? " is-zero" : value < 0 ? " is-credit" : "";
    }

    isNegative(value) {
        return typeof value === "number" && value < 0;
    }

    date(value) {
        // Latin digits in every language, matching the amounts beside them.
        return value
            ? formatDate(deserializeDate(value)).replace(/[٠-٩]/g, (d) => String(d.charCodeAt(0) - 0x0660))
            : "";
    }

    showMoreLabel(left) {
        return _t("Show more (%s remaining)", left);
    }

    cell(row, col) {
        const v = row[col.key];
        if (DATE_KEYS.includes(col.key)) {
            return this.date(v);
        }
        return v === undefined || v === null || v === false ? "" : v;
    }

    /** A ledger line names its account by the code, so the line stays one line; the full name is its tooltip. */
    shortCell(row, col) {
        const account = col.key === "account_name" && this.state.data.accounts[row.account_id];
        return (account && account.code) || this.cell(row, col);
    }

    /** The record a cell links to, or null: never a link without an id. */
    link(row, col) {
        const k = col.key;
        if (row.is_initial) {
            return null;
        }
        if (k === "move_name" && row.move_id) {
            return { model: "account.move", id: row.move_id };
        }
        if (k === "journal_name" && row.journal_id) {
            return { model: "account.journal", id: row.journal_id };
        }
        if (k === "partner_name" && row.partner_id) {
            return { model: "res.partner", id: row.partner_id };
        }
        if (k === "account_name" && row.account_id) {
            return { model: "account.account", id: row.account_id };
        }
        if (k === "label" && row.tax_id) {
            return { model: "account.tax", id: row.tax_id };
        }
        if (k === "label" && row.link_partner && row.partner_id) {
            return { model: "res.partner", id: row.partner_id };
        }
        if ((k === "label") && row.account_id && !this.isLedger) {
            return { model: "account.account", id: row.account_id };
        }
        return null;
    }

    /** A summary row that stands for ONE account (never a group or a total) can open its journal items. */
    canDrill(row, col) {
        if (row.nc_cell_drill) {
            // R03: a tax figure opens its source journal items (a zero figure has none: not clickable)
            return CELL_DRILL_COLUMNS.includes(col.key) && Boolean(row[col.key])
                && !!(this.state.data && this.state.data.wizard);
        }
        // Only the figures the drill domain reproduces: the current / period amounts. Opening, closing, previous
        // period and variance columns are other sums, and opening the current period's items under them would lie.
        return !!(row.account_id && !row.is_initial && !this.isLedger && DRILL_COLUMNS.includes(col.key)
            && this.state.data && this.state.data.wizard);
    }

    /** Open the journal items behind a row: the server builds the domain (the report's own filters + the row's
     *  account) and checks the run; this only opens what it returns. */
    async drillRow(row, col) {
        try {
            const action = row.nc_cell_drill && col
                ? await this.orm.call(
                    "ncollection.report.service", "nc_report_drill_cell",
                    [this.state.data.wizard.model, this.state.data.wizard.id, row.nc_cell_drill, col.key],
                    { label: [row.box, row.label, col.label].filter(Boolean).join(" · ") }
                )
                : await this.orm.call(
                    "ncollection.report.service", "nc_report_drill",
                    [this.state.data.wizard.model, this.state.data.wizard.id],
                    { account_id: row.account_id, label: row.label || "" }
                );
            // QA-B: the server opens the items IN the report's company when that (authorized) company is not ticked
            // in the switcher, but the web client rebuilds every request's companies from the switcher. Tick it, as
            // Odoo's own form view does for a record of another allowed company - never an empty list.
            const wanted = (action.context && action.context.allowed_company_ids) || [];
            const active = user.activeCompanies.map((c) => c.id);
            const missing = wanted.filter((id) => !active.includes(id));
            if (missing.length) {
                await user.activateCompanies(active.concat(missing), { reload: false });
            }
            await this.action.doAction(action);
        } catch {
            this.notification.add(_t("These journal items cannot be opened."), { type: "warning" });
        }
    }

    openRecord(link) {
        if (!link) {
            return;
        }
        return this.action.doAction({
            type: "ir.actions.act_window",
            res_model: link.model,
            res_id: link.id,
            views: [[false, "form"]],
            target: "current",
        });
    }

    accountLabel(id) {
        const a = this.state.data.accounts[id];
        return a ? (a.code ? `${a.code} — ${a.name}` : a.name) : "";
    }

    partnerLabel(id) {
        return this.state.data.partners[id] || "";
    }

    sectionLabel(row) {
        return this.groupBy === "partner_id" ? this.partnerLabel(row.partner_id) : this.accountLabel(row.account_id);
    }

    sectionCode(row) {
        const a = this.groupBy === "account_id" && this.state.data.accounts[row.account_id];
        return a ? a.code : "";
    }

    sectionName(row) {
        const a = this.groupBy === "account_id" && this.state.data.accounts[row.account_id];
        return a ? a.name : this.sectionLabel(row);
    }

    sectionLink(row) {
        return this.groupBy === "partner_id" && row.partner_id
            ? { model: "res.partner", id: row.partner_id }
            : row.account_id ? { model: "account.account", id: row.account_id } : null;
    }

    /** Drill from a ledger line's source documents (only those that exist). */
    sources(row) {
        const out = [];
        if (row.payment_id) {
            out.push({ label: _t("Payment"), model: "account.payment", id: row.payment_id });
        }
        if (row.sale_order_id) {
            out.push({ label: _t("Sale order"), model: "sale.order", id: row.sale_order_id });
        }
        if (row.purchase_order_id) {
            out.push({ label: _t("Purchase order"), model: "purchase.order", id: row.purchase_order_id });
        }
        return out;
    }

    openMoveLine(row) {
        if (row.move_line_id) {
            return this.openRecord({ model: "account.move.line", id: row.move_line_id });
        }
    }

    // ----------------------------------------------------------- header
    get periodText() {
        const p = this.state.data.period;
        return this.state.data.period_name || (p.to ? this.date(p.to) : "");
    }

    has(name) {
        return !!this.state.data && this.state.data.filters.some((f) => f.name === name);
    }

    field(name) {
        return this.state.data.filters.find((f) => f.name === name);
    }

    /** Filters beyond the shared set (Aged: receivable/payable, bucket size...). */
    get extraFilters() {
        return this.state.data.filters.filter((f) => !f.shared);
    }

    get showExpand() {
        return this.isLedger || this.state.data.rows.some((r, i, a) => a[i + 1] && (a[i + 1].level || 0) > (r.level || 0));
    }

    get multiCompany() {
        return (user.allowedCompanies || []).length > 1;
    }

    get companies() {
        return user.allowedCompanies || [];
    }

    // --------------------------------------------------------- pickers
    // Journals / Accounts / Partners (and a report's extra many2many filters): the suggestions open as soon as the
    // field is focused (empty term = the first records the user may choose, for the report's company), typing
    // filters them (debounced), arrows + Enter pick, Escape / a click outside close. The server decides what may
    // be listed (ncollection.report.service.nc_report_suggest runs as the user, no sudo).
    openPicker(field) {
        if (this.state.picker.field !== field.name) {
            this.state.picker = { field: field.name, term: "", options: [], active: -1, more: false,
                                  loading: false, open: true };
        }
        this.state.picker.open = true;
        this.fetchSuggestions(field, this.state.picker.term, false);
    }

    searchRelation(field, term) {
        if (this.state.picker.field !== field.name) {
            this.openPicker(field);
        }
        this.state.picker.term = term;
        this.state.picker.open = true;
        browser.clearTimeout(this.searchTimer);
        this.searchTimer = browser.setTimeout(() => this.fetchSuggestions(field, term, false), 200);
    }

    async fetchSuggestions(field, term, append) {
        // answers can arrive out of order; only the latest request may paint
        const ticket = (this.searchTicket = (this.searchTicket || 0) + 1);
        const picker = this.state.picker;
        picker.loading = true;
        const taken = (this.state.values[field.name] || []).map((r) => r.id);
        const result = await this.orm.call("ncollection.report.service", "nc_report_suggest", [
            this.state.data.wizard.model, field.name, term || "",
        ], {
            company_id: this.state.values.company_id || false,
            exclude_ids: taken,
            // a statement / partner ledger offers only partners of the chosen Scope (customers / suppliers)
            scope: this.state.values.partner_scope || false,
            offset: append ? picker.options.length : 0,
            limit: 20,
        });
        if (ticket !== this.searchTicket || this.state.picker.field !== field.name) {
            return;
        }
        picker.options = append ? picker.options.concat(result.records) : result.records;
        picker.more = result.more;
        picker.loading = false;
        if (!append) {
            picker.active = picker.options.length ? 0 : -1;
        }
    }

    loadMore(field) {
        this.fetchSuggestions(field, this.state.picker.term, true);
    }

    onPickerKeydown(field, ev) {
        const picker = this.state.picker;
        if (ev.key === "Escape") {
            return;                       // the panel closes with its list (onWindowKeydown)
        }
        if (ev.key === "ArrowDown" || ev.key === "ArrowUp") {
            ev.preventDefault();
            if (!picker.open || picker.field !== field.name) {
                this.openPicker(field);
                return;
            }
            const n = picker.options.length;
            if (n) {
                picker.active = (picker.active + (ev.key === "ArrowDown" ? 1 : n - 1)) % n;
                const el = ev.target.closest(".o_nc_rep__f--picker")?.querySelector(
                    `.o_nc_rep__options [data-index="${picker.active}"]`);
                el?.scrollIntoView({ block: "nearest" });
            }
            return;
        }
        if (ev.key === "Enter") {
            ev.preventDefault();      // never submit / refresh the report from a picker
            const option = picker.options[picker.active];
            if (picker.open && option) {
                this.pick(field, option, ev.target);
            }
            return;
        }
        if (ev.key === "Backspace" && !ev.target.value && (this.state.values[field.name] || []).length) {
            const values = this.state.values[field.name];
            this.unpick(field, values[values.length - 1].id);
        }
        if (ev.key === "Tab") {
            this.closePicker();
        }
    }

    closePicker() {
        browser.clearTimeout(this.searchTimer);
        this.searchTicket = (this.searchTicket || 0) + 1;
        this.state.picker = { field: "", term: "", options: [], active: -1, more: false, loading: false,
                              open: false };
    }

    pick(field, option, input) {
        this.state.values[field.name].push({ id: option.id, name: option.name });
        // stay in the field, ready for the next choice (multi-selection is kept)
        this.state.picker.term = "";
        this.state.picker.options = this.state.picker.options.filter((o) => o.id !== option.id);
        this.state.picker.active = Math.min(this.state.picker.active, this.state.picker.options.length - 1);
        if (input) {
            input.value = "";
            input.focus();
        }
        this.fetchSuggestions(field, "", false);
    }

    unpick(field, id) {
        this.state.values[field.name] = this.state.values[field.name].filter((r) => r.id !== id);
        if (this.state.picker.field === field.name && this.state.picker.open) {
            this.fetchSuggestions(field, this.state.picker.term, false);
        }
    }

    // ------------------------------------------------------ dropdowns
    // One window listener closes the open panel when the user presses or taps OUTSIDE it (capture phase: the click is
    // not swallowed and nothing else is triggered), and on Escape.
    onWindowPointerDown(ev) {
        const box = ev.target.closest && ev.target.closest(".o_nc_rep__pop-box");
        if (this.state.pop && (!box || box.dataset.pop !== this.state.pop)) {
            this.closePop();
        }
    }

    onWindowKeydown(ev) {
        if (ev.key === "Escape" && this.state.pop) {
            const button = document.querySelector(`.o_nc_rep__pop-box[data-pop="${this.state.pop}"] button`);
            this.closePop();
            button?.focus();
        }
    }

    // ----------------------------------------------------------- print
    // Print opens the PDF in a new tab (the browser's viewer prints it); it never downloads. The PDF is the very
    // report action Export's PDF uses (nc_report_export: same report, same wizard record holding the filters, same
    // print payload and template), so what the tab shows is what Export would save.
    async printReport() {
        this.state.pop = "";
        const act = await this.orm.call("ncollection.report.service", "nc_report_export", [
            this.state.data.wizard.model, this.state.data.wizard.id, "pdf",
        ]);
        const ids = (act.context && act.context.active_ids) || [this.state.data.wizard.id];
        browser.open(`/report/pdf/${act.report_name}/${ids.join(",")}`, "_blank");
    }

    // ----------------------------------------------------------- export
    /** The statement's PDF in the mail composer, addressed to its one partner: a draft, sent only by the user. */
    async sendStatement() {
        const { model, id } = this.state.data.wizard;
        return this.action.doAction(await this.orm.call(model, "action_send", [[id]]));
    }

    async exportReport(kind) {
        this.state.pop = "";
        const act = await this.orm.call("ncollection.report.service", "nc_report_export", [
            this.state.data.wizard.model, this.state.data.wizard.id, kind,
        ]);
        if (kind !== "pdf") {
            // xlsx and xbrl are downloads (act_url with target download)
            return this.action.doAction(act);
        }
        // Odoo downloads a PDF with a background request. A download manager or a
        // browser policy can swallow that response (seen: IDM answering 204), and
        // Odoo then reports it as "Arbitrary Uncaught Python Exception" although
        // the server produced a valid PDF. Say what happened and open the same
        // report in a tab instead of leaving the user with a stack-trace dialog.
        try {
            return await this.action.doAction(act);
        } catch (error) {
            if (error && error.data && error.data.name) {
                throw error; // a real server error (AccessError, QWeb ...) is not a blocked download
            }
            const ids = (act.context && act.context.active_ids) || [this.state.data.wizard.id];
            this.notification.add(
                _t("The PDF download was blocked by the browser or a download manager. Opening the report in a new tab instead."),
                { type: "warning", sticky: false }
            );
            browser.open(`/report/pdf/${act.report_name}/${ids.join(",")}`, "_blank");
        }
    }
}

registry.category("actions").add("ncollection_account_reports.report_viewer", NcReportViewer);
