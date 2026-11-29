/** @odoo-module **/
// Email Marketing dashboard (ncollection_mass_mailing). Every number comes from nc_dashboard_data (server-side
// aggregation of the database's own records, bounded); a rate the data cannot support is shown as "n/a", never 0.
import { Component, onMounted, onWillStart, onWillUnmount, useRef, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { loadBundle } from "@web/core/assets";
import { _t } from "@web/core/l10n/translation";
import { localization } from "@web/core/l10n/localization";
import { formatDateTime, deserializeDateTime } from "@web/core/l10n/dates";
import { formatInteger } from "@web/views/fields/formatters";

const PERIODS = [
    ["today", _t("Today")], ["last_7", _t("Last 7 Days")], ["last_30", _t("Last 30 Days")],
    ["this_month", _t("This Month")], ["last_month", _t("Last Month")], ["this_year", _t("This Year")],
    ["custom", _t("Custom Range")],
];
const STATES = [["", _t("All Statuses")], ["draft", _t("Draft")], ["in_queue", _t("In Queue")],
    ["sending", _t("Sending")], ["done", _t("Sent")]];
const SOURCES = [["", _t("All Sources")], ["manual", _t("Added manually")], ["import", _t("Imported from a file")],
    ["contacts", _t("Linked from Contacts")], ["crm", _t("From CRM")], ["none", _t("Not recorded")]];
// calm palette, readable in both themes
const C = { blue: "#2f5c9e", teal: "#2a8a7e", amber: "#b07d1a", red: "#a83232", grey: "#8a94a6", violet: "#6b5aa6" };

export class NcMarketingDashboard extends Component {
    static template = "ncollection_mass_mailing.Dashboard";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.menu = useService("menu");
        // the dashboard belongs to Email Marketing, never to Home: however it was opened (a link, a bookmark, a
        // script), the top bar and the sidebar show Email Marketing as the current application
        const app = this.menu.getApps().find((a) => a.xmlid === "mass_mailing.mass_mailing_menu_root");
        if (app && this.menu.getCurrentApp()?.id !== app.id) {
            this.menu.setCurrentMenu(app);
        }
        this.refs = {};
        for (const name of ["sent", "delivery", "engagement", "status", "growth", "sources", "countries"]) {
            this.refs[name] = useRef(name);
        }
        this.charts = [];
        this.periods = PERIODS;
        this.states = STATES;
        this.sources = SOURCES;
        this.state = useState({
            loading: true, error: "", data: null, options: { mailings: [], lists: [], users: [], tags: [] },
            filters: { period: "last_30", date_from: "", date_to: "", state: "", source: "", mailing_ids: [],
                       list_ids: [], user_ids: [], tag_ids: [] },
            more: false, sort: "sent_date", direction: "desc",
        });
        onWillStart(async () => {
            await loadBundle("web.chartjs_lib");
            this.state.options = await this.orm.call("ncollection.marketing.dashboard", "nc_dashboard_options", []);
            await this.load(false);
        });
        onMounted(() => this.renderCharts());
        onWillUnmount(() => this.destroyCharts());
    }

    // ---------------------------------------------------------------- data
    async load(render = true) {
        const ticket = (this.ticket = (this.ticket || 0) + 1);
        this.state.loading = true;
        this.state.error = "";
        try {
            const f = this.state.filters;
            const data = await this.orm.call("ncollection.marketing.dashboard", "nc_dashboard_data", [{
                ...f, mailing_ids: f.mailing_ids.map(Number), list_ids: f.list_ids.map(Number),
                user_ids: f.user_ids.map(Number), tag_ids: f.tag_ids.map(Number),
            }]);
            if (ticket !== this.ticket) {
                return; // an older answer arriving after a newer request is ignored
            }
            this.state.data = data;
        } catch (error) {
            if (ticket === this.ticket) {
                this.state.error = error.data?.message || String(error);
            }
        } finally {
            if (ticket === this.ticket) {
                this.state.loading = false;
            }
        }
        if (ticket !== this.ticket) {
            return;
        }
        if (render) {
            // after OWL has patched the DOM with the new data
            await Promise.resolve();
            requestAnimationFrame(() => this.renderCharts());
        }
    }

    setFilter(key, value) {
        this.state.filters[key] = value;
        if (key !== "date_from" && key !== "date_to") {
            this.load();
        }
    }
    isSel(key, id) {
        return this.state.filters[key].map(String).includes(String(id));
    }
    setMulti(key, value) {
        this.state.filters[key] = value ? [value] : [];
        this.load();
    }
    applyCustom() {
        if (this.state.filters.date_from && this.state.filters.date_to) {
            this.load();
        }
    }
    reset() {
        Object.assign(this.state.filters, { period: "last_30", date_from: "", date_to: "", state: "", source: "",
                                            mailing_ids: [], list_ids: [], user_ids: [], tag_ids: [] });
        this.load();
    }
    get activeChips() {
        const f = this.state.filters;
        const o = this.state.options;
        const chips = [];
        const name = (list, id, key = "name") => (list.find((x) => String(x.id) === String(id)) || {})[key] || id;
        if (f.state) {
            chips.push({ key: "state", label: STATES.find((s) => s[0] === f.state)[1] });
        }
        if (f.source) {
            chips.push({ key: "source", label: SOURCES.find((s) => s[0] === f.source)[1] });
        }
        for (const id of f.mailing_ids) {
            chips.push({ key: "mailing_ids", label: name(o.mailings, id, "subject") });
        }
        for (const id of f.list_ids) {
            chips.push({ key: "list_ids", label: name(o.lists, id) });
        }
        for (const id of f.user_ids) {
            chips.push({ key: "user_ids", label: name(o.users, id) });
        }
        for (const id of f.tag_ids) {
            chips.push({ key: "tag_ids", label: name(o.tags, id) });
        }
        return chips;
    }
    removeLabel(chip) {
        return _t("Remove filter: %s", chip.label);
    }
    removeChip(chip) {
        this.state.filters[chip.key] = Array.isArray(this.state.filters[chip.key]) ? [] : "";
        this.load();
    }

    // ---------------------------------------------------------------- formatting
    num(value) {
        return value === null || value === undefined ? "—" : formatInteger(Number(value));
    }
    rate(value) {
        return value === null || value === undefined ? _t("n/a") : `${value}%`;
    }
    when(value) {
        return value ? formatDateTime(deserializeDateTime(value), { format: "dd MMM yyyy HH:mm" }) : "";
    }
    statusLabel(state) {
        return (STATES.find((s) => s[0] === state) || [state, state])[1];
    }
    activityLabel(kind) {
        return {
            created: _t("Campaign created"), scheduled: _t("Campaign scheduled"), sent: _t("Campaign sent"),
            unsubscribed: _t("Unsubscribed"), imported: _t("Contact added"), bounced: _t("Bounced"),
            failed: _t("Delivery failed"),
        }[kind] || kind;
    }
    activityIcon(kind) {
        return { created: "fa-plus", scheduled: "fa-clock-o", sent: "fa-paper-plane", unsubscribed: "fa-user-times",
                 imported: "fa-user-plus", bounced: "fa-reply", failed: "fa-exclamation-triangle" }[kind] || "fa-circle";
    }

    get sortedCampaigns() {
        const rows = [...(this.state.data?.campaigns || [])];
        const key = this.state.sort;
        const dir = this.state.direction === "asc" ? 1 : -1;
        return rows.sort((a, b) => {
            const x = a[key] ?? -1;
            const y = b[key] ?? -1;
            return (x > y ? 1 : x < y ? -1 : 0) * dir;
        });
    }
    sortBy(key) {
        if (this.state.sort === key) {
            this.state.direction = this.state.direction === "asc" ? "desc" : "asc";
        } else {
            this.state.sort = key;
            this.state.direction = "desc";
        }
    }

    // ---------------------------------------------------------------- drilldowns (real records)
    openMailing(id) {
        this.action.doAction({ type: "ir.actions.act_window", res_model: "mailing.mailing", res_id: id,
                               views: [[false, "form"]] });
    }
    openMailings(state) {
        const domain = [["mailing_type", "=", "mail"]];
        if (state) {
            domain.push(["state", "=", state]);
        }
        this.action.doAction({ type: "ir.actions.act_window", name: _t("Mailings"), res_model: "mailing.mailing",
                               views: [[false, "list"], [false, "form"]], domain });
    }
    openTraces(statuses, extra = []) {
        const f = this.state.data.filters;
        const domain = [["is_test_trace", "=", false], ["create_date", ">=", `${f.date_from} 00:00:00`],
                        ["create_date", "<=", `${f.date_to} 23:59:59`], ...extra];
        if (statuses) {
            domain.push(["trace_status", "in", statuses]);
        }
        this.action.doAction({ type: "ir.actions.act_window", name: _t("Mailing Traces"), res_model: "mailing.trace",
                               views: [[false, "list"], [false, "form"]], domain });
    }
    openContacts(extra = []) {
        this.action.doAction({ type: "ir.actions.act_window", name: _t("Mailing Contacts"),
                               res_model: "mailing.contact", views: [[false, "list"], [false, "form"]],
                               domain: extra });
    }
    openList(id) {
        this.action.doAction({ type: "ir.actions.act_window", res_model: "mailing.list", res_id: id,
                               views: [[false, "form"]] });
    }

    // ---------------------------------------------------------------- charts
    destroyCharts() {
        for (const chart of this.charts) {
            chart.destroy();
        }
        this.charts = [];
    }
    chart(ref, config) {
        const el = this.refs[ref].el;
        if (!el || !window.Chart) {
            return;
        }
        config.options = Object.assign({ responsive: true, maintainAspectRatio: false, animation: false,
            plugins: { legend: { position: "bottom", rtl: localization.direction === "rtl",
                                 labels: { boxWidth: 10, usePointStyle: true } } } }, config.options || {});
        this.charts.push(new window.Chart(el, config));
    }
    renderCharts() {
        this.destroyCharts();
        const d = this.state.data;
        if (!d) {
            return;
        }
        const labels = d.series.map((r) => r.d);
        const line = (label, data, color) => ({ label, data, borderColor: color, backgroundColor: color + "22",
                                                tension: 0.25, fill: false, pointRadius: 2 });
        this.chart("sent", { type: "line", data: { labels, datasets: [
            line(_t("Sent"), d.series.map((r) => r.sent), C.blue),
            line(_t("Delivered"), d.series.map((r) => r.delivered), C.teal)] } });
        this.chart("delivery", { type: "bar", data: { labels, datasets: [
            { label: _t("Delivered"), data: d.series.map((r) => r.delivered), backgroundColor: C.teal },
            { label: _t("Bounced"), data: d.series.map((r) => r.bounced), backgroundColor: C.amber },
            { label: _t("Failed"), data: d.series.map((r) => r.failed), backgroundColor: C.red }] },
            options: { scales: { x: { stacked: true }, y: { stacked: true, beginAtZero: true } } } });
        this.chart("engagement", { type: "line", data: { labels, datasets: [
            line(_t("Opened"), d.series.map((r) => r.opened), C.violet),
            line(_t("Clicked"), d.series.map((r) => r.clicked), C.amber)] } });
        const k = d.kpis;
        this.chart("status", { type: "doughnut", data: {
            labels: [_t("Draft"), _t("In Queue"), _t("Sending"), _t("Sent")],
            datasets: [{ data: [k.draft, k.in_queue, k.sending, k.done],
                         backgroundColor: [C.grey, C.amber, C.blue, C.teal] }] },
            options: { cutout: "65%" } });
        const glabels = [...new Set([...d.growth.map((r) => r.d), ...d.subscriptions.map((r) => r.d)])].sort();
        const pick = (rows, key) => glabels.map((l) => (rows.find((r) => r.d === l) || {})[key] || 0);
        this.chart("growth", { type: "bar", data: { labels: glabels, datasets: [
            { label: _t("New contacts"), data: pick(d.growth, "new_contacts"), backgroundColor: C.blue },
            { label: _t("List sign-ups"), data: pick(d.subscriptions, "joined"), backgroundColor: C.teal }] },
            options: { scales: { y: { beginAtZero: true } } } });
        this.chart("sources", { type: "doughnut", data: { labels: d.audience.sources.map((s) => s.label),
            datasets: [{ data: d.audience.sources.map((s) => s.n),
                         backgroundColor: [C.blue, C.teal, C.violet, C.amber, C.grey] }] },
            options: { cutout: "65%" } });
        this.chart("countries", { type: "bar", data: { labels: d.audience.countries.map((s) => s.label),
            datasets: [{ label: _t("Contacts"), data: d.audience.countries.map((s) => s.n), backgroundColor: C.blue }] },
            options: { indexAxis: "y", plugins: { legend: { display: false } }, scales: { x: { beginAtZero: true } } } });
    }
}

registry.category("actions").add("ncollection_mass_mailing.dashboard", NcMarketingDashboard);
