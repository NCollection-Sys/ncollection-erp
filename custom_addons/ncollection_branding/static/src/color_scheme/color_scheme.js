/** @odoo-module **/
// The moon / sun beside Activities: light or dark for the person who is signed in. The page is loaded again, because the
// two schemes are two stylesheets (Odoo's web.assets_web and web.assets_web_dark).
import { Component } from "@odoo/owl";
import { browser } from "@web/core/browser/browser";
import { cookie } from "@web/core/browser/cookie";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

export class NcColorSchemeToggle extends Component {
    static template = "ncollection_branding.ColorSchemeToggle";
    static props = {};

    setup() {
        this.orm = useService("orm");
        this.dark = cookie.get("color_scheme") === "dark";
    }

    get label() {
        return this.dark ? _t("Light mode") : _t("Dark mode");
    }

    async toggle() {
        const scheme = this.dark ? "light" : "dark";
        await this.orm.call("res.users", "nc_set_color_scheme", [scheme]);
        cookie.set("color_scheme", scheme);
        browser.location.reload();
    }
}

// Activities is 20 (mail); the bar is drawn from the highest number to the lowest, so 19 stands right after it.
registry.category("systray").add("ncollection_branding.color_scheme", { Component: NcColorSchemeToggle }, { sequence: 19 });
