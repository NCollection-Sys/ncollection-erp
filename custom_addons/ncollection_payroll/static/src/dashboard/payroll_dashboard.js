/** @odoo-module **/
// Payroll dashboard. Everything shown comes from hr.payslip.nc_payroll_dashboard (scoped on the server); each tile
// and warning opens exactly the records it counted.
import { Component, onWillStart, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { deserializeDate } from "@web/core/l10n/dates";
import { standardActionServiceProps } from "@web/webclient/actions/action_service";

export class NcPayrollDashboard extends Component {
    static template = "ncollection_payroll.Dashboard";
    static props = { ...standardActionServiceProps };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.state = useState({ data: null, busy: false });
        onWillStart(() => this.load());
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
                    views: [[false, "form"]], target: "new" },
                { onClose: () => this.load() }
            );
            return;
        }
        this.action.doAction({
            type: "ir.actions.act_window", name: target.name, res_model: target.res_model, domain: target.domain,
            views: [[false, "list"], [false, "form"]], target: "current",
        });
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
