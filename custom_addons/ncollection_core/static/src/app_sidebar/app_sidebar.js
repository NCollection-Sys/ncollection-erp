/** @odoo-module **/
// Persistent application sidebar (desktop / tablet). The apps are Odoo's own menu service apps, which the server
// already filtered for this user (ir.ui.menu groups): nothing here decides visibility. Navigation goes through
// menuService.selectMenu (client-side, no page reload). The expanded / collapsed choice is a per-user, per-database
// browser preference (no server state, never shared between users). The page margin follows the bar through CSS
// :has(), so no class is left behind when the bar is not rendered (phones, fullscreen).
import { Component, onMounted, onWillDestroy, useExternalListener, useRef, useState } from "@odoo/owl";
import { patch } from "@web/core/utils/patch";
import { useService } from "@web/core/utils/hooks";
import { session } from "@web/session";
import { user } from "@web/core/user";
import { browser } from "@web/core/browser/browser";
import { localization } from "@web/core/l10n/localization";
import { WebClient } from "@web/webclient/webclient";
import { _t } from "@web/core/l10n/translation";
import { SettingsPage } from "@web/webclient/settings_form_view/settings/settings_page";
import { iconOfMenu, iconOfSettings } from "../home/home_looks";


export const DEFAULT_ICON = "/web/static/img/default_icon_app.png";

export function sidebarKey() {
    return `nc_app_sidebar:${session.db || ""}:${user.userId}`;
}

export const OVERLAY_WIDTH = 1100;

function isOverlay() {
    return browser.innerWidth <= OVERLAY_WIDTH;
}

// the saved choice wins; with none saved, tablets start collapsed so the content keeps its room
export function readCollapsed() {
    let saved = null;
    try {
        saved = browser.localStorage.getItem(sidebarKey());
    } catch {
        saved = null;
    }
    return saved ? saved === "collapsed" : isOverlay();
}

// the same 3D icon as the tile on Home; an application without one keeps its own icon
export function appIcon(app) {
    const icon = iconOfMenu(app.xmlid);
    if (icon) {
        return { src: icon };
    }
    if (app.webIconData) {
        return { src: app.webIconData };
    }
    const [iconClass, color, backgroundColor] = (app.webIcon || "").split(",");
    if (iconClass && backgroundColor !== undefined) {
        return { glyph: { iconClass, style: `color:${color};background-color:${backgroundColor}` } };
    }
    return { src: DEFAULT_ICON };
}

export class NcAppSidebar extends Component {
    static template = "ncollection_core.AppSidebar";
    static props = {};

    setup() {
        this.menu = useService("menu");
        this.root = useRef("root");
        this.toggleRef = useRef("toggle");
        // settings: a Settings page (its own app list on the side) is open; the bar then shows compact, and
        // settingsExpanded is an explicit expand for THIS visit only (never saved, reset when Settings is left)
        this.state = useState({ collapsed: readCollapsed(), current: this.menu.getCurrentApp()?.id || false,
                                settings: false, settingsExpanded: false });
        const onUi = () => {
            const settings = Boolean(document.querySelector(".o_action_manager .o_form_view .settings"));
            if (settings !== this.state.settings) {
                this.state.settings = settings;
                this.state.settingsExpanded = false;
            }
        };
        this.env.bus.addEventListener("ACTION_MANAGER:UI-UPDATED", onUi);
        onMounted(onUi);
        // Directive five, R02 - ROOT CAUSE of the bar covering Home: it was pinned at a fixed navbar height from the
        // top of the WINDOW, but anything above the navbar (the Platform Admin strip after Enter Company, a browser
        // zoom that changes the navbar's height, a wrapped navbar) moves the navbar down. The bar now starts at the
        // navbar's real bottom edge, re-measured whenever the navbar or the window changes size.
        // (its frame, .o_navbar: the floating look of the bar keeps some air under it.)
        const place = () => {
            const navbar = document.querySelector(".o_navbar");
            if (this.root.el && navbar) {
                const bottom = Math.max(0, Math.round(navbar.getBoundingClientRect().bottom));
                this.root.el.style.setProperty("--nc-sb-top", `${bottom}px`);   // on the bar: wins over defaults
            }
        };
        let observer = null;
        onMounted(() => {
            place();
            const navbar = document.querySelector(".o_navbar");
            if (navbar && window.ResizeObserver) {
                observer = new ResizeObserver(place);
                observer.observe(navbar);
                observer.observe(document.body);
            }
        });
        useExternalListener(window, "resize", place);
        onWillDestroy(() => {
            observer?.disconnect();
        });
        onWillDestroy(() => this.env.bus.removeEventListener("ACTION_MANAGER:UI-UPDATED", onUi));
        const onApp = () => {
            this.state.current = this.menu.getCurrentApp()?.id || false;
        };
        this.env.bus.addEventListener("MENUS:APP-CHANGED", onApp);
        onWillDestroy(() => this.env.bus.removeEventListener("MENUS:APP-CHANGED", onApp));
        // a tablet overlay closes on Escape and on a click outside it
        useExternalListener(window, "keydown", (ev) => {
            if (ev.key === "Escape" && this.overlaid) {
                this.close();
                this.toggleRef.el?.focus();
            }
        });
        // the tap that closes the overlay only closes it: it never also activates what lay under the shadow
        useExternalListener(window, "pointerdown", (ev) => {
            this.swallowClick = false;               // a press that produced no click never eats a later one
            if (this.overlaid && this.root.el && !this.root.el.contains(ev.target)) {
                ev.preventDefault();
                ev.stopPropagation();
                this.swallowClick = ev.button === 0;
                this.close();
            }
        }, { capture: true });
        useExternalListener(window, "click", (ev) => {
            if (this.swallowClick) {
                this.swallowClick = false;
                ev.preventDefault();
                ev.stopPropagation();
            }
        }, { capture: true });
        for (const type of ["pointercancel", "contextmenu"]) {
            useExternalListener(window, type, () => {
                this.swallowClick = false;
            }, { capture: true });
        }
        // keyboard: focus leaving the open overlay (Tab) closes it, so nothing covered can be operated unseen
        useExternalListener(window, "focusin", (ev) => {
            if (this.overlaid && this.root.el && !this.root.el.contains(ev.target)) {
                this.close();
            }
        });
    }

    // what the bar shows: the saved preference, except on a Settings page (compact unless expanded there)
    get collapsed() {
        return this.state.settings ? !this.state.settingsExpanded : this.state.collapsed;
    }

    get overlaid() {
        return !this.collapsed && isOverlay();
    }

    get rtl() {
        return localization.direction === "rtl";
    }

    // the chevron points where the bar will move (Odoo mirrors directional icons in RTL itself)
    get chevron() {
        return this.collapsed ? "fa-angle-double-right" : "fa-angle-double-left";
    }

    get tooltipPosition() {
        return this.rtl ? "left" : "right";
    }

    get apps() {
        return this.menu.getApps().map((app) => ({ id: app.id, name: app.name, xmlid: app.xmlid, app, ...appIcon(app) }));
    }

    href(app) {
        return `/odoo/${app.actionPath || "action-" + app.actionID}`;
    }

    get toggleLabel() {
        return this.collapsed ? _t("Expand menu") : _t("Collapse menu");
    }

    close() {
        if (this.state.settings) {
            this.state.settingsExpanded = false;
            return;
        }
        this.state.collapsed = true; // not saved: closing a tablet overlay is not a preference
    }

    toggle() {
        if (this.state.settings) {
            this.state.settingsExpanded = !this.state.settingsExpanded; // this visit only, never saved
            return;
        }
        this.state.collapsed = !this.state.collapsed;
        try {
            browser.localStorage.setItem(sidebarKey(), this.state.collapsed ? "collapsed" : "expanded");
        } catch {
            // private window / blocked storage: the choice lasts for this page only
        }
    }

    open(ev, item) {
        if (ev.ctrlKey || ev.metaKey || ev.shiftKey || ev.button === 1) {
            return; // the browser opens the link in a new tab
        }
        ev.preventDefault();
        this.menu.selectMenu(item.app);
        if (this.overlaid) {
            this.close();
        }
    }
}

WebClient.components = { ...WebClient.components, NcAppSidebar };
// the list of applications beside the Settings page uses the same icons
patch(SettingsPage.prototype, {
    ncIconStyle(module) {
        return `background: url("${iconOfSettings(module.key) || module.imgurl}") no-repeat center; background-size: contain;`;
    },
});
patch(WebClient.prototype, {
    setup() {
        super.setup(...arguments);
        this.ncUi = useState(useService("ui"));
    },
});
