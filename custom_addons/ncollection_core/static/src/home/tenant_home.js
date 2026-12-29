/** @odoo-module **/
/*
 * Tenant application launcher (#455).
 *
 * The card grid a tenant user lands on. It renders EXACTLY what
 * `ir.ui.menu.nc_tenant_apps()` returns and decides nothing about
 * eligibility itself — that answer comes from Odoo's own
 * `get_user_roots()`, which has already applied the user's group
 * permissions, Ring 1 plan licensing (`allowed_module_names` + its
 * dependency closure) and the owner-only Apps/Settings subtraction.
 *
 * So there is no module list in this file, and there must never be one: a
 * client-side list would be a second source of truth that drifts from the
 * plan, which is the whole failure mode #455 exists to remove. How a tile looks
 * (icon, category colour) comes from home_looks.js, presentation only.
 */
import { Component, onWillStart, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { user } from "@web/core/user";
import { CATEGORIES, lookOf } from "./home_looks";

// Arabic is typed with or without hamza and tashkeel; the search finds both.
function fold(text) {
    return (text || "").toLowerCase().normalize("NFKD").replace(/[\u0300-\u036f\u064b-\u065f\u0670]/g, "")
        .replace(/[\u0622\u0623\u0625]/g, "\u0627").replace(/\u0629/g, "\u0647").replace(/\u0649/g, "\u064a").trim();
}

export class NcTenantHome extends Component {
    static template = "ncollection_core.TenantHome";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        // #459: navigation goes through the MENU service, not a bare doAction,
        // so a card behaves exactly like clicking the app in the sidebar —
        // including setting the current-app highlight. selectMenu() is Odoo's
        // own entry point; nothing here builds a URL.
        this.menu = useService("menu");
        // #457: this used to request a "company" service. There is NO such
        // service in Odoo 19, so it threw "Service company is not available"
        // from setup() — before the first render — and every tenant home load
        // failed. The current company lives on `user.activeCompany`, which is
        // how switch_company_item.js, pivot_renderer.js and graph_model.js all
        // read it in the shipped code. Deliberately NOT wrapped in try/catch:
        // swallowing a missing dependency would hide the next one exactly the
        // same way, and a blank home page is harder to diagnose than a crash.
        // test_tenant_home.py pins both halves of that.
        this.state = useState({ apps: [], loaded: false, category: "all", color: "", query: "" });

        onWillStart(async () => {
            const [apps, color] = await Promise.all([
                this.orm.call("ir.ui.menu", "nc_tenant_apps", []),
                this.orm.call("ir.ui.menu", "nc_home_color", [user.activeCompany?.id || false]),
            ]);
            this.state.apps = apps.map((app) => ({ ...app, look: lookOf(app) }));
            this.state.color = color;
            this.state.loaded = true;
        });
    }

    get workspaceName() {
        return user.activeCompany?.name || "";
    }

    get userName() {
        return user.name || "";
    }

    // Only the categories this user has an application in; one category alone needs no filter.
    get categories() {
        const present = new Set(this.state.apps.map((app) => app.look.category));
        return present.size > 1 ? CATEGORIES.filter((category) => present.has(category.id)) : [];
    }

    get visibleApps() {
        const { apps, category, query } = this.state;
        const words = fold(query);
        return apps.filter((app) => (category === "all" || app.look.category === category) && fold(app.name).includes(words));
    }

    // Enter opens the first application found.
    onSearchKeydown(ev) {
        if (ev.key === "Enter" && this.state.query.trim() && this.visibleApps.length) {
            this.openApp(this.visibleApps[0]);
        } else if (ev.key === "Escape") {
            this.state.query = "";
        }
    }

    setCategory(id) {
        this.state.category = id;
    }

    initials(app) {
        return (app.name || "?").trim().charAt(0).toUpperCase();
    }

    async openApp(app) {
        // THE APP ROOT id (#477). Odoo's menu service keys `menusData` by menu
        // id and resolves an app root's action itself (web/models/ir_ui_menu.py
        // `load_web_menus`: "the action of its first child menu that is
        // associated with an action (recursively)"), so a root is always both
        // present and openable — which is what makes this behave exactly like
        // clicking the app in the sidebar, current-app highlight included.
        //
        // It used to pass a resolved DESCENDANT id. `selectMenu` does
        // `menusData[id].actionID` with no guard, and a descendant need not be
        // in that map: for Sales the server resolved "Quotation Templates",
        // which is not, so every click threw
        // "Cannot read properties of undefined (reading 'actionID')".
        await this.menu.selectMenu(app.id);
    }
}

registry.category("actions").add("ncollection_core.tenant_home", NcTenantHome);
