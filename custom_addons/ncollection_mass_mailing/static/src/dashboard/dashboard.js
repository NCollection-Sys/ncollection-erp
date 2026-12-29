/** @odoo-module **/
// Email Marketing dashboard (ncollection_mass_mailing). Every number comes from nc_dashboard_data (server-side
// aggregation of the database's own records, bounded); a rate the data cannot support is shown as "n/a", never 0.
import { Component, onMounted, onWillStart, onWillUnmount, onWillUpdateProps, useRef, useState } from "@odoo/owl";
import { browser } from "@web/core/browser/browser";
import { cookie } from "@web/core/browser/cookie";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { loadBundle } from "@web/core/assets";
import { _t } from "@web/core/l10n/translation";
import { localization } from "@web/core/l10n/localization";
import { formatDate, formatDateTime, deserializeDate, deserializeDateTime } from "@web/core/l10n/dates";
import { formatInteger } from "@web/views/fields/formatters";
import { NcInboxFeed } from "./inbox_feed";

const PERIODS = [
    ["today", _t("Today")], ["last_7", _t("Last 7 Days")], ["last_30", _t("Last 30 Days")],
    ["this_month", _t("This Month")], ["last_month", _t("Last Month")], ["this_year", _t("This Year")],
    ["custom", _t("Custom Range")],
];
const STATES = [["", _t("All Statuses")], ["draft", _t("Draft")], ["in_queue", _t("In Queue")],
    ["sending", _t("Sending")], ["done", _t("Sent")]];
// REQ-05: which e-mails the figures cover
const EMAIL_SOURCES = [["all", _t("All Emails")], ["campaign", _t("Campaign Emails")], ["individual", _t("Individual Emails")]];
const SOURCES = [["", _t("All Sources")], ["manual", _t("Added manually")], ["import", _t("Imported from a file")],
    ["contacts", _t("Linked from Contacts")], ["crm", _t("From CRM")], ["none", _t("Not recorded")]];
// the brand's petrol shades and saffron, readable in both themes (the same tones as the KPI cards, dashboard.scss)
const C = { blue: "#0d7fa5", teal: "#2a93b6", amber: "#f4a62a", red: "#c8553d", grey: "#7f8f9c", violet: "#4fb6d6" };
const LABELS = {
    sent: _t("Emails Sent"), delivered: _t("Delivered"), opened: _t("Opened"), clicked: _t("Clicked"),
    bounced: _t("Bounced"), unsubscribed: _t("Unsubscribed"),
    queued: _t("queued"), byRule: _t("not sent by rule"), deliveryRate: _t("delivery rate"),
    openRate: _t("open rate"), clickRate: _t("click rate"), bounceRate: _t("bounce rate"), failed: _t("failed"),
    blacklisted: _t("blacklisted"), justNow: _t("Updated just now"), notTracked: _t("Not tracked"),
    campaignOnly: _t("campaign e-mails only"), openUnknown: _t("opening not known"),
    sentHint: _t("Every e-mail that left in the period: campaigns, individual e-mails and your Sent folder"),
    deliveredHint: _t("Sent, and no failure came back ÷ Sent"),
    openedHint: _t("Tracking image loaded ÷ e-mails whose opening can be known. Not a guaranteed read: blocked images are never counted."),
    clickedHint: _t("A tracked link was clicked ÷ delivered campaign e-mails"), bouncedHint: _t("Bounced ÷ Sent"),
    unsubscribedHint: _t("List opt-outs recorded in the period ÷ delivered campaign e-mails"),
};

/** A figure that counts up when it appears or changes; at once where motion is unwanted or nobody is watching. */
export class NcCountUp extends Component {
    static template = "ncollection_mass_mailing.CountUp";
    static props = { value: { optional: true }, fallback: { type: String, optional: true } };

    setup() {
        this.state = useState({ text: this.text(this.props.value) });
        onMounted(() => this.run(0, this.props.value));
        onWillUpdateProps((next) => {
            if (next.value !== this.props.value) {
                this.run(Number(this.props.value) || 0, next.value);
            }
        });
        onWillUnmount(() => browser.cancelAnimationFrame(this.frame));
    }
    text(value) {
        return value === null || value === undefined ? this.props.fallback || "—" : formatInteger(Number(value));
    }
    run(from, value) {
        browser.cancelAnimationFrame(this.frame);
        const to = Number(value);
        const still = document.hidden || browser.matchMedia("(prefers-reduced-motion: reduce)").matches;
        if (value === null || value === undefined || !to || still) {
            this.state.text = this.text(value);
            return;
        }
        const start = performance.now();
        const step = (now) => {
            const part = Math.min(1, Math.max(0, (now - start) / 800));
            this.state.text = this.text(Math.round(from + (to - from) * (1 - (1 - part) ** 3)));
            if (part < 1) {
                this.frame = browser.requestAnimationFrame(step);
            }
        };
        step(start);
    }
}

export class NcMarketingDashboard extends Component {
    static template = "ncollection_mass_mailing.Dashboard";
    static components = { NcInboxFeed, NcCountUp };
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
        for (const name of ["delivery", "engagement", "status", "growth", "sources", "countries"]) {
            this.refs[name] = useRef(name);
        }
        this.charts = [];
        this.periods = PERIODS;
        this.states = STATES;
        this.sources = SOURCES;
        this.emailSources = EMAIL_SOURCES;
        this.labels = LABELS;
        const dark = cookie.get("color_scheme") === "dark" ? "#dark" : "";
        this.heroIcon = `/ncollection_core/static/src/home/icons/email.svg${dark}`;
        this.state = useState({
            loading: true, error: "", data: null, options: { mailings: [], lists: [], users: [], tags: [] },
            filters: { period: "last_30", date_from: "", date_to: "", state: "", source: "", email_source: "all", mailing_ids: [],
                       list_ids: [], user_ids: [], tag_ids: [] },
            loadedAt: null, now: Date.now(), more: false, sort: "sent_date", direction: "desc",
        });
        onWillStart(async () => {
            await loadBundle("web.chartjs_lib");
            this.state.options = await this.orm.call("ncollection.marketing.dashboard", "nc_dashboard_options", []);
            await this.load(false);
        });
        onMounted(() => {
            this.renderCharts();
            this.clock = browser.setInterval(() => (this.state.now = Date.now()), 60000);
        });
        onWillUnmount(() => {
            browser.clearInterval(this.clock);
            this.destroyCharts();
        });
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
            this.state.loadedAt = this.state.now = Date.now();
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
        Object.assign(this.state.filters, { period: "last_30", date_from: "", date_to: "", state: "", source: "", email_source: "all",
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
    /** A figure that has no evidence (null) is "Not tracked", never 0. */
    tracked(value) {
        return value === null || value === undefined ? this.labels.notTracked : this.num(value);
    }
    /** Under Opened: how many delivered e-mails are left out of the rate because nobody can know if they were opened. */
    openedFoot(k) {
        const base = this.labels.openRate;
        return k.open_unknown ? `${base} · ${this.num(k.open_unknown)} ${this.labels.openUnknown}` : base;
    }
    /** Under Clicked: only campaign e-mails have tracked links. */
    clickedFoot(k) {
        const base = this.labels.clickRate;
        return k.individual_sent ? `${base} · ${this.labels.campaignOnly}` : base;
    }
    rate(value) {
        return value === null || value === undefined ? _t("n/a") : `${value}%`;
    }
    /** The rate beside a KPI figure: always "82.5%"; "n/a" where the period has no denominator. */
    ratePill(value) {
        return value === null || value === undefined ? _t("n/a") : `${Number(value).toFixed(1)}%`;
    }
    day(value) {
        return value ? formatDate(deserializeDate(value).reconfigure({ numberingSystem: "latn" })) : "";
    }
    /** How old the figures on the screen are. */
    get updated() {
        const minutes = Math.floor((this.state.now - (this.state.loadedAt || this.state.now)) / 60000);
        return minutes < 1 ? this.labels.justNow : _t("Updated %s min ago", minutes);
    }
    /** The small trend line of a card: the period's own figures, drawn in a 96 x 28 box. */
    spark(values) {
        const v = values.length > 1 ? values.map(Number) : [Number(values[0] || 0), Number(values[0] || 0)];
        const max = Math.max(...v);
        const min = Math.min(...v);
        return v.map((y, i) => {
            const height = max === min ? (max ? 0.5 : 0) : (y - min) / (max - min);
            return `${i ? "L" : "M"}${((i * 96) / (v.length - 1)).toFixed(1)} ${(25 - height * 21).toFixed(1)}`;
        }).join("");
    }
    /** Width of a KPI card's rate meter (0-100), from the server's rate; no rate = an empty meter, never invented. */
    pct(value) {
        const n = Number(value);
        return value === null || value === undefined || Number.isNaN(n) ? 0 : Math.max(0, Math.min(100, n));
    }
    /** Which charts have nothing to draw in the period: they show a sentence instead of an empty axis. */
    get empty() {
        const d = this.state.data;
        if (!d) {
            return {};
        }
        const none = (rows, keys) => !rows.some((r) => keys.some((key) => Number(r[key] || 0) > 0));
        const k = d.kpis;
        return {
            sent: none(d.series, ["sent", "delivered", "bounced", "failed"]),
            engagement: none(d.series, ["opened", "clicked"]),
            status: !(k.draft || k.in_queue || k.sending || k.done),
            growth: none(d.growth, ["new_contacts"]) && none(d.subscriptions, ["joined"]),
            sources: none(d.audience.sources, ["n"]),
        };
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
    onSortKey(ev, key) {
        if (ev.key === "Enter" || ev.key === " ") {
            ev.preventDefault();
            this.sortBy(key);
        }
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
    /** The e-mails a card counts: their content, and their status under it. */
    openSent(status) {
        this.action.doAction("ncollection_mass_mailing.action_nc_sent_emails", {
            additionalContext: { nc_sent: { status, filters: JSON.parse(JSON.stringify(this.state.filters)) } },
        });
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
        const style = getComputedStyle(el);
        const text = style.getPropertyValue("--nc-mkt-chart-text").trim() || "#5b6675";
        const grid = style.getPropertyValue("--nc-mkt-chart-grid").trim() || "rgba(120, 130, 145, .18)";
        const font = { family: style.fontFamily, size: 11 };
        const axes = { ticks: { color: text, font }, grid: { color: grid, drawTicks: false }, border: { display: false } };
        const options = config.options || {};
        if (config.type !== "doughnut") {
            options.scales = options.scales || {};
            for (const axis of ["x", "y"]) {
                options.scales[axis] = Object.assign({}, axes, options.scales[axis] || {});
                options.scales[axis].ticks = Object.assign({}, axes.ticks, (options.scales[axis] || {}).ticks || {});
            }
            options.scales.x.grid = { display: false };
        }
        config.options = Object.assign({ responsive: true, maintainAspectRatio: false, animation: false,
            interaction: { mode: "index", intersect: false },
            plugins: {
                legend: { position: "bottom", rtl: localization.direction === "rtl",
                          labels: { boxWidth: 8, boxHeight: 8, usePointStyle: true, pointStyle: "circle", padding: 14,
                                    color: text, font } },
                tooltip: { rtl: localization.direction === "rtl", backgroundColor: "rgba(20, 28, 40, .92)",
                           padding: 10, cornerRadius: 8, boxPadding: 4, usePointStyle: true,
                           titleFont: { ...font, weight: "600" }, bodyFont: font },
            } }, options);
        if (options.plugins && options.plugins.legend && options.plugins.legend.display === false) {
            config.options.plugins = { ...config.options.plugins, legend: { display: false } };
        }
        this.charts.push(new window.Chart(el, config));
    }
    renderCharts() {
        this.destroyCharts();
        const d = this.state.data;
        if (!d) {
            return;
        }
        const labels = d.series.map((r) => r.d);
        const line = (label, data, color) => ({ label, data, borderColor: color, backgroundColor: color + "1f",
                                                tension: 0.3, fill: true, borderWidth: 2, pointRadius: 0,
                                                pointHoverRadius: 4 });
        const bar = (label, data, color) => ({ label, data, backgroundColor: color, borderRadius: 4,
                                               maxBarThickness: 22 });
        this.chart("delivery", { type: "bar", data: { labels, datasets: [
            bar(_t("Delivered"), d.series.map((r) => r.delivered), C.teal),
            bar(_t("Bounced"), d.series.map((r) => r.bounced), C.amber),
            bar(_t("Failed"), d.series.map((r) => r.failed), C.red)] },
            options: { scales: { x: { stacked: true }, y: { stacked: true, beginAtZero: true } } } });
        this.chart("engagement", { type: "line", data: { labels, datasets: [
            line(_t("Opened"), d.series.map((r) => r.opened), C.violet),
            line(_t("Clicked"), d.series.map((r) => r.clicked), C.amber)] } });
        const k = d.kpis;
        this.chart("status", { type: "doughnut", data: {
            labels: [_t("Draft"), _t("In Queue"), _t("Sending"), _t("Sent")],
            datasets: [{ data: [k.draft, k.in_queue, k.sending, k.done],
                         backgroundColor: [C.grey, C.amber, "#7ccbe7", C.blue], borderWidth: 0, spacing: 2 }] },
            options: { cutout: "70%" } });
        const glabels = [...new Set([...d.growth.map((r) => r.d), ...d.subscriptions.map((r) => r.d)])].sort();
        const pick = (rows, key) => glabels.map((l) => (rows.find((r) => r.d === l) || {})[key] || 0);
        this.chart("growth", { type: "bar", data: { labels: glabels, datasets: [
            bar(_t("New contacts"), pick(d.growth, "new_contacts"), C.blue),
            bar(_t("List sign-ups"), pick(d.subscriptions, "joined"), C.teal)] },
            options: { scales: { y: { beginAtZero: true } } } });
        this.chart("sources", { type: "doughnut", data: { labels: d.audience.sources.map((s) => s.label),
            datasets: [{ data: d.audience.sources.map((s) => s.n),
                         backgroundColor: [C.blue, C.teal, C.violet, C.amber, C.grey], borderWidth: 0,
                         spacing: 2 }] },
            options: { cutout: "70%" } });
        this.chart("countries", { type: "bar", data: { labels: d.audience.countries.map((s) => s.label),
            datasets: [bar(_t("Contacts"), d.audience.countries.map((s) => s.n), C.blue)] },
            options: { indexAxis: "y", plugins: { legend: { display: false } }, scales: { x: { beginAtZero: true } } } });
    }
}

registry.category("actions").add("ncollection_mass_mailing.dashboard", NcMarketingDashboard);
