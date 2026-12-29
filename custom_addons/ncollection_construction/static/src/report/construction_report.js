/** @odoo-module **/
// One screen for every Construction report and the overview. The server decides which reports, projects and figures
// this user gets (ncollection.construction.report); this file only shows them.
import { Component, onWillStart, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { Layout } from "@web/search/layout";
import { useService } from "@web/core/utils/hooks";
import { useSetupAction } from "@web/search/action_hook";
import { KeepLast } from "@web/core/utils/concurrency";
import { standardActionServiceProps } from "@web/webclient/actions/action_service";
import { formatDate, deserializeDate } from "@web/core/l10n/dates";
import { formatFloat } from "@web/core/utils/numbers";
import { _t } from "@web/core/l10n/translation";

const NUMERIC = ["money", "qty", "percent", "int"];
const MODEL = "ncollection.construction.report";

export class ConstructionReport extends Component {
    static template = "ncollection_construction.Report";
    static components = { Layout };
    static props = { ...standardActionServiceProps };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.keepLast = new KeepLast();
        const params = this.props.action.params || {};
        const saved = (this.props.state && this.props.state.filters) || {};
        this.fixed = params.kind === "overview";
        this.state = useState({
            loading: true,
            options: { reports: [], projects: [], partners: [], export: false },
            data: null,
            kind: params.kind || "progress",
            project: (params.project_ids && params.project_ids[0]) || 0,
            partner: 0,
            status: "",
            date_from: "",
            date_to: "",
            ...saved,
        });
        // coming back from a document finds the same report and filters
        useSetupAction({
            getLocalState: () => {
                const { kind, project, partner, status, date_from, date_to } = this.state;
                return { filters: { kind, project, partner, status, date_from, date_to } };
            },
        });
        onWillStart(async () => {
            this.state.options = await this.orm.call(MODEL, "options", []);
            const kinds = this.state.options.reports.map((r) => r.kind);
            if (!kinds.includes(this.state.kind) && kinds.length) {
                this.state.kind = kinds[0];
            }
            await this.load();
        });
        this.statuses = [
            ["", _t("Approved, completed and closed")],
            ["draft", _t("Draft")],
            ["submitted", _t("In review")],
            ["approved", _t("Approved")],
            ["completed", _t("Completed")],
            ["closed", _t("Closed")],
        ];
    }

    get filters() {
        const s = this.state;
        return {
            project_ids: s.project ? [Number(s.project)] : [],
            partner_ids: s.partner ? [Number(s.partner)] : [],
            status: s.status || false,
            date_from: s.date_from || false,
            date_to: s.date_to || false,
        };
    }

    async load() {
        this.state.loading = true;
        try {
            this.state.data = await this.keepLast.add(
                this.orm.call(MODEL, "run", [this.state.kind, this.filters])
            );
        } finally {
            this.state.loading = false;
        }
    }

    onFilter(name, ev) {
        this.state[name] = ev.target.value;
        this.load();
    }

    same(id, chosen) {
        return id === Number(chosen);
    }

    numeric(column) {
        return NUMERIC.includes(column.type);
    }

    money(row) {
        return this.state.data.currencies[row.currency] || { digits: 2, name: "" };
    }

    get manyCurrencies() {
        return Object.keys(this.state.data.currencies).length > 0;
    }

    show(value, type, digits = 2) {
        if (value === null || value === false || value === undefined) {
            return "";
        }
        if (type === "money" || type === "qty") {
            return formatFloat(value, { digits: [16, type === "money" ? digits : 2] });
        }
        if (type === "percent") {
            return `${formatFloat(value, { digits: [16, 1] })}%`;
        }
        if (type === "date") {
            return formatDate(deserializeDate(value));
        }
        return value;
    }

    open(target) {
        if (target) {
            this.action.doAction(
                target.model === "project.project"
                    ? "ncollection_construction.action_project"
                    : { type: "ir.actions.act_window", res_model: target.model, views: [[false, "form"]] },
                { props: { resId: target.id }, viewType: "form" }
            );
        }
    }

    download(format) {
        const filters = encodeURIComponent(JSON.stringify(this.filters));
        this.action.doAction({
            type: "ir.actions.act_url",
            url: `/ncollection/construction/report/${this.state.kind}/${format}?filters=${filters}`,
            target: "download",
        });
    }
}

registry.category("actions").add("ncollection_construction.report", ConstructionReport);
