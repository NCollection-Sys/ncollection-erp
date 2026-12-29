#!/usr/bin/env node
/**
 * Every module's static/description/icon.png (Apps list, Settings, web_icon), drawn from the ONE icon family the Home page
 * uses: custom_addons/ncollection_core/static/src/home/icons/<name>.svg. Change a drawing there, run this again.
 *
 *   node scripts/dev/gen_app_icons.cjs            (Playwright from e2e/ draws them; NC_PLAYWRIGHT names another copy,
 *                                                  NC_BROWSER an installed browser such as chrome or msedge)
 */
const fs = require("fs");
const path = require("path");
const root = path.resolve(__dirname, "../..");
const { chromium } = require(process.env.NC_PLAYWRIGHT || path.join(root, "e2e/node_modules/playwright"));

const ICONS = {
    ncollection_account_analytics: "reports", ncollection_account_assets: "assets", ncollection_account_audit: "auditlog",
    ncollection_account_budget: "reports", ncollection_account_closing: "accounting", ncollection_account_core: "accounting",
    ncollection_account_dashboard: "dashboards", ncollection_account_invoice_layout: "invoicing",
    ncollection_account_localization_uae: "accounting", ncollection_account_reports: "reports",
    ncollection_account_reports_oca: "reports", ncollection_ai: "automation", ncollection_api: "links",
    ncollection_approvals: "approvals", ncollection_audit: "auditlog", ncollection_auth: "sign",
    ncollection_bank_reconciliation: "accounting", ncollection_bank_reconciliation_sale: "accounting",
    ncollection_billing: "subs", ncollection_cheque_print: "sign", ncollection_construction: "construction",
    ncollection_contacts: "contacts", ncollection_contacts_product: "contacts", ncollection_core: "settings",
    ncollection_dashboard_export: "dashboards", ncollection_data_import: "docs", ncollection_demo_freshorigin: "shop",
    ncollection_helpdesk: "helpdesk", ncollection_invoice_stock: "inventory", ncollection_journal_operations: "accounting",
    ncollection_mail_workspace: "email", ncollection_mass_mailing: "email", ncollection_mass_mailing_product: "email",
    ncollection_mis_templates: "reports", ncollection_payroll: "payroll", ncollection_payroll_egypt: "payroll",
    ncollection_payroll_uae: "payroll", ncollection_project: "project", ncollection_purchase_charges: "purchase",
    ncollection_purchase_documents: "purchase", ncollection_reseller: "reseller", ncollection_saas: "management",
    ncollection_sale_attachments: "sales", ncollection_sale_charges: "sales", ncollection_sale_documents: "sales",
    ncollection_stock_barcode: "barcode", ncollection_subscription: "subs", ncollection_uae_einvoicing: "einvoice",
    ncollection_uae_einvoicing_acube: "einvoice", ncollection_uae_einvoicing_docflow: "einvoice",
    ncollection_whatsapp: "whatsapp",
};
const EXTRA = [
    ["ncollection_core", "icon_summary.png", "summary"], ["ncollection_core", "icon_workspace.png", "settings"],
    ["ncollection_subscription", "icon_business.png", "management"],
];

(async () => {
    const addons = path.join(root, "custom_addons");
    const files = [...Object.entries(ICONS).map(([module, icon]) => [module, "icon.png", icon]), ...EXTRA];
    const known = new Set([...Object.keys(ICONS), "ncollection_branding"]);     // branding ships the product's own mark
    const forgotten = fs.readdirSync(addons).filter((m) => m.startsWith("ncollection_") && !known.has(m));
    if (forgotten.length) {
        throw new Error(`no icon chosen for: ${forgotten.join(", ")}`);
    }
    const browser = await chromium.launch(process.env.NC_BROWSER ? { channel: process.env.NC_BROWSER } : {});
    const page = await browser.newPage({ viewport: { width: 128, height: 128 } });
    for (const [module, file, icon] of files) {
        const svg = fs.readFileSync(path.join(addons, "ncollection_core/static/src/home/icons", `${icon}.svg`), "utf8");
        await page.setContent(`<style>body{margin:0;background:transparent}svg{display:block;width:128px;height:128px}</style>${svg}`);
        const folder = path.join(addons, module, "static/description");
        fs.mkdirSync(folder, { recursive: true });
        await page.screenshot({ path: path.join(folder, file), omitBackground: true });
    }
    await browser.close();
    console.log(`${files.length} icons drawn`);
})();
