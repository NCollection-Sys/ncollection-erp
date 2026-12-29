/** @odoo-module **/
/*
 * How an application LOOKS: its icon (Home, the side menu, the phone's menu and the Settings list) and its category. Presentation only.
 *
 * This is NOT a list of applications: which tiles exist is decided by the server (`ir.ui.menu.nc_tenant_apps`) and
 * nothing here can add or remove one. A module that is not named below still gets its tile, in the "Productivity"
 * colours, with its own icon.
 */
import { markup } from "@odoo/owl";
import { cookie } from "@web/core/browser/cookie";
import { _t } from "@web/core/l10n/translation";
import { ICON_FAMILY } from "./icon_family";

const ICONS = "/ncollection_core/static/src/home/icons/";

// The drawing as a file. "#dark" switches the file to its lighter blues (see the style inside each .svg).
function iconUrl(name) {
    return `${ICONS}${name}.svg${cookie.get("color_scheme") === "dark" ? "#dark" : ""}`;
}

let drawn = 0;
/** The same drawing as markup, so its moving part can follow the pointer. Clip ids are unique per drawing on the page. */
export function iconMarkup(name) {
    const id = `nci${++drawn}_`;
    return `<svg viewBox="0 0 48 48" aria-hidden="true" focusable="false">${ICON_FAMILY[name].replaceAll("@", id)}</svg>`;
}

// Display order of the filter buttons. `icon` is Font Awesome, which the web client already ships.
export const CATEGORIES = [
    { id: "fin", icon: "fa-calculator", label: _t("Finance") },
    { id: "sal", icon: "fa-line-chart", label: _t("Sales") },
    { id: "web", icon: "fa-globe", label: _t("Websites") },
    { id: "ops", icon: "fa-cubes", label: _t("Supply Chain") },
    { id: "hr", icon: "fa-users", label: _t("Human Resources") },
    { id: "mkt", icon: "fa-bullhorn", label: _t("Marketing") },
    { id: "srv", icon: "fa-briefcase", label: _t("Services") },
    { id: "pro", icon: "fa-bolt", label: _t("Productivity") },
];

// module of the application's root menu -> [category, icon file]
const LOOKS = {
    account: ["fin", "accounting"],
    account_asset_management: ["fin", "assets"],
    hr_expense: ["fin", "expenses"],
    ncollection_account_reports: ["fin", "reports"],
    ncollection_account_dashboard: ["fin", "departments"],
    contacts: ["sal", "contacts"],
    crm: ["sal", "crm"],
    loyalty: ["sal", "loyalty"],
    point_of_sale: ["sal", "pos"],
    sale: ["sal", "sales"],
    sale_management: ["sal", "sales"],
    im_livechat: ["web", "livechat"],
    website: ["web", "website"],
    website_sale: ["web", "shop"],
    website_blog: ["web", "blog"],
    website_slides: ["web", "elearn"],
    maintenance: ["ops", "maint"],
    mrp: ["ops", "mrp"],
    ncollection_stock_barcode: ["ops", "barcode"],
    purchase: ["ops", "purchase"],
    stock: ["ops", "inventory"],
    stock_delivery: ["ops", "delivery"],
    fleet: ["hr", "fleet"],
    hr: ["hr", "employees"],
    hr_attendance: ["hr", "attendance"],
    hr_holidays: ["hr", "timeoff"],
    hr_recruitment: ["hr", "recruit"],
    payroll: ["hr", "payroll"],
    event: ["mkt", "events"],
    mass_mailing: ["mkt", "email"],
    mass_mailing_sms: ["mkt", "sms"],
    survey: ["mkt", "surveys"],
    utm: ["mkt", "links"],
    ncollection_whatsapp: ["mkt", "whatsapp"],
    helpdesk_mgmt: ["srv", "helpdesk"],
    hr_timesheet: ["srv", "timesheet"],
    ncollection_construction: ["srv", "construction"],
    project: ["srv", "project"],
    calendar: ["pro", "calendar"],
    mail: ["pro", "discuss"],
    ncollection_ai: ["pro", "ai"],
    ncollection_approvals: ["pro", "approvals"],
    ncollection_audit: ["pro", "auditlog"],
    ncollection_core: ["pro", "summary"],
    ncollection_reseller: ["pro", "reseller"],
    ncollection_subscription: ["pro", "management"],
    project_todo: ["pro", "todo"],
    queue_job: ["pro", "jobqueue"],
    spreadsheet_dashboard: ["pro", "dashboards"],
};
// a module with more than one application
const LOOKS_BY_MENU = {
    "base.menu_administration": ["pro", "settings"],
    "base.menu_management": ["pro", "apps"],
    "ncollection_core.menu_ncollection_home_root": ["pro", "home"],
    "ncollection_core.menu_workspace_settings_root": ["pro", "settings"],
};

// sections of the Settings page that are not named after the application's module
const SETTINGS_SECTIONS = {
    general_settings: "settings",
    nc_general_settings: "settings",
    ncollection_saas: "management",
};

/** The icon of a root menu, or "" when the application has none (the caller keeps the module's own icon). */
export function iconOfMenu(xmlid) {
    const look = LOOKS_BY_MENU[xmlid] || LOOKS[(xmlid || "").split(".")[0]];
    return look ? iconUrl(look[1]) : "";
}

/** The icon of a section of the Settings page (its key is the module's name), or "". */
export function iconOfSettings(key) {
    const icon = SETTINGS_SECTIONS[key] || LOOKS[key]?.[1];
    return icon ? iconUrl(icon) : "";
}

export function lookOf(app) {
    const xmlid = app.xmlid || "";
    const look = LOOKS_BY_MENU[xmlid] || LOOKS[xmlid.split(".")[0]];
    if (look) {
        return { category: look[0], src: iconUrl(look[1]), svg: markup(iconMarkup(look[1])) };
    }
    // The module's own icon, base64 from web_icon_data; without one the template shows a lettermark.
    return { category: "pro", src: app.web_icon_data ? `data:image/png;base64,${app.web_icon_data}` : "" };
}
