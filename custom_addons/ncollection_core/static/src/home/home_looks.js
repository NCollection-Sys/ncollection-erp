/** @odoo-module **/
/*
 * How an application tile LOOKS on Home: its 3D icon and its category. Presentation only.
 *
 * This is NOT a list of applications: which tiles exist is decided by the server (`ir.ui.menu.nc_tenant_apps`) and
 * nothing here can add or remove one. A module that is not named below still gets its tile, in the "Productivity"
 * colours, with its own icon.
 */
import { _t } from "@web/core/l10n/translation";

const ICONS = "/ncollection_core/static/src/home/icons/";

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
    helpdesk_mgmt: ["srv", "helpdesk"],
    hr_timesheet: ["srv", "timesheet"],
    ncollection_construction: ["srv", "construction"],
    project: ["srv", "project"],
    calendar: ["pro", "calendar"],
    mail: ["pro", "discuss"],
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
    "ncollection_core.menu_workspace_settings_root": ["pro", "settings"],
};

export function lookOf(app) {
    const xmlid = app.xmlid || "";
    const look = LOOKS_BY_MENU[xmlid] || LOOKS[xmlid.split(".")[0]];
    if (look) {
        return { category: look[0], src: `${ICONS}${look[1]}.webp` };
    }
    // The module's own icon, base64 from web_icon_data; without one the template shows a lettermark.
    return { category: "pro", src: app.web_icon_data ? `data:image/png;base64,${app.web_icon_data}` : "" };
}
