/** @odoo-module **/
import { Component, onMounted, onWillUnmount } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { session } from "@web/session";
import { user } from "@web/core/user";

/**
 * A strip across every screen while a Platform Administrator is inside a tenant:
 * which company is active, who is administering it, and the way back to the platform.
 * Rendered only when the SERVER says the session is a platform proxy (session_info.nc_platform_mode); it is
 * a reminder, never a control the server relies on.
 */
export class NcPlatformModeBar extends Component {
    static template = "ncollection_core.PlatformModeBar";
    static props = ["*"];

    setup() {
        this.mode = session.nc_platform_mode || null;
        // Directive five, R02: inside a tenant the strip shows the TENANT's own logo (its current company), never the
        // product's - the product identity belongs to the platform's own screens.
        const company = user.activeCompany?.id;
        this.adminLogo = company ? `/web/image/res.company/${company}/logo` : "";
        onMounted(() => document.body.classList.add("nc-platform-mode"));
        onWillUnmount(() => document.body.classList.remove("nc-platform-mode"));
    }
}

if (session.nc_platform_mode) {
    registry.category("main_components").add("ncollection_core.PlatformModeBar", {
        Component: NcPlatformModeBar,
    });
}
