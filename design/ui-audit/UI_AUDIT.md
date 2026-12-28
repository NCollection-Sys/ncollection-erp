# UI audit (input for the redesign)

Snapshot of `develop` at `d111140d`, taken 2026-12-29. **Read-only audit: no product code changed, nothing deployed.** This branch only adds this folder and is not meant to be merged.

- Source: a temporary, isolated local copy (own Postgres, crons and mail off) of two local databases. Staging and production were not opened.
- `ncollection_demo` (fictional demo data) is used for every screen; `ncollection` only for the `apps-home-all-*` pictures, because it has more applications (32 of them).
- The company phone / e-mail in the printed invoices are placeholders, and the invoice customer's language was switched to print Arabic. Both only in the temporary copy.
- User: administrator, so more menus show than a normal user has. Desktop 1440x900; mobile is emulated at 390x844 @2x in Edge, not a real phone.

## 1. Screenshots (`screenshots/`)

Names are `<screen>-<desktop|mobile>-<en|ar>.png`.

| Screen | Files | Desktop | Mobile |
|---|---|---|---|
| Apps home | `apps-home-*`; every app: `apps-home-all-full-desktop-*`, `apps-home-all-mobile-*` | yes | yes |
| List view (customer invoices) | `list-invoices-*` | yes | yes (Odoo shows cards) |
| Customer invoice form | `invoice-form-posted-*`, `invoice-form-draft-*`, `invoice-actions-menu-mobile-*` | yes | yes |
| Invoice print | `invoice-print-striped-layout-*` (what this demo company uses), `invoice-print-nc-layout-*` (the NCollection layout); PDF + PNG | A4 | - |
| Settings | `settings-*` | yes | yes |
| Top bar | `top-bar-*`, `top-bar-menu-open-*`, `top-bar-user-menu-*` | yes | `app-menu-*`, `user-menu-*` |
| Dialog / wizard (Credit Note) | `dialog-wizard-*` | yes | yes |
| Company > Appearance | `company-appearance-*`, whole page: `company-appearance-full-desktop-*` | yes | yes |
| Sign-in (extra) | `login-*` | yes | yes |

## 2. Theme sources

Base: Odoo 19 Community backend (Bootstrap 5) with our sheets on top. All paths are under `custom_addons/`.

| What | File |
|---|---|
| Design tokens (`--nc-*`), light | `ncollection_branding/static/src/scss/tokens.scss` |
| Tokens, dark (4 role colours only) | `ncollection_branding/static/src/scss/tokens.dark.scss` |
| Body, links, primary button | `ncollection_branding/static/src/scss/theme_colors.scss` |
| Button ink, "follow the accent" options | `ncollection_branding/static/src/scss/system_colors.scss` |
| Top bar, three looks | `ncollection_branding/static/src/scss/top_bar.scss`, `top_bar.variables.scss` |
| Fonts: `@font-face` / Odoo SCSS variables | `ncollection_branding/static/src/scss/fonts.scss`, `fonts.variables.scss` |
| Shared components (cards, KPI, statements) | `ncollection_branding/static/src/components/components.scss` |
| Sign-in page | `ncollection_branding/static/src/scss/login.scss` |
| Company > Appearance page | `ncollection_branding/static/src/appearance/*`, view `ncollection_core/views/workspace_appearance_views.xml` |
| Company colours written into the page | `ncollection_branding/views/branding_theme_templates.xml`, `models/res_company.py` |
| Apps home | `ncollection_core/static/src/home/tenant_home.{scss,xml,js}` |
| Left sidebar | `ncollection_core/static/src/app_sidebar/app_sidebar.scss` |
| Printed documents | `ncollection_branding/views/report_layout_templates.xml`, `static/src/scss/report_fonts.scss` |
| Bundle order | `ncollection_branding/__manifest__.py` (`assets`) |

### Colours

| Token | Value | | Token | Value |
|---|---|---|---|---|
| `--nc-color-primary` / `--brand` | `#1F5F8F` | | `--nc-status-success` | `#2E7D5B` |
| `--nc-color-primary-strong` | `#184C72` | | `--nc-status-error` | `#B4453C` |
| `--nc-color-secondary` (buttons, links) | `#2D7AB7` | | `--nc-status-warning` | `#B7791F` |
| `--nc-color-neutral` | `#C0C7D1` | | `--nc-status-info` | `#2563C9` |
| `--nc-surface-bg` | `#F7F9FC` | | `--nc-color-customer` / soft | `#2E7D5B` / `#E7F3ED` |
| `--nc-surface-raised` | `#FFFFFF` | | `--nc-color-vendor` / soft | `#8145CD` / `#F1E9FB` |
| `--nc-surface-border` | `#E2E8F0` | | `--nc-chart-1..5` | primary, `#8145CD`, `#CD45A2`, `#FB2B76`, `#13CD3C` |
| `--nc-text` / `--nc-text-muted` | `#0F172A` / `#64748B` | | `--nc-sidebar-bg` (default) | `#12233A` |
| **Odoo `--primary` (not overridden)** | **`#71639E`** | | | |

`--nc-color-primary`, `--nc-color-secondary`, `--nc-sidebar-bg` and `--nc-sidebar-active` come from the company at runtime. A redesign must keep them variable, along with the Appearance options: look navy / white / card, bar height, item shape, open item, menus, page colour.

### Fonts, radius, shadow, spacing

- Screen: `"Plus Jakarta Sans", "Noto Kufi Arabic", ...`, self-hosted woff2 in `ncollection_branding/static/fonts/`. Print: `"NC Document"` (one TTF family holding both).
- Sizes: 11 / 13 / 14 / 18 / 22 / 26 px; weights 400 / 500 / 600 / 700. Base text 14px, line height 21px.
- Radius: `--nc-radius-sm` 6, `-md` 10, `-lg` 16 px. Space: 4 / 8 / 12 / 16 / 20 / 24 / 32 px.
- Shadow: sm `0 1px 2px rgba(15,23,42,.06)`, card `0 1px 3px rgba(15,23,42,.08)`, lg `0 8px 24px rgba(15,23,42,.12)`. Focus ring `0 0 0 3px rgba(31,95,143,.35)`.

### Measured in the browser (desktop, English)

| Element | Result |
|---|---|
| Top bar | 50px high (white look 56, card look 52); navy mixed from `--brand` |
| Sidebar | 224px, collapsed 60px; row 40px, radius 10px; icon 28px |
| Home tile | radius 22px, padding 22/12/20px; icon plate 72px with a 48px picture; label 15px / 800 |
| Home filter pill | 44px high, radius 99px, 14.4px / 600 |
| Primary button | `#2D7AB7`, white, 33px high, radius 4px, padding 5/10px, 14px / 500 |
| Secondary button | `#DEE2E6`, text `#212529`, same size |
| Input | 26px high, no box, bottom line only, radius 0 |
| Form sheet | white, border `#DEE2E6`, radius 4px, padding 16px |
| Table | header `#F8F9FA`, 14px / 500, 40px high; cell padding 8/4.8px; line `#DEE2E6` |
| Active tab | radius 4px top, padding 8/16px |

Full list: `data/computed-styles.json`. Buttons, inputs, form sheets and tables have almost no rules of ours: their shape is still Odoo's default.

## 3. Icons

An application has **two** icons, set in two places:

1. **3D icon (Home, sidebar, Settings list).** WebP, 256x256, transparent, 2-16 KB. Files: `ncollection_core/static/src/home/icons/<name>.webp`. Module-to-icon map and category: `ncollection_core/static/src/home/home_looks.js` (`LOOKS`, `LOOKS_BY_MENU`, `SETTINGS_SECTIONS`). 63 files; mostly Microsoft Fluent Emoji 3D (MIT), six are our own (accounting, apps, barcode, home, management, sales). Copied to `icons/home-3d/` with the licence.
2. **Module icon (Odoo's own).** PNG: 100x100 for Odoo, 128x128 for ours, `<module>/static/description/icon.png`, linked by `web_icon` on the root menu. It still shows in the phone menu and in the Apps screen, and is the fallback when an app is missing from the map. Copied to `icons/modules/`.

There are no SVG application icons. The plate behind the 3D icon is CSS, coloured by category (`$nc-home-categories` in `tenant_home.scss`):

| Category | Main | Light | | Category | Main | Light |
|---|---|---|---|---|---|---|
| fin | `#3F7FC4` | `#9CC4EC` | | hr | `#E0645F` | `#F6B3AC` |
| sal | `#E8923A` | `#F7CF8A` | | mkt | `#8A68D3` | `#CDBCF2` |
| web | `#2FA3D6` | `#9FDCF3` | | srv | `#4B5FC9` | `#B3BDF0` |
| ops | `#2C9C8F` | `#9FDCCF` | | pro | `#4F6F8F` | `#B9CADC` |

Other copies: `icons/sign-in/` (sign-in page) and `icons/brand/` (logo, favicons).

### Applications and their current icons

| Application | Arabic | Root menu | Category | 3D icon | Odoo `web_icon` |
|---|---|---|---|---|---|
| Home | الرئيسية | `ncollection_core.menu_ncollection_home_root` | pro | `home.webp` | - |
| Summary | الملخّص | `ncollection_core.menu_ncollection_dashboard_root` | pro | `summary.webp` | `ncollection_core/static/description/icon_summary.png` |
| Discuss | المناقشة | `mail.menu_root_discuss` | pro | `discuss.webp` | `mail/static/description/icon.png` |
| Management | الإدارة | `ncollection_subscription.menu_ncollection_saas_root` | pro | `management.webp` | `ncollection_subscription/static/description/icon_business.png` |
| Job Queue |  | `queue_job.menu_queue_job_root` | pro | `jobqueue.webp` | `queue_job/static/description/icon.png` |
| Calendar | التقويم | `calendar.mail_menu_calendar` | pro | `calendar.webp` | `calendar/static/description/icon.png` |
| To-do | المهام المراد تنفيذها | `project_todo.menu_todo_todos` | pro | `todo.webp` | `project_todo/static/description/icon.png` |
| Department Dashboards | لوحات الأقسام | `ncollection_account_dashboard.menu_department_dashboard_root` | fin | `departments.webp` | `ncollection_account_dashboard/static/description/icon.png` |
| Reseller | العملاء | `ncollection_reseller.menu_reseller_root` | pro | `reseller.webp` | `ncollection_reseller/static/description/icon.png` |
| Contacts | جهات الاتصال | `contacts.menu_contacts` | sal | `contacts.webp` | `contacts/static/description/icon.png` |
| CRM | إدارة علاقات العملاء | `crm.crm_menu_root` | sal | `crm.webp` | `crm/static/description/icon.png` |
| Sales | المبيعات | `sale.sale_menu_root` | sal | `sales.webp` | `sale/static/description/icon.png` |
| Dashboards | لوحات البيانات | `spreadsheet_dashboard.spreadsheet_dashboard_menu_root` | pro | `dashboards.webp` | `spreadsheet_dashboard/static/description/icon.png` |
| Barcode | الباركود | `ncollection_stock_barcode.menu_nc_barcode_root` | ops | `barcode.webp` | `ncollection_stock_barcode/static/description/icon.png` |
| Payroll | الأجور | `payroll.payroll_menu_root` | hr | `payroll.webp` | `payroll/static/description/icon.png` |
| Point of Sale | نقطة البيع | `point_of_sale.menu_point_root` | sal | `pos.webp` | `point_of_sale/static/description/icon.png` |
| Accounting | المحاسبة | `account.menu_finance` | fin | `accounting.webp` | `account/static/description/icon.png` |
| Reports | التقارير | `ncollection_account_reports.menu_nc_reports_root` | fin | `reports.webp` | `ncollection_account_reports/static/description/icon.png` |
| Project | المشروع | `project.menu_main_pm` | srv | `project.webp` | `project/static/description/icon.png` |
| Audit Log | سجل التدقيق | `ncollection_audit.menu_nc_audit_root` | pro | `auditlog.webp` | `auditlog/static/description/icon.png` |
| Email Marketing | التسويق بالبريد الإلكتروني | `mass_mailing.mass_mailing_menu_root` | mkt | `email.webp` | `mass_mailing/static/description/icon.png` |
| Purchase | الشراء | `purchase.menu_purchase_root` | ops | `purchase.webp` | `purchase/static/description/icon.png` |
| Inventory | المخزون | `stock.menu_stock_root` | ops | `inventory.webp` | `stock/static/description/icon.png` |
| Manufacturing | التصنيع | `mrp.menu_mrp_root` | ops | `mrp.webp` | `mrp/static/description/icon.png` |
| Employees | الموظفون | `hr.menu_hr_root` | hr | `employees.webp` | `hr/static/description/icon.png` |
| Attendances | الحضور | `hr_attendance.menu_hr_attendance_root` | hr | `attendance.webp` | `hr_attendance/static/description/icon.png` |
| Recruitment | التوظيف | `hr_recruitment.menu_hr_recruitment_root` | hr | `recruit.webp` | `hr_recruitment/static/description/icon.png` |
| Fleet | الأسطول | `fleet.menu_root` | hr | `fleet.webp` | `fleet/static/description/icon.png` |
| Time Off | الإجازات | `hr_holidays.menu_hr_holidays_root` | hr | `timeoff.webp` | `hr_holidays/static/description/icon.png` |
| Expenses | النفقات | `hr_expense.menu_hr_expense_root` | fin | `expenses.webp` | `hr_expense/static/description/icon.png` |
| Live Chat | الدردشة المباشرة | `im_livechat.menu_livechat_root` | web | `livechat.webp` | `im_livechat/static/description/icon.png` |
| Link Tracker | متتبع الرابط | `utm.menu_link_tracker_root` | mkt | `links.webp` | `utm/static/description/icon.png` |
| Apps | التطبيقات | `base.menu_management` | pro | `apps.webp` | `base/static/description/modules.png` |
| Settings | الإعدادات | `ncollection_core.menu_workspace_settings_root` | pro | `settings.webp` | `base/static/description/settings.png` |
| Settings | الإعدادات | `base.menu_administration` | pro | `settings.webp` | `base/static/description/settings.png` |

Construction, Helpdesk, Website, Events and others are in the map but not installed in these two databases, so they are not in the pictures.

## 4. Things seen that matter for the design

1. **Odoo purple leaks through.** `$primary` / `--primary` is still `#71639E`: record links, the outline "New" button, the active sidebar row, search border, current status, and the active Settings tab on phones. Our blue only reaches filled buttons, the bar and plain links.
2. **Home filter buttons ignore the brand colour.** They use the company's *document* colour (`res.company.primary_color`): black in one database, plum in the other.
3. **Two icon styles meet on phones.** The phone menu shows Odoo's flat Sales icon; Home and the sidebar show the 3D one.
4. **Radius is mixed.** 4px on buttons and sheets, 10px on sidebar rows, 22px on tiles, 99px on filters.
5. **Very tall list rows.** The Description column at the far end wraps and stretches invoice rows (332px measured on one).
6. **Invoice form is cramped at 1440px.** With the sidebar and the chatter open, the line columns and the totals are cut off at the sheet's edge.
7. **The floating AI button covers content** on phones: amounts in lists, part of the dialog's buttons.
8. **Missing text in the NCollection print layout.** The date / source / reference labels are missing in both languages, and in Arabic the product descriptions are blank. The striped layout prints them. Seen in two PDF viewers; the cause was not investigated.
9. **Untranslated in Arabic:** "Job Queue" and "My Preferences".
10. **Hard-coded colours.** About 166 different hex values across our SCSS files, besides the tokens.

## 5. Installed modules and icon files

All modules installed in either database (216). "none" means the module ships no icon, so Odoo shows its default (`icons/modules/_odoo-base-icon.png`). With versions and file sizes: `data/modules.csv`.

| Module | Source | Application | Icon file | Size |
|---|---|---|---|---|
| `account` | odoo | yes | `account/static/description/icon.png` | 100x100 PNG |
| `account_add_gln` | odoo | no | none (Odoo default) | - |
| `account_asset_management` | oca/account-financial-tools | no | `account_asset_management/static/description/icon.png` | 128x128 PNG |
| `account_edi_ubl_cii` | odoo | no | none (Odoo default) | - |
| `account_fleet` | odoo | no | none (Odoo default) | - |
| `account_payment` | odoo | no | none (Odoo default) | - |
| `account_reconcile_oca` | oca/account-reconcile | no | `account_reconcile_oca/static/description/icon.png` | 128x128 PNG |
| `account_statement_base` | oca/account-reconcile | no | `account_statement_base/static/description/icon.png` | 128x128 PNG |
| `account_statement_import_base` | oca/bank-statement-import | no | `account_statement_import_base/static/description/icon.png` | 128x128 PNG |
| `account_statement_import_camt` | oca/bank-statement-import | no | `account_statement_import_camt/static/description/icon.png` | 128x128 PNG |
| `account_statement_import_file` | oca/bank-statement-import | no | `account_statement_import_file/static/description/icon.png` | 140x140 PNG |
| `account_statement_import_file_reconcile_oca` | oca/bank-statement-import | no | `account_statement_import_file_reconcile_oca/static/description/icon.png` | 128x128 PNG |
| `account_statement_import_qif` | oca/bank-statement-import | no | `account_statement_import_qif/static/description/icon.png` | 128x128 PNG |
| `account_statement_import_sheet_file` | oca/bank-statement-import | no | `account_statement_import_sheet_file/static/description/icon.png` | 128x128 PNG |
| `account_statement_import_sheet_file_xlsx` | oca/bank-statement-import | no | `account_statement_import_sheet_file_xlsx/static/description/icon.png` | 128x128 PNG |
| `analytic` | odoo | no | none (Odoo default) | - |
| `api_doc` | odoo | no | none (Odoo default) | - |
| `attachment_indexation` | odoo | no | none (Odoo default) | - |
| `auditlog` | oca/server-tools | yes | `auditlog/static/description/icon.png` | 128x128 PNG |
| `auth_passkey` | odoo | no | none (Odoo default) | - |
| `auth_passkey_portal` | odoo | no | none (Odoo default) | - |
| `auth_session_timeout` | oca/server-auth | no | `auth_session_timeout/static/description/icon.png` | 128x128 PNG |
| `auth_signup` | odoo | no | none (Odoo default) | - |
| `auth_totp` | odoo | no | none (Odoo default) | - |
| `auth_totp_mail` | odoo | no | none (Odoo default) | - |
| `auth_totp_portal` | odoo | no | none (Odoo default) | - |
| `barcodes` | odoo | no | none (Odoo default) | - |
| `barcodes_gs1_nomenclature` | odoo | no | none (Odoo default) | - |
| `base` | odoo | no | `base/static/description/icon.png` | 100x100 PNG |
| `base_geolocalize` | odoo | no | none (Odoo default) | - |
| `base_import` | odoo | no | none (Odoo default) | - |
| `base_import_module` | odoo | no | none (Odoo default) | - |
| `base_install_request` | odoo | no | none (Odoo default) | - |
| `base_setup` | odoo | no | none (Odoo default) | - |
| `base_sparse_field` | odoo | no | none (Odoo default) | - |
| `base_vat` | odoo | no | none (Odoo default) | - |
| `board` | odoo | no | `board/static/description/icon.png` | 100x100 PNG |
| `bus` | odoo | no | none (Odoo default) | - |
| `calendar` | odoo | yes | `calendar/static/description/icon.png` | 100x100 PNG |
| `calendar_sms` | odoo | no | none (Odoo default) | - |
| `contacts` | odoo | yes | `contacts/static/description/icon.png` | 100x100 PNG |
| `crm` | odoo | yes | `crm/static/description/icon.png` | 100x100 PNG |
| `crm_iap_enrich` | odoo | no | none (Odoo default) | - |
| `crm_iap_mine` | odoo | no | none (Odoo default) | - |
| `crm_livechat` | odoo | no | none (Odoo default) | - |
| `crm_sms` | odoo | no | none (Odoo default) | - |
| `date_range` | oca/server-ux | no | `date_range/static/description/icon.png` | 128x128 PNG |
| `date_range_account` | oca/server-ux | no | `date_range_account/static/description/icon.png` | 128x128 PNG |
| `digest` | odoo | no | none (Odoo default) | - |
| `fleet` | odoo | yes | `fleet/static/description/icon.png` | 100x100 PNG |
| `google_address_autocomplete` | odoo | no | none (Odoo default) | - |
| `google_gmail` | odoo | no | `google_gmail/static/description/icon.png` | 100x100 PNG |
| `hr` | odoo | yes | `hr/static/description/icon.png` | 100x100 PNG |
| `hr_attendance` | odoo | yes | `hr_attendance/static/description/icon.png` | 100x100 PNG |
| `hr_calendar` | odoo | no | none (Odoo default) | - |
| `hr_expense` | odoo | yes | `hr_expense/static/description/icon.png` | 100x100 PNG |
| `hr_fleet` | odoo | no | none (Odoo default) | - |
| `hr_holidays` | odoo | yes | `hr_holidays/static/description/icon.png` | 101x100 PNG |
| `hr_holidays_attendance` | odoo | no | none (Odoo default) | - |
| `hr_holidays_homeworking` | odoo | no | none (Odoo default) | - |
| `hr_homeworking` | odoo | no | none (Odoo default) | - |
| `hr_homeworking_calendar` | odoo | no | none (Odoo default) | - |
| `hr_livechat` | odoo | no | none (Odoo default) | - |
| `hr_org_chart` | odoo | no | none (Odoo default) | - |
| `hr_recruitment` | odoo | yes | `hr_recruitment/static/description/icon.png` | 100x100 PNG |
| `hr_recruitment_skills` | odoo | no | none (Odoo default) | - |
| `hr_recruitment_sms` | odoo | no | none (Odoo default) | - |
| `hr_skills` | odoo | yes | `hr_skills/static/description/icon.png` | 100x100 PNG |
| `html_builder` | odoo | no | none (Odoo default) | - |
| `html_editor` | odoo | no | none (Odoo default) | - |
| `http_routing` | odoo | no | none (Odoo default) | - |
| `iap` | odoo | no | `iap/static/description/icon.png` | 100x100 PNG |
| `iap_crm` | odoo | no | none (Odoo default) | - |
| `iap_mail` | odoo | no | none (Odoo default) | - |
| `im_livechat` | odoo | yes | `im_livechat/static/description/icon.png` | 100x100 PNG |
| `iot_base` | odoo | no | none (Odoo default) | - |
| `l10n_ae` | odoo | no | `account/static/description/l10n.png` | 100x100 PNG |
| `l10n_ae_pos` | odoo | no | none (Odoo default) | - |
| `l10n_gcc_invoice` | odoo | no | none (Odoo default) | - |
| `l10n_gcc_invoice_stock_account` | odoo | no | none (Odoo default) | - |
| `l10n_gcc_pos` | odoo | no | none (Odoo default) | - |
| `link_tracker` | odoo | no | none (Odoo default) | - |
| `mail` | odoo | yes | `mail/static/description/icon.png` | 100x100 PNG |
| `mail_bot` | odoo | no | `mail_bot/static/description/icon.png` | 100x100 PNG |
| `mail_bot_hr` | odoo | no | none (Odoo default) | - |
| `mass_mailing` | odoo | yes | `mass_mailing/static/description/icon.png` | 100x100 PNG |
| `mass_mailing_crm` | odoo | no | none (Odoo default) | - |
| `mass_mailing_sale` | odoo | no | none (Odoo default) | - |
| `mass_mailing_themes` | odoo | no | none (Odoo default) | - |
| `microsoft_outlook` | odoo | no | `microsoft_outlook/static/description/icon.png` | 100x100 PNG |
| `mis_builder` | oca/mis-builder | yes | `mis_builder/static/description/icon.png` | 150x150 PNG |
| `mrp` | odoo | yes | `mrp/static/description/icon.png` | 100x100 PNG |
| `mrp_account` | odoo | no | none (Odoo default) | - |
| `ncollection_account_analytics` | ncollection | yes | none (Odoo default) | - |
| `ncollection_account_assets` | ncollection | yes | none (Odoo default) | - |
| `ncollection_account_audit` | ncollection | no | none (Odoo default) | - |
| `ncollection_account_budget` | ncollection | yes | none (Odoo default) | - |
| `ncollection_account_core` | ncollection | no | none (Odoo default) | - |
| `ncollection_account_dashboard` | ncollection | yes | `ncollection_account_dashboard/static/description/icon.png` | 128x128 PNG |
| `ncollection_account_invoice_layout` | ncollection | no | none (Odoo default) | - |
| `ncollection_account_localization_uae` | ncollection | yes | none (Odoo default) | - |
| `ncollection_account_reports` | ncollection | yes | `ncollection_account_reports/static/description/icon.png` | 128x128 PNG |
| `ncollection_ai` | ncollection | no | none (Odoo default) | - |
| `ncollection_approvals` | ncollection | no | none (Odoo default) | - |
| `ncollection_audit` | ncollection | no | none (Odoo default) | - |
| `ncollection_auth` | ncollection | no | none (Odoo default) | - |
| `ncollection_bank_reconciliation` | ncollection | no | none (Odoo default) | - |
| `ncollection_bank_reconciliation_sale` | ncollection | no | none (Odoo default) | - |
| `ncollection_billing` | ncollection | no | none (Odoo default) | - |
| `ncollection_branding` | ncollection | no | `ncollection_branding/static/description/icon.png` | 128x128 PNG |
| `ncollection_cheque_print` | ncollection | yes | `ncollection_cheque_print/static/description/icon.png` | 128x128 PNG |
| `ncollection_contacts` | ncollection | no | none (Odoo default) | - |
| `ncollection_contacts_product` | ncollection | no | none (Odoo default) | - |
| `ncollection_core` | ncollection | no | none (Odoo default) | - |
| `ncollection_dashboard_export` | ncollection | no | none (Odoo default) | - |
| `ncollection_data_import` | ncollection | no | none (Odoo default) | - |
| `ncollection_demo_freshorigin` | ncollection | no | none (Odoo default) | - |
| `ncollection_invoice_stock` | ncollection | no | none (Odoo default) | - |
| `ncollection_journal_operations` | ncollection | no | none (Odoo default) | - |
| `ncollection_mail_workspace` | ncollection | no | none (Odoo default) | - |
| `ncollection_mass_mailing` | ncollection | no | none (Odoo default) | - |
| `ncollection_mass_mailing_product` | ncollection | no | none (Odoo default) | - |
| `ncollection_mis_templates` | ncollection | no | none (Odoo default) | - |
| `ncollection_purchase_charges` | ncollection | no | none (Odoo default) | - |
| `ncollection_purchase_documents` | ncollection | no | none (Odoo default) | - |
| `ncollection_reseller` | ncollection | no | `ncollection_reseller/static/description/icon.png` | 128x128 PNG |
| `ncollection_saas` | ncollection | no | none (Odoo default) | - |
| `ncollection_sale_attachments` | ncollection | no | none (Odoo default) | - |
| `ncollection_sale_charges` | ncollection | no | none (Odoo default) | - |
| `ncollection_sale_documents` | ncollection | no | none (Odoo default) | - |
| `ncollection_stock_barcode` | ncollection | no | `ncollection_stock_barcode/static/description/icon.png` | 128x128 PNG |
| `ncollection_subscription` | ncollection | yes | `ncollection_subscription/static/description/icon.png` | 128x128 PNG |
| `onboarding` | odoo | no | none (Odoo default) | - |
| `partner_autocomplete` | odoo | no | `partner_autocomplete/static/description/icon.png` | 100x100 PNG |
| `payment` | odoo | no | `payment/static/description/icon.png` | 100x100 PNG |
| `payment_stripe` | odoo | no | `payment_stripe/static/description/icon.png` | 100x100 PNG |
| `payroll` | oca/payroll | yes | `payroll/static/description/icon.png` | 140x140 PNG |
| `phone_validation` | odoo | no | none (Odoo default) | - |
| `point_of_sale` | odoo | yes | `point_of_sale/static/description/icon.png` | 100x100 PNG |
| `portal` | odoo | no | none (Odoo default) | - |
| `portal_rating` | odoo | no | none (Odoo default) | - |
| `pos_hr` | odoo | no | none (Odoo default) | - |
| `pos_mrp` | odoo | no | none (Odoo default) | - |
| `pos_online_payment` | odoo | no | none (Odoo default) | - |
| `pos_sale` | odoo | no | none (Odoo default) | - |
| `privacy_lookup` | odoo | no | none (Odoo default) | - |
| `product` | odoo | no | `product/static/description/icon.png` | 100x100 PNG |
| `project` | odoo | yes | `project/static/description/icon.png` | 100x100 PNG |
| `project_account` | odoo | no | none (Odoo default) | - |
| `project_hr_expense` | odoo | no | none (Odoo default) | - |
| `project_hr_skills` | odoo | no | none (Odoo default) | - |
| `project_mrp` | odoo | no | none (Odoo default) | - |
| `project_mrp_account` | odoo | no | none (Odoo default) | - |
| `project_mrp_sale` | odoo | no | none (Odoo default) | - |
| `project_purchase` | odoo | no | none (Odoo default) | - |
| `project_purchase_stock` | odoo | no | none (Odoo default) | - |
| `project_sale_expense` | odoo | no | none (Odoo default) | - |
| `project_sms` | odoo | no | none (Odoo default) | - |
| `project_stock` | odoo | no | none (Odoo default) | - |
| `project_stock_account` | odoo | no | none (Odoo default) | - |
| `project_todo` | odoo | yes | `project_todo/static/description/icon.png` | 100x100 PNG |
| `purchase` | odoo | yes | `purchase/static/description/icon.png` | 100x100 PNG |
| `purchase_edi_ubl_bis3` | odoo | no | none (Odoo default) | - |
| `purchase_mrp` | odoo | no | none (Odoo default) | - |
| `purchase_stock` | odoo | no | none (Odoo default) | - |
| `queue_job` | oca/queue | no | `queue_job/static/description/icon.png` | 70x70 PNG |
| `rating` | odoo | no | none (Odoo default) | - |
| `report_xlsx` | oca/reporting-engine | no | `report_xlsx/static/description/icon.png` | 128x128 PNG |
| `report_xlsx_helper` | oca/reporting-engine | no | `report_xlsx_helper/static/description/icon.png` | 128x128 PNG |
| `resource` | odoo | no | none (Odoo default) | - |
| `resource_mail` | odoo | no | none (Odoo default) | - |
| `rpc` | odoo | no | none (Odoo default) | - |
| `sale` | odoo | no | `sale/static/description/icon.png` | 100x100 PNG |
| `sale_crm` | odoo | no | none (Odoo default) | - |
| `sale_edi_ubl` | odoo | no | none (Odoo default) | - |
| `sale_expense` | odoo | no | none (Odoo default) | - |
| `sale_management` | odoo | yes | `sale_management/static/description/icon.png` | 100x100 PNG |
| `sale_mrp` | odoo | no | none (Odoo default) | - |
| `sale_pdf_quote_builder` | odoo | no | none (Odoo default) | - |
| `sale_project` | odoo | no | none (Odoo default) | - |
| `sale_project_stock` | odoo | no | none (Odoo default) | - |
| `sale_project_stock_account` | odoo | no | none (Odoo default) | - |
| `sale_purchase` | odoo | no | none (Odoo default) | - |
| `sale_purchase_project` | odoo | no | none (Odoo default) | - |
| `sale_purchase_stock` | odoo | no | none (Odoo default) | - |
| `sale_service` | odoo | no | none (Odoo default) | - |
| `sale_sms` | odoo | no | none (Odoo default) | - |
| `sales_team` | odoo | no | none (Odoo default) | - |
| `sale_stock` | odoo | no | none (Odoo default) | - |
| `sms` | odoo | no | `sms/static/description/icon.png` | 100x100 PNG |
| `snailmail` | odoo | no | `snailmail/static/description/icon.png` | 100x100 PNG |
| `snailmail_account` | odoo | no | none (Odoo default) | - |
| `social_media` | odoo | no | none (Odoo default) | - |
| `spreadsheet` | odoo | no | `spreadsheet/static/description/icon.png` | 100x100 PNG |
| `spreadsheet_account` | odoo | no | none (Odoo default) | - |
| `spreadsheet_dashboard` | odoo | no | `spreadsheet_dashboard/static/description/icon.png` | 100x100 PNG |
| `spreadsheet_dashboard_account` | odoo | no | none (Odoo default) | - |
| `spreadsheet_dashboard_hr_expense` | odoo | no | none (Odoo default) | - |
| `spreadsheet_dashboard_im_livechat` | odoo | no | none (Odoo default) | - |
| `spreadsheet_dashboard_pos_hr` | odoo | no | none (Odoo default) | - |
| `spreadsheet_dashboard_sale` | odoo | no | none (Odoo default) | - |
| `spreadsheet_dashboard_stock_account` | odoo | no | none (Odoo default) | - |
| `stock` | odoo | yes | `stock/static/description/icon.png` | 100x100 PNG |
| `stock_account` | odoo | no | none (Odoo default) | - |
| `stock_sms` | odoo | no | none (Odoo default) | - |
| `uom` | odoo | no | none (Odoo default) | - |
| `utm` | odoo | no | `utm/static/description/icon.png` | 100x100 PNG |
| `web` | odoo | no | none (Odoo default) | - |
| `web_hierarchy` | odoo | no | none (Odoo default) | - |
| `web_tour` | odoo | no | none (Odoo default) | - |
| `web_unsplash` | odoo | no | `web_unsplash/static/description/icon.png` | 100x100 PNG |
| `account_edi` | odoo | no | none (Odoo default) | - |
| `mis_builder_budget` | oca/mis-builder | no | `mis_builder_budget/static/description/icon.png` | 150x150 PNG |
| `mis_builder_demo` | oca/mis-builder | no | `mis_builder_demo/static/description/icon.png` | 150x150 PNG |
| `ncollection_uae_einvoicing` | ncollection | no | none (Odoo default) | - |
| `ncollection_uae_einvoicing_acube` | ncollection | no | none (Odoo default) | - |
