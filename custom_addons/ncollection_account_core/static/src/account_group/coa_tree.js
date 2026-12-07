/** @odoo-module **/
// R01: the Chart of Accounts as a hierarchy (Financial Appearance > Chart of Accounts Display Mode = Hierarchical).
// Presentation only: the tree is read from account.account.nc_coa_tree (as the user); every action opens Odoo's own
// forms or calls nc_move_to_group, which writes nothing but the account's group.
import { Component, onWillStart, useState } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { useService } from "@web/core/utils/hooks";
import { SelectCreateDialog } from "@web/views/view_dialogs/select_create_dialog";

function norm(text) {
    return (text || "").toString().toLocaleLowerCase().normalize("NFKC").trim();
}

export class NcCoaTree extends Component {
    static template = "ncollection_account_core.NcCoaTree";
    static props = { reloadList: { type: Function, optional: true } };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.dialog = useService("dialog");
        this.state = useState({ roots: [], total: 0, company: "", open: {}, query: "", loading: true });
        onWillStart(() => this.load());
    }

    async load() {
        this.state.loading = true;
        const data = await this.orm.call("account.account", "nc_coa_tree", []);
        this.state.roots = data.roots;
        this.state.total = data.total;
        this.state.company = data.company;
        if (!Object.keys(this.state.open).length) {
            for (const root of data.roots) {
                this.state.open[root.key] = true;          // categories open, groups closed
            }
        }
        this.state.loading = false;
    }

    // ------------------------------------------------------------------ visible rows
    matches(node, q) {
        return norm(node.label).includes(q) || norm(node.code).includes(q) ||
            (node.kind === "account" && norm(`${node.code} ${node.label}`).includes(q));
    }

    visibility(q) {
        // with a search: a node is shown when it matches, when a descendant matches (then it is opened, so the match
        // is seen in its hierarchy) or when a GROUP above it matches (then its whole content is shown)
        const show = new Set();
        const force = new Set();
        const visit = (node, underMatch) => {
            const self = this.matches(node, q);
            let below = false;
            for (const child of node.children) {
                below = visit(child, underMatch || (self && node.kind !== "account")) || below;
            }
            if (self || below || underMatch) {
                show.add(node.key);
            }
            if (below || (self && node.kind !== "account")) {
                force.add(node.key);
            }
            return self || below;
        };
        for (const root of this.state.roots) {
            visit(root, false);
        }
        return { show, force };
    }

    get rows() {
        const q = norm(this.state.query);
        const vis = q ? this.visibility(q) : null;
        const rows = [];
        const walk = (nodes, depth) => {
            for (const node of nodes) {
                if (vis && !vis.show.has(node.key)) {
                    continue;
                }
                const isOpen = Boolean(this.state.open[node.key] || (vis && vis.force.has(node.key)));
                rows.push({ node, depth, isOpen });
                if (node.kind !== "account" && isOpen) {
                    walk(node.children, depth + 1);
                }
            }
        };
        walk(this.state.roots, 0);
        return rows;
    }

    // ------------------------------------------------------------------ interaction
    toggle(node) {
        this.state.open[node.key] = !this.state.open[node.key];
    }

    setAll(value) {
        const walk = (nodes) => {
            for (const node of nodes) {
                if (node.kind !== "account") {
                    this.state.open[node.key] = value;
                    walk(node.children);
                }
            }
        };
        walk(this.state.roots);
        if (!value) {
            for (const root of this.state.roots) {
                this.state.open[root.key] = true;
            }
        }
    }

    async openRecord(node) {
        await this.action.doAction({
            type: "ir.actions.act_window", res_model: node.model, res_id: node.res_id,
            views: [[false, "form"]], target: "current",
        });
    }

    async newAccount(node) {
        const context = node.model === "ncollection.account.group" ? { default_nc_group_id: node.res_id } : {};
        await this.action.doAction({
            type: "ir.actions.act_window", res_model: "account.account", views: [[false, "form"]],
            target: "current", context,
        });
    }

    async newGroup(node) {
        const context = node.model === "ncollection.account.group" ? { default_parent_id: node.res_id } : {};
        await this.action.doAction({
            type: "ir.actions.act_window", res_model: "ncollection.account.group", views: [[false, "form"]],
            target: "current", context,
        });
    }

    moveAccount(node) {
        this.dialog.add(SelectCreateDialog, {
            title: _t("Move %s to the account group", `${node.code} ${node.label}`),
            resModel: "ncollection.account.group",
            noCreate: true,
            multiSelect: false,
            onSelected: async (ids) => {
                await this.orm.call("account.account", "nc_move_to_group", [[node.res_id], ids[0]]);
                await this.load();
            },
        });
    }

    async removeFromGroup(node) {
        await this.orm.call("account.account", "nc_move_to_group", [[node.res_id], false]);
        await this.load();
    }

    kindLabel(node) {
        return node.kind === "native_group" ? _t("Account group (code range)") : "";
    }
}
