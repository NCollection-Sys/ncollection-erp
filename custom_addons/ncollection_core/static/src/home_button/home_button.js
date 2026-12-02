/** @odoo-module **/
// Requirement 02B (after cc4d89f0): on desktop the top grid icon opens the global Home directly. The persistent
// application sidebar is the one application navigator, so the legacy apps dropdown is gone. Phones keep Odoo's own
// drawer: the sidebar is hidden there, and the drawer is the only way to reach an app.
import { NavBar } from "@web/webclient/navbar/navbar";
import { patch } from "@web/core/utils/patch";

export const NC_HOME_ACTION = "ncollection_core.action_ncollection_home";

patch(NavBar.prototype, {
    async ncOpenHome(ev) {
        if (ev && (ev.ctrlKey || ev.metaKey || ev.button === 1)) {
            return; // let the browser open the link in a new tab
        }
        ev?.preventDefault();
        try {
            await this.env.services.action.doAction(NC_HOME_ACTION, { clearBreadcrumbs: true });
        } catch {
            window.location.assign("/odoo");
        }
    },
});
