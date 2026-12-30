/** @odoo-module **/
// The moon / sun beside Activities: light or dark for the person who is signed in. The two schemes are two stylesheets
// (Odoo's web.assets_web and web.assets_web_dark). The other one is brought in the background and only its `media`
// changes on the click, so the page stays as it is: no reload, nothing typed is lost.
import { Component, onMounted, useState } from "@odoo/owl";
import { loadBundle } from "@web/core/assets";
import { browser } from "@web/core/browser/browser";
import { cookie } from "@web/core/browser/cookie";
import { router } from "@web/core/browser/router";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useBus, useService } from "@web/core/utils/hooks";

const USED = "nc_color_scheme_used";
const OFF = "not all";
// a stylesheet of the page's look; never the print one
const MAIN = /web\.assets_web(_dark)?\.(rtl\.)?(min\.)?css/;
// pivot and graph views come from a bundle of their own, loaded the first time one is opened
const LAZY = /web\.assets_backend_lazy(_dark)?\.(rtl\.)?(min\.)?css/;
// Drawings whose colours are read once, when their code is loaded or when they are drawn.
const DRAWN = ".o_action_manager canvas, .o_action_manager .ace_editor";
const DRAWN_BY_ODOO = ".o_graph_renderer canvas, .o_dashboard_graph canvas, .o_action_manager .ace_editor";

const loadedAs = cookie.get("color_scheme") === "dark" ? "dark" : "light";
const sheets = {}; // scheme -> Promise<HTMLLinkElement[]>

function links(pattern) {
    return [...document.head.querySelectorAll("link[rel='stylesheet']")].filter((link) =>
        pattern.test(link.getAttribute("href") || "")
    );
}

function isDark(link) {
    return /_dark\./.test(link.getAttribute("href"));
}

function schemeSheets(orm, scheme) {
    if (!sheets[scheme]) {
        sheets[scheme] = bringSheets(orm, scheme).catch((error) => {
            delete sheets[scheme]; // the next click tries again
            throw error;
        });
    }
    return sheets[scheme];
}

async function bringSheets(orm, scheme) {
    const present = links(MAIN).filter((link) => isDark(link) === (scheme === "dark"));
    if (present.length) {
        return present;
    }
    const urls = await orm.silent.call("res.users", "nc_color_scheme_styles", [scheme]);
    let place = links(MAIN).at(-1); // beside the current one: the order of the stylesheets decides
    return Promise.all(
        urls.map((url) => {
            const link = document.createElement("link");
            link.rel = "stylesheet";
            link.media = OFF;
            const loaded = new Promise((resolve, reject) => {
                link.addEventListener("load", () => resolve(link));
                link.addEventListener("error", () => {
                    link.remove();
                    reject(new Error(`The stylesheet ${url} could not be loaded`));
                });
            });
            link.href = url;
            place.after(link);
            place = link;
            return loaded;
        })
    );
}

// the icons of the applications are drawn in both schemes: "#dark" chooses (ncollection_core home_looks.js)
function switchIcons(dark) {
    const wanted = (address) => address.replace(/(\/home\/icons\/[\w-]+\.svg)(#dark)?/g, dark ? "$1#dark" : "$1");
    for (const image of document.querySelectorAll("img[src*='/home/icons/']")) {
        image.setAttribute("src", wanted(image.getAttribute("src")));
    }
    for (const element of document.querySelectorAll("[style*='/home/icons/']")) {
        element.setAttribute("style", wanted(element.getAttribute("style")));
    }
}

// The address of a screen that has just been opened is written a moment later: through the router, or the page would
// come back on the screen before it.
function loadAgain() {
    router.pushState({}, { reload: true });
}

export class NcColorSchemeToggle extends Component {
    static template = "ncollection_branding.ColorSchemeToggle";
    static props = {};

    setup() {
        this.orm = useService("orm");
        this.state = useState({ dark: loadedAs === "dark" });
        onMounted(() => {
            // whoever uses both gets the other one ready while the browser is idle; anybody else when the button is
            // approached, so a workspace that never asks for the dark one does not build it
            if (this.state.dark || browser.localStorage.getItem(USED)) {
                const later = window.requestIdleCallback || ((work) => browser.setTimeout(work, 1500));
                later(() => this.prepare());
            }
        });
        // Odoo's charts keep the colours of the scheme the page was loaded in: the first one opened after a switch
        // loads the page once.
        useBus(this.env.bus, "ACTION_MANAGER:UI-UPDATED", () => {
            if (this.scheme !== loadedAs && document.querySelector(DRAWN_BY_ODOO)) {
                loadAgain();
            }
        });
    }

    get scheme() {
        return this.state.dark ? "dark" : "light";
    }

    get label() {
        return this.state.dark ? _t("Light mode") : _t("Dark mode");
    }

    prepare() {
        return schemeSheets(this.orm, this.state.dark ? "light" : "dark").catch(() => {});
    }

    async toggle() {
        if (this.switching) {
            return;
        }
        this.switching = true;
        try {
            const scheme = this.state.dark ? "light" : "dark";
            const saved = this.orm.silent.call("res.users", "nc_set_color_scheme", [scheme]);
            cookie.set("color_scheme", scheme);
            browser.localStorage.setItem(USED, "1");
            let swapped = true;
            try {
                await this.swap(scheme);
            } catch {
                swapped = false; // the page load below still brings the scheme
            }
            this.state.dark = scheme === "dark";
            if (!swapped || document.querySelector(DRAWN)) {
                await saved;
                loadAgain();
                return;
            }
            await saved;
        } finally {
            this.switching = false;
        }
    }

    async swap(scheme) {
        const dark = scheme === "dark";
        const lazy = links(LAZY);
        await Promise.all([
            schemeSheets(this.orm, scheme),
            lazy.length &&
                loadBundle(dark ? "web.assets_backend_lazy_dark" : "web.assets_backend_lazy", { js: false }),
        ]);
        const root = document.documentElement;
        root.classList.add("nc-scheme-switching"); // no colour fades across the whole page
        for (const link of links(MAIN)) {
            link.media = isDark(link) === dark ? "screen" : OFF;
        }
        for (const link of links(LAZY)) {
            link.media = isDark(link) === dark ? "all" : OFF;
        }
        switchIcons(dark);
        browser.requestAnimationFrame(() =>
            browser.requestAnimationFrame(() => root.classList.remove("nc-scheme-switching"))
        );
    }
}

// Activities is 20 (mail); the bar is drawn from the highest number to the lowest, so 19 stands right after it.
registry.category("systray").add("ncollection_branding.color_scheme", { Component: NcColorSchemeToggle }, { sequence: 19 });
