/** @odoo-module **/
// Payroll dashboard. Everything shown comes from hr.payslip.nc_payroll_dashboard (scoped on the server); each tile
// and warning opens exactly the records it counted.
import { Component, onMounted, onWillStart, useRef, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { deserializeDate } from "@web/core/l10n/dates";
import { _t } from "@web/core/l10n/translation";
import { standardActionServiceProps } from "@web/webclient/actions/action_service";

export class NcPayrollDashboard extends Component {
    static template = "ncollection_payroll.Dashboard";
    static props = { ...standardActionServiceProps };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.state = useState({ data: null, busy: false });
        this.strip = useRef("days");
        onWillStart(() => this.load());
        // on a phone the month is wider than the screen: start at today
        onMounted(() => this.strip.el?.querySelector(".today")?.scrollIntoView({ inline: "center", block: "nearest" }));
    }

    async load() {
        this.state.busy = true;
        try {
            this.state.data = await this.orm.call("hr.payslip", "nc_payroll_dashboard", []);
        } finally {
            this.state.busy = false;
        }
    }

    open(target) {
        if (target.target === "new") {
            // the payroll settings screen: a dialog; the figures are read again once it is closed
            this.action.doAction(
                { type: "ir.actions.act_window", name: target.name, res_model: target.res_model,
                    views: [[false, "form"]], target: "new", context: { dialog_size: "extra-large" } },
                { onClose: () => this.load() }
            );
            return;
        }
        this.action.doAction({
            type: "ir.actions.act_window", name: target.name, res_model: target.res_model, domain: target.domain,
            views: [[false, "list"], [false, "form"]], target: "current",
        });
    }

    newRun() {
        this.action.doAction({
            type: "ir.actions.act_window", res_model: "hr.payslip.run", views: [[false, "form"]], target: "current",
        });
    }

    /** The days of this month as a strip: past, today, the closing day. */
    get days() {
        const period = this.state.data.period;
        const first = deserializeDate(period.month);
        const today = luxon.DateTime.local().day;
        const closing = period.closing ? deserializeDate(period.closing).day : 0;
        return Array.from({ length: first.daysInMonth }, (_, i) => ({
            day: i + 1, past: i + 1 < today, today: i + 1 === today, closing: i + 1 === closing,
        }));
    }

    get closingText() {
        const { closing, days_left } = this.state.data.period;
        if (!closing) {
            return "";
        }
        if (days_left === 0) {
            return _t("The payroll closes today.");
        }
        return days_left > 0
            ? _t("%s days left until the closing day.", days_left)
            : _t("The closing day passed %s days ago.", -days_left);
    }

    openRun(id) {
        this.action.doAction({
            type: "ir.actions.act_window", res_model: "hr.payslip.run", res_id: id, views: [[false, "form"]],
            target: "current",
        });
    }

    icon(key) {
        return { employees: "fa-users", open: "fa-file-text-o", to_pay: "fa-money", loans: "fa-credit-card",
            adjustments: "fa-gift" }[key] || "fa-circle-o";
    }

    month(value) {
        return deserializeDate(value).toFormat("LLL yyyy");
    }

    day(value) {
        return deserializeDate(value).toFormat("d LLL");
    }
}

registry.category("actions").add("ncollection_payroll_dashboard", NcPayrollDashboard);
