/** @odoo-module **/
// The first screen of Construction. The server decides what is counted (ncollection.construction.dashboard); this file
// shows it, and opens the list behind each figure.
import { Component, onWillStart, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { Layout } from "@web/search/layout";
import { useService } from "@web/core/utils/hooks";
import { useSetupAction } from "@web/search/action_hook";
import { KeepLast } from "@web/core/utils/concurrency";
import { standardActionServiceProps } from "@web/webclient/actions/action_service";
import { formatFloat } from "@web/core/utils/numbers";

const CONTRACT = "ncollection.construction.contract";

export class ConstructionDashboard extends Component {
    static template = "ncollection_construction.Dashboard";
    static components = { Layout };
    static props = { ...standardActionServiceProps };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.keepLast = new KeepLast();
        this.state = useState({
            data: null, loading: true, project: 0, contract: 0, side: "",
            ...((this.props.state && this.props.state.filters) || {}),
        });
        useSetupAction({ getLocalState: () => ({ filters: this.filters }) });
        onWillStart(() => this.load());
    }

    get filters() {
        const { project, contract, side } = this.state;
        return { project: Number(project), contract: Number(contract), side };
    }

    async load() {
        this.state.loading = true;
        try {
            this.state.data = await this.keepLast.add(
                this.orm.call("ncollection.construction.dashboard", "data", [this.filters])
            );
        } finally {
            this.state.loading = false;
        }
    }

    onFilter(name, ev) {
        this.state[name] = ev.target.value;
        if (name !== "contract") {
            this.state.contract = 0;
        }
        this.load();
    }

    same(id, chosen) {
        return id === Number(chosen);
    }

    money(value, digits) {
        return formatFloat(value, { digits: [16, digits] });
    }

    percent(value) {
        return `${formatFloat(value, { digits: [16, 1] })}%`;
    }

    width(value) {
        return `width: ${Math.min(Math.max(value, 0), 100)}%`;
    }

    openContract(id) {
        this.action.doAction({ type: "ir.actions.act_window", res_model: CONTRACT, res_id: id, views: [[false, "form"]] });
    }

    openQueue(queue) {
        this.action.doAction({
            type: "ir.actions.act_window", name: queue.label, res_model: queue.model, domain: queue.domain,
            views: [[false, "list"], [false, "form"]],
        });
    }

    openContracts() {
        this.action.doAction({
            type: "ir.actions.act_window", name: this.props.action.name, res_model: CONTRACT,
            domain: [["state", "=", "approved"]], views: [[false, "list"], [false, "form"]],
        });
    }

    create(offer) {
        const context = { ...offer.context };
        if (Number(this.state.contract) && offer.model !== CONTRACT) {
            context.default_contract_id = Number(this.state.contract);
        }
        if (Number(this.state.project) && offer.model === CONTRACT) {
            context.default_project_id = Number(this.state.project);
        }
        this.action.doAction({
            type: "ir.actions.act_window", name: offer.label, res_model: offer.model, context,
            views: [[false, "form"]],
        });
    }
}

registry.category("actions").add("ncollection_construction.dashboard", ConstructionDashboard);
