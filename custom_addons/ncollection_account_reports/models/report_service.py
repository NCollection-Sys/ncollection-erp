# -*- coding: utf-8 -*-
"""The reporting hub: ONE catalog, ONE viewer service.

THE CATALOG IS THE SINGLE SOURCE OF TRUTH for how reports are organised. It
drives three things from the same data so they cannot drift apart:

* the menu tree (``_nc_arrange_menus``): every report menu is filed under its
  business category, whichever module owns it;
* the Reports landing page (``nc_report_catalog``): category cards listing only
  what the CURRENT user may actually open;
* the duplicates that are hidden (OCA reports that NCollection's native engine
  supersedes — ADR #15 / #117 retire them).

Nothing here computes an accounting figure. ``nc_report_run`` builds the same
engine wizard the PDF / XLSX exports use and returns its rows, so the screen,
the PDF and the XLSX cannot disagree. Odoo's accounting data is the only source.
"""
import logging

from odoo import api, models
from odoo.exceptions import AccessError, UserError, ValidationError

_logger = logging.getLogger(__name__)

# Filter fields the engine wizards share. Anything else a caller sends is ignored.
_SCALAR_FILTERS = ('company_id', 'date_from', 'date_to', 'target_move',
                   'comparison_type', 'comparison_count', 'comparison_date_from', 'comparison_date_to',
                   'basis', 'amount_unit')
_M2M_FILTERS = ('journal_ids', 'account_ids', 'partner_ids')

# OCA reports the native engine replaces. Hidden (never deleted, never
# uninstalled): the OCA modules are still installed and still work by URL/RPC.
_SUPERSEDED_OCA_MENUS = (
    'account_financial_report.menu_general_ledger_wizard',
    'account_financial_report.menu_trial_balance_wizard',
    'account_financial_report.menu_aged_partner_balance_wizard',
)

# Containers that were only ever a folder for the reports above. Deactivated
# once EMPTY — never while they still hold something a user can open.
_FOLDER_MENUS = (
    'account_financial_report.menu_oca_reports',
    'account.account_reports_legal_statements_menu',
    'account.account_reports_partners_reports_menu',
    'account.account_reports_taxes_and_fiscal_menu',
    'account.account_reports_management_menu',
    'mis_builder.mis_report_finance_menu',
    'account.menu_finance_reports',
    'sale.menu_sale_report',
    'purchase.purchase_report_main',
    'stock.menu_warehouse_report',
    'crm.crm_menu_report',
    'project.menu_project_report',
    'hr.hr_menu_hr_reports',
)

# Arabic for the report names this module sets on OTHER modules' menus. A menu
# name is record data, not a code string, so renaming it in English alone leaves
# Odoo's own Arabic name behind - and Odoo's names are the wrong ones here ("Sales"
# for what is now "Sales Analysis"). Keyed by the English name written above.
_ARABIC_NAMES = {
    'Account Balances': 'أرصدة الحسابات',
    'Fixed Asset Register': 'سجل الأصول الثابتة',
    'Sales Analysis': 'تحليل المبيعات',
    'Sales by Customer': 'المبيعات حسب العميل',
    'Sales by Product': 'المبيعات حسب المنتج',
    'Sales by Salesperson': 'المبيعات حسب مندوب المبيعات',
    'Invoice Analysis': 'تحليل الفواتير',
    'Purchase Analysis': 'تحليل المشتريات',
    'Purchases by Supplier': 'المشتريات حسب المورّد',
    'Purchases by Product': 'المشتريات حسب المنتج',
    'Stock Analysis': 'تحليل المخزون',
    'Inventory Valuation': 'تقييم المخزون',
    'Stock Movement History': 'سجل حركة المخزون',
    'Stock Move Analysis': 'تحليل حركات المخزون',
    'VAT Report': 'تقرير ضريبة القيمة المضافة',
    'UAE VAT 201 Return': 'إقرار ضريبة القيمة المضافة 201 — الإمارات',
    'Sales Pipeline': 'مسار المبيعات',
    'Lead Analysis': 'تحليل العملاء المحتملين',
    'Activity Analysis': 'تحليل الأنشطة',
    'Sales Forecast': 'توقعات المبيعات',
    'Task Analysis': 'تحليل المهام',
    'Project Margins': 'هوامش المشاريع',
    'Project Forecast Margins': 'الهوامش المتوقعة للمشاريع',
    'Budget vs Actual': 'الموازنة مقابل الفعلي',
    'MIS Reports': 'تقارير MIS',
    'Last Reports Generated': 'آخر التقارير المُنشأة',
    'Journal Ledger': 'دفتر اليومية',
    'Open Items': 'البنود المفتوحة',
    'Customer Payments': 'مدفوعات العملاء',
    'Supplier Payments': 'مدفوعات الموردين',
    'Supplier Bill Analysis': 'تحليل فواتير الموردين',
    'Supplier On-time Delivery': 'التسليم في الموعد — الموردون',
    'Scrap Analysis': 'تحليل الهالك',
    'Quotations': 'عروض الأسعار',
    'Sales Orders': 'أوامر البيع',
    'Orders to Invoice': 'أوامر بانتظار الفوترة',
    'Sales Order Lines': 'بنود أوامر البيع',
    'Purchase Orders': 'أوامر الشراء',
    'Requests for Quotation': 'طلبات عروض الأسعار',
    'Purchase Order Lines': 'بنود أوامر الشراء',
    'Receipts': 'الاستلامات',
    'Deliveries': 'التسليمات',
    'Inventory Adjustments': 'تسويات المخزون',
    'Stock by Location': 'المخزون حسب الموقع',
    'Replenishment': 'التزويد',
}
_ARABIC_LANG = 'ar_001'

# Reports whose calculation source can be switched. {native model: (adapter model,
# system parameter)}. The adapter lives in ncollection_account_reports_oca and
# implements the SAME report contract, so the viewer, PDF, XLSX, drill-down and
# privacy rule are the same code either way. Default is always the native engine;
# the switch is one system parameter, so rollback is changing a value back.
SOURCE_PARAM_PREFIX = 'ncollection_account_reports.source.'
ALTERNATIVE_SOURCES = {
    'ncollection.account.report.trial.balance': (
        'ncollection.account.report.tb.oca', 'trial_balance'),
}

_CATEGORY_ICONS = {
    'financial': 'fa-balance-scale',
    'receivables': 'fa-exchange',
    'sales': 'fa-line-chart',
    'purchases': 'fa-shopping-basket',
    'inventory': 'fa-cubes',
    'tax': 'fa-percent',
    'management': 'fa-bar-chart',
}


# A menu is visible only if its PARENT is. Re-filing a report out of its app's
# "Reporting" folder therefore silently widens who sees it (a Sales user would
# suddenly see Sales Analysis, which natively needs Sales / Administrator). The
# folder a menu used to live under is known by the module that owns it, and the
# groups on that folder are carried onto the menu so moving it changes where it
# is shown, never who is shown it. The underlying ACL/record rules already
# refused such users; this keeps the menu consistent with them.
_ORIGIN_FOLDER_BY_MODULE = {
    'sale': 'sale.menu_sale_report',
    'purchase': 'purchase.purchase_report_main',
    'stock': 'stock.menu_warehouse_report',
    'crm': 'crm.crm_menu_report',
    'project': 'project.menu_project_report',
    'ncollection_project': 'project.menu_project_report',
    'hr': 'hr.hr_menu_hr_reports',
    'hr_skills': 'hr.hr_menu_hr_reports',
    'mis_builder': 'mis_builder.mis_report_finance_menu',
    'account': 'account.menu_finance_reports',
    'account_financial_report': 'account.menu_finance_reports',
    'ncollection_account_assets': 'account.menu_finance_reports',
    'ncollection_account_budget': 'account.menu_finance_reports',
}


# WHO IS SHOWN a native analysis report in the hub (found by a per-role audit:
# the Sales, Purchases and Inventory categories were EMPTY for every role,
# Owner and CEO included).
#
# Odoo gates these menus on its *Administrator* groups (Sales / Purchase /
# Inventory Administrator). No NCollection role carries those, so the reports
# existed and nobody but a superuser could reach them -- while the ORM already
# lets the ordinary user of each app read the underlying report model:
#
#   sale.report      read: Sales "Own Documents Only"; record rules scope it
#                    (own documents for a salesperson, all for a manager)
#   purchase.report  read: Purchase User
#   stock.move(.line) / product stock: Inventory User
#
# So the menu is aligned to the LEAST group that already has the ORM right. No
# data access is granted: the UI was stricter than the ORM, never looser (the
# CLAUDE.md Rule 4 direction), and the hub still hides a card whose model the
# user cannot read. Invoice Analysis keeps its accounting groups; CRM its own.
_REPORT_MENU_GROUPS = {
    "sale.menu_reporting_sales": ("sales_team.group_sale_salesman",),
    "sale.menu_reporting_customer": ("sales_team.group_sale_salesman",),
    "sale.menu_reporting_product": ("sales_team.group_sale_salesman",),
    "sale.menu_reporting_salespeople": ("sales_team.group_sale_salesman",),
    "purchase.purchase_report": ("purchase.group_purchase_user",),
    "ncollection_account_reports.menu_purchase_by_vendor": ("purchase.group_purchase_user",),
    "ncollection_account_reports.menu_purchase_by_product": ("purchase.group_purchase_user",),
    "stock.menu_product_stock": ("stock.group_stock_user",),
    "stock.stock_move_line_menu": ("stock.group_stock_user",),
    "stock.stock_move_menu": ("stock.group_stock_user",),
}


# Native screens that already exist and answer a reporting question but are not reachable from the hub, because
# their own menu lives in a workflow folder (Customers > Payments) or does not exist at all (the vendor delay
# action has no menu). The hub gets ITS OWN menu pointing at the SAME action -- the native menu is not moved and
# nothing is copied or rebuilt. {menu name: (action xml id, English title, category, groups)}; created only when
# the module that owns the action is installed, and only once.
_NATIVE_REPORT_MENUS = {
    'menu_customer_payments': (
        'account.action_account_payments', 'Customer Payments', 'receivables',
        ('account.group_account_readonly',)),
    'menu_vendor_payments': (
        'account.action_account_payments_payable', 'Supplier Payments', 'receivables',
        ('account.group_account_readonly',)),
    'menu_vendor_bill_analysis': (
        'account.action_account_invoice_report_all_supp', 'Supplier Bill Analysis', 'receivables',
        ('account.group_account_readonly',)),
    'menu_vendor_on_time': (
        'purchase_stock.action_purchase_vendor_delay_report', 'Supplier On-time Delivery', 'purchases',
        ('purchase.group_purchase_user',)),
    'menu_scrap_analysis': (
        'stock.action_stock_scrap', 'Scrap Analysis', 'inventory',
        ('stock.group_stock_user',)),
    # --- operational screens (the documents themselves, list-first), Step 1 of the exposure plan -------------
    # Each reuses the native action; the group is the one that already holds the ORM read right, so the
    # record rules (Sales own/all documents, company rules) keep deciding WHICH rows a user sees.
    'menu_quotations': (
        'sale.action_quotations_with_onboarding', 'Quotations', 'sales', ('sales_team.group_sale_salesman',)),
    'menu_sales_orders': (
        'sale.action_orders', 'Sales Orders', 'sales', ('sales_team.group_sale_salesman',)),
    'menu_orders_to_invoice': (
        'sale.action_orders_to_invoice', 'Orders to Invoice', 'sales', ('sales_team.group_sale_salesman',)),
    # sale.report one row per order line, opened on its LIST tab: Community has no sale.order.line screen
    'menu_sales_order_lines': (
        'sale.report_all_channels_sales_action', 'Sales Order Lines', 'sales', ('sales_team.group_sale_salesman',)),
    'menu_purchase_orders': (
        'purchase.purchase_form_action', 'Purchase Orders', 'purchases', ('purchase.group_purchase_user',)),
    'menu_rfq': (
        'purchase.purchase_rfq', 'Requests for Quotation', 'purchases', ('purchase.group_purchase_user',)),
    'menu_purchase_order_lines': (
        'purchase.action_purchase_history', 'Purchase Order Lines', 'purchases', ('purchase.group_purchase_user',)),
    'menu_receipts': (
        'stock.method_action_picking_tree_incoming', 'Receipts', 'inventory', ('stock.group_stock_user',)),
    'menu_deliveries': (
        'stock.method_action_picking_tree_outgoing', 'Deliveries', 'inventory', ('stock.group_stock_user',)),
    'menu_physical_inventory': (
        'stock.action_view_inventory_tree', 'Inventory Adjustments', 'inventory', ('stock.group_stock_user',)),
    'menu_stock_by_location': (
        'stock.action_view_quants', 'Stock by Location', 'inventory', ('stock.group_stock_user',)),
    # Odoo gates Replenishment on the Inventory ADMINISTRATOR group (it carries configuration); keep that.
    'menu_replenishment': (
        'stock.action_replenishment', 'Replenishment', 'inventory', ('stock.group_stock_manager',)),
}

# One source of truth: the group of every hub-owned menu IS the group in the table above (it used to be
# written twice, and a manual edit of one was silently reverted by the other).
_REPORT_MENU_GROUPS.update({
    'ncollection_account_reports.%s' % _name: _spec[3] for _name, _spec in _NATIVE_REPORT_MENUS.items()})

# The OCA financial-report wizards (account_financial_report) ship their access rule
# on base.group_user -- any internal user. The menus are hidden from non-accountants,
# but a menu is a hint, not a control: the ORM let a salesperson or a department
# manager create the wizard and pull the whole general ledger / trial balance (both
# hold read access to journal items through Odoo core). ROLE_MATRIX D5 says Manager
# gets no financial visibility. The rule is therefore moved to the accounting
# read-only group on every registry load (an upgrade of the OCA module resets it).
_OCA_REPORT_WIZARDS = (
    'general.ledger.report.wizard',
    'trial.balance.report.wizard',
    'open.items.report.wizard',
    'aged.partner.balance.report.wizard',
    'journal.ledger.report.wizard',
    'vat.report.wizard',
    # not ledger readers, but anyone could rewrite the ageing buckets of every report
    'account.age.report.configuration',
    'account.age.report.configuration.line',
)


class NcReportService(models.AbstractModel):
    _name = 'ncollection.report.service'
    _description = 'Report hub and viewer service'

    # ------------------------------------------------------------------
    # The catalog
    # ------------------------------------------------------------------
    @api.model
    def _nc_catalog(self):
        """[(category_key, [ (menu xmlid, new English name or None), ... ])].

        Order is display order. A report that exists in only one place is listed
        once. Menus whose module is not installed are skipped at use time.
        """
        return [
            ('financial', [
                ('ncollection_account_reports.menu_report_trial_balance', None),
                ('ncollection_account_reports.menu_report_general_ledger', None),
                ('ncollection_account_reports.menu_report_balance_sheet', None),
                ('ncollection_account_reports.menu_report_profit_loss', None),
                ('ncollection_account_reports.menu_report_cash_flow', None),
                ('ncollection_account_reports.menu_report_equity_changes', None),
                ('ncollection_account_reports.menu_report_reference', 'Account Balances'),
                ('ncollection_account_reports.menu_report_financial_summary', None),
                ('account_financial_report.menu_journal_ledger_wizard', None),
                ('ncollection_account_assets.menu_report_asset_register', 'Fixed Asset Register'),
                ('ncollection_account_closing.menu_report_deferred_expense', None),
                ('ncollection_account_closing.menu_report_deferred_revenue', None),
                ('ncollection_account_closing.menu_loan_analysis', None),
                ('ncollection_account_closing.menu_report_journal_audit', None),
            ]),
            ('receivables', [
                ('ncollection_account_reports.menu_report_partner_ledger', None),
                ('ncollection_account_reports.menu_report_partner_statement', None),
                ('ncollection_account_reports.menu_report_aged_partner', None),
                ('account_financial_report.menu_open_items_wizard', None),
                ('ncollection_account_reports.menu_customer_payments', None),
                ('ncollection_account_reports.menu_vendor_payments', None),
                ('ncollection_account_reports.menu_vendor_bill_analysis', None),
            ]),
            ('sales', [
                ('ncollection_account_reports.menu_quotations', None),
                ('ncollection_account_reports.menu_sales_orders', None),
                ('ncollection_account_reports.menu_orders_to_invoice', None),
                ('ncollection_account_reports.menu_sales_order_lines', None),
                ('sale.menu_reporting_sales', 'Sales Analysis'),
                ('sale.menu_reporting_customer', 'Sales by Customer'),
                ('sale.menu_reporting_product', 'Sales by Product'),
                ('sale.menu_reporting_salespeople', 'Sales by Salesperson'),
                ('account.menu_action_account_invoice_report_all', 'Invoice Analysis'),
                ('ncollection_sale_documents.menu_invoices_to_issue', None),
                ('ncollection_sale_documents.menu_invoiced_not_delivered', None),
            ]),
            ('purchases', [
                ('ncollection_account_reports.menu_purchase_orders', None),
                ('ncollection_account_reports.menu_rfq', None),
                ('ncollection_account_reports.menu_purchase_order_lines', None),
                ('purchase.purchase_report', 'Purchase Analysis'),
                ('ncollection_account_reports.menu_purchase_by_vendor', 'Purchases by Supplier'),
                ('ncollection_account_reports.menu_purchase_by_product', 'Purchases by Product'),
                ('ncollection_account_reports.menu_vendor_on_time', None),
                ('ncollection_purchase_documents.menu_bills_to_receive', None),
                ('ncollection_purchase_documents.menu_billed_not_received', None),
            ]),
            ('inventory', [
                ('ncollection_account_reports.menu_receipts', None),
                ('ncollection_account_reports.menu_deliveries', None),
                ('ncollection_account_reports.menu_stock_by_location', None),
                ('ncollection_account_reports.menu_physical_inventory', None),
                ('ncollection_account_reports.menu_replenishment', None),
                ('stock.menu_product_stock', 'Stock Analysis'),
                ('stock.menu_valuation', 'Inventory Valuation'),
                ('stock.stock_move_line_menu', 'Stock Movement History'),
                ('stock.stock_move_menu', 'Stock Move Analysis'),
                ('ncollection_account_reports.menu_scrap_analysis', None),
            ]),
            ('tax', [
                ('account_financial_report.menu_vat_report_wizard', 'VAT Report'),
                ('ncollection_account_reports.menu_report_tax_analysis', None),
                ('ncollection_account_reports.menu_report_uae_vat', 'UAE VAT 201 Return'),
            ]),
            ('management', [
                ('ncollection_account_reports.menu_report_profitability', None),
                ('ncollection_account_reports.menu_report_revenue_analysis', None),
                ('ncollection_account_reports.menu_report_expense_analysis', None),
                ('ncollection_account_reports.menu_report_cost_center', None),
                ('ncollection_account_reports.menu_report_profit_center', None),
                ('ncollection_account_reports.menu_report_department', None),
                ('ncollection_account_budget.menu_report_budget_actual', None),
                ('account.menu_action_analytic_reporting', None),
                ('mis_builder.mis_report_instance_view_menu', None),
                ('mis_builder.last_wizard_mis_report_instance_view_menu', None),
                ('crm.crm_opportunity_report_menu', 'Sales Pipeline'),
                ('crm.crm_opportunity_report_menu_lead', 'Lead Analysis'),
                ('crm.crm_activity_report_menu', 'Activity Analysis'),
                ('crm.crm_menu_forecast', 'Sales Forecast'),
                ('project.menu_project_report_task_analysis', 'Task Analysis'),
                ('project.rating_rating_menu_project', None),
                ('ncollection_project.menu_project_margins', 'Project Margins'),
                ('ncollection_project.menu_project_forecast_margins', 'Project Forecast Margins'),
            ]),
        ]

    @api.model
    def _nc_category_meta(self):
        """Display text, in the user's language (literals so they are translatable)."""
        _ = self.env._
        return {
            'financial': (_("Financial & Accounting"),
                          _("Statements, ledgers and account balances")),
            'receivables': (_("Receivables & Payables"),
                            _("Partner ledgers, statements and ageing")),
            'sales': (_("Sales"), _("Revenue by customer, product and salesperson")),
            'purchases': (_("Purchases"), _("Spend by supplier and product")),
            'inventory': (_("Inventory"), _("Stock levels, valuation and movements")),
            'tax': (_("Tax"), _("VAT returns and tax reporting")),
            'management': (_("Management & Analytics"),
                           _("Profitability, budgets and analytical views")),
        }

    # ------------------------------------------------------------------
    # Menu arrangement (data-level: idempotent, tolerant of absent modules)
    # ------------------------------------------------------------------
    # Purchase has one analysis menu where Sales has four. These two are the same
    # report grouped the way the Sales ones are; they are created from the
    # existing action (never a second report) and only when purchase is installed.
    _GROUPED_PURCHASE = (
        ('action_purchase_by_vendor', 'menu_purchase_by_vendor', 'Purchases by Supplier', 'partner_id'),
        ('action_purchase_by_product', 'menu_purchase_by_product', 'Purchases by Product', 'product_id'),
    )

    @api.model
    def _nc_ensure_grouped_menus(self):
        base = self.env.ref('purchase.purchase_report', raise_if_not_found=False)
        if not base or not base.action:
            return
        IMD = self.env['ir.model.data'].sudo()
        for action_name, menu_name, title, group in self._GROUPED_PURCHASE:
            existing = self.env.ref(
                'ncollection_account_reports.%s' % menu_name, raise_if_not_found=False)
            if existing:
                # menus created before they carried the base menu's groups
                if not existing.group_ids and base.group_ids:
                    existing.sudo().write({'group_ids': [(6, 0, base.group_ids.ids)]})
                continue
            context = dict(self._nc_eval_ctx(base.action.context), group_by=group)
            action = base.action.sudo().copy({'name': title, 'context': repr(context), 'path': False})
            menu = self.env['ir.ui.menu'].sudo().create({
                'name': title, 'parent_id': base.parent_id.id,
                'action': '%s,%s' % (action._name, action.id), 'sequence': 90,
                'group_ids': [(6, 0, base.group_ids.ids)]})
            for name, rec in ((action_name, action), (menu_name, menu)):
                IMD.create({'module': 'ncollection_account_reports', 'name': name,
                            'model': rec._name, 'res_id': rec.id, 'noupdate': True})

    @api.model
    def _nc_ensure_native_menus(self):
        """Create the hub-owned menus of ``_NATIVE_REPORT_MENUS`` (idempotent)."""
        IMD = self.env['ir.model.data'].sudo()
        for name, (action_xmlid, title, category, group_xmlids) in _NATIVE_REPORT_MENUS.items():
            if self.env.ref('ncollection_account_reports.%s' % name, raise_if_not_found=False):
                continue
            action = self.env.ref(action_xmlid, raise_if_not_found=False)
            parent = self.env.ref(
                'ncollection_account_reports.menu_nc_reports_%s' % category, raise_if_not_found=False)
            groups = self.env['res.groups']
            for group_xmlid in group_xmlids:
                groups |= self.env.ref(group_xmlid, raise_if_not_found=False) or groups.browse()
            if not action or not parent or not groups:
                continue        # the owning module (or its group) is not installed: nothing to show
            menu = self.env['ir.ui.menu'].sudo().create({
                'name': title, 'parent_id': parent.id, 'sequence': 95,
                'action': '%s,%s' % (action._name, action.id), 'group_ids': [(6, 0, groups.ids)]})
            IMD.create({'module': 'ncollection_account_reports', 'name': name,
                        'model': 'ir.ui.menu', 'res_id': menu.id, 'noupdate': True})

    @api.model
    def _nc_arrange_menus(self):
        """File every catalogued report under its category and hide what the
        native engine supersedes. Safe to run repeatedly: it writes only what
        differs, and does nothing for modules that are not installed.

        Run at every registry load (see ``ir.ui.menu._register_hook``) because
        upgrading the module that owns a menu (``-u sale``) resets that menu's
        parent to the one in its own data file.
        """
        Menu = self.env['ir.ui.menu'].sudo().with_context(active_test=False)
        changed = 0
        self._nc_ensure_grouped_menus()
        self._nc_ensure_native_menus()
        installed_langs = {code for code, _name in self.env['res.lang'].get_installed()}
        for key, entries in self._nc_catalog():
            category = self.env.ref(
                'ncollection_account_reports.menu_nc_reports_%s' % key,
                raise_if_not_found=False)
            if not category:
                continue
            for seq, (xmlid, new_name) in enumerate(entries, start=1):
                menu = self.env.ref(xmlid, raise_if_not_found=False)
                if not menu or menu._name != 'ir.ui.menu':
                    continue
                menu = Menu.browse(menu.id)
                vals = {}
                if menu.parent_id != category:
                    vals['parent_id'] = category.id
                if menu.sequence != seq * 10:
                    vals['sequence'] = seq * 10
                target = self._nc_curated_groups(xmlid) or self._nc_origin_groups(xmlid, menu)
                if target and set(menu.group_ids.ids) != set(target.ids):
                    vals['group_ids'] = [(6, 0, target.ids)]
                if not menu.active:
                    # A report we catalogued must be reachable; if an operator
                    # hid it on purpose they hide it via groups, not archiving.
                    vals['active'] = True
                if vals:
                    menu.write(vals)
                    changed += 1
                if new_name and menu.with_context(lang='en_US').name != new_name:
                    menu.with_context(lang='en_US').write({'name': new_name})
                    changed += 1
                english = new_name or menu.with_context(lang='en_US').name
                arabic = _ARABIC_NAMES.get(english)
                if arabic and _ARABIC_LANG in installed_langs \
                        and menu.with_context(lang=_ARABIC_LANG).name != arabic:
                    menu.update_field_translations('name', {_ARABIC_LANG: arabic})
                    changed += 1
        for xmlid in _SUPERSEDED_OCA_MENUS:
            menu = self.env.ref(xmlid, raise_if_not_found=False)
            if menu and menu.active:
                Menu.browse(menu.id).write({'active': False})
                changed += 1
        for xmlid in _FOLDER_MENUS:
            folder = self.env.ref(xmlid, raise_if_not_found=False)
            if folder and folder.active:
                folder = Menu.browse(folder.id)
                if not folder.child_id.filtered('active') and not folder.action:
                    folder.write({'active': False})
                    changed += 1
        if changed:
            _logger.info("ncollection_account_reports: re-filed %s report menu field(s)",
                         changed)
        return changed

    @api.model
    def _nc_harden_oca_wizards(self):
        """Restrict each OCA report wizard from "any internal user" to the accounting
        read-only group. Idempotent; a module that is not installed is skipped."""
        readonly = self.env.ref('account.group_account_readonly', raise_if_not_found=False)
        internal = self.env.ref('base.group_user', raise_if_not_found=False)
        if not readonly or not internal:
            return 0
        rows = self.env['ir.model.access'].sudo().search([
            ('model_id.model', 'in', list(_OCA_REPORT_WIZARDS)),
            ('group_id', '=', internal.id)])
        if rows:
            rows.write({'group_id': readonly.id})
            _logger.info("ncollection_account_reports: restricted %s OCA report wizard "
                         "access rule(s) to accounting read-only", len(rows))
        return len(rows)

    @api.model
    def _nc_curated_groups(self, xmlid):
        """The groups ``_REPORT_MENU_GROUPS`` names for this menu, resolved. Only the
        groups whose module is installed count; if none resolve the menu is left as
        its own module defined it (never widened to everyone by a missing module)."""
        groups = self.env['res.groups']
        for group_xmlid in _REPORT_MENU_GROUPS.get(xmlid, ()):
            group = self.env.ref(group_xmlid, raise_if_not_found=False)
            if group:
                groups |= group
        return groups

    @api.model
    def _nc_origin_groups(self, xmlid, menu):
        """Groups to carry onto a menu from the folder it was filed out of.
        Only when the menu has none of its own (its own groups, if any, were
        always part of the effective rule and stay)."""
        if menu.group_ids:
            return self.env['res.groups']
        folder_xmlid = _ORIGIN_FOLDER_BY_MODULE.get(xmlid.split('.')[0])
        folder = folder_xmlid and self.env.ref(folder_xmlid, raise_if_not_found=False)
        return folder.sudo().group_ids if folder else self.env['res.groups']

    @api.model
    def _nc_report_purposes(self):
        """One line on what each report is FOR (shown on the hub card). Literals,
        so they are translatable; a report without an entry simply shows none."""
        _ = self.env._
        p = 'ncollection_account_reports.menu_report_'
        return {
            p + 'trial_balance': _("Opening, movement and closing balance of every account for a period."),
            p + 'general_ledger': _("Every journal item by account, with a running balance."),
            p + 'balance_sheet': _("Assets, liabilities and equity as of a date, with comparison."),
            p + 'profit_loss': _("Income and expenses for a period, with comparison."),
            p + 'cash_flow': _("Cash movements by operating, investing and financing activity."),
            p + 'equity_changes': _("How equity moved over the period."),
            p + 'reference': _("Debit, credit and balance per account - the quickest check."),
            p + 'financial_summary': _("The key financial figures on one page."),
            'ncollection_account_assets.menu_report_asset_register':
                _("Fixed assets with depreciation and net book value."),
            'ncollection_account_closing.menu_report_deferred_expense':
                _("Bills spread over several months: recognised and still to come."),
            'ncollection_account_closing.menu_report_deferred_revenue':
                _("Invoices spread over several months: recognised and still to come."),
            'ncollection_account_closing.menu_report_journal_audit':
                _("Entries, totals, tax and missing numbers of each journal."),
            p + 'partner_ledger': _("Receivable and payable movements per customer or supplier."),
            p + 'partner_statement': _("A printable statement to send to a customer or supplier."),
            p + 'aged_partner': _("Outstanding receivables or payables, by age."),
            p + 'profitability': _("Revenue, cost and margin."),
            p + 'revenue_analysis': _("Where revenue comes from, with comparison."),
            p + 'expense_analysis': _("Where the money goes, with comparison."),
            p + 'cost_center': _("Results by cost centre."),
            p + 'profit_center': _("Results by profit centre."),
            p + 'department': _("Results by department."),
            p + 'budget_actual': _("Approved budget against actual, with variance."),
            p + 'uae_vat': _("The FTA VAT 201 return, box by box."),
            'ncollection_account_reports.menu_customer_payments': _(
                "Payments received from customers, by partner, journal and date."),
            'ncollection_account_reports.menu_vendor_payments': _(
                "Payments made to vendors, by partner, journal and date."),
            'ncollection_account_reports.menu_vendor_bill_analysis': _(
                "Supplier bills and credit notes by supplier, month and payment state."),
            'ncollection_account_reports.menu_vendor_on_time': _(
                "How reliably each vendor delivers on the promised date."),
            'ncollection_account_reports.menu_scrap_analysis': _(
                "Scrapped quantities and value, by product and reason."),
            'ncollection_account_reports.menu_quotations': _(
                "Quotations sent to customers, with status and amounts."),
            'ncollection_account_reports.menu_sales_orders': _(
                "Confirmed sales orders: customer, salesperson, amounts, delivery and invoice status."),
            'ncollection_account_reports.menu_orders_to_invoice': _(
                "Orders that are still waiting to be invoiced."),
            'ncollection_account_reports.menu_sales_order_lines': _(
                "Every sales order line with the quantities delivered and invoiced."),
            'ncollection_account_reports.menu_purchase_orders': _(
                "Purchase orders by vendor, with receipt and billing status."),
            'ncollection_account_reports.menu_rfq': _(
                "Requests for quotation waiting for a vendor reply or a confirmation."),
            'ncollection_account_reports.menu_purchase_order_lines': _(
                "Every purchase order line: product, quantity, price and receipt status."),
            'ncollection_account_reports.menu_receipts': _(
                "Incoming transfers from vendors: ready, waiting and late."),
            'ncollection_account_reports.menu_deliveries': _(
                "Outgoing transfers to customers: ready, waiting and late."),
            'ncollection_account_reports.menu_physical_inventory': _(
                "Count the stock on hand and apply inventory adjustments."),
            'ncollection_account_reports.menu_stock_by_location': _(
                "Stock on hand, reserved and available quantities by product and location."),
            'ncollection_account_reports.menu_replenishment': _(
                "Products below their reordering rules, with the quantity to order."),
            p + 'tax_analysis': _("Output and input tax by tax, tax account, customer, supplier or taxability."),
            'sale.menu_reporting_sales': _("Sales revenue and quantities over time."),
            'sale.menu_reporting_customer': _("Sales grouped by customer."),
            'sale.menu_reporting_product': _("Sales grouped by product."),
            'sale.menu_reporting_salespeople': _("Sales grouped by salesperson."),
            'account.menu_action_account_invoice_report_all': _("Invoiced amounts by period, partner and product."),
            'purchase.purchase_report': _("Purchase orders and spend over time."),
            'ncollection_account_reports.menu_purchase_by_vendor': _("Purchases grouped by vendor."),
            'ncollection_account_reports.menu_purchase_by_product': _("Purchases grouped by product."),
            'stock.menu_product_stock': _("Stock on hand by product and location."),
            'stock.menu_valuation': _("Value of the stock on hand."),
            'stock.stock_move_line_menu': _("Every stock movement, line by line."),
            'stock.stock_move_menu': _("Stock movements analysed by product, location and period."),
            'account.menu_action_analytic_reporting': _("Analytic items by account and plan."),
            'account_financial_report.menu_journal_ledger_wizard': _("Every entry of a journal, in order."),
            'account_financial_report.menu_open_items_wizard': _("Unreconciled items per partner at a date."),
            'account_financial_report.menu_vat_report_wizard': _("Tax base and tax amount per tax code."),
        }

    @api.model
    def _nc_report_badges(self, action):
        """What a user can DO with a report, as short labels - derived from the
        action, never declared: the viewer reports offer PDF, Excel and
        drill-down; Odoo's analysis views offer pivot, graph and export."""
        _ = self.env._
        if action._name == 'ir.actions.client' and 'report_viewer' in (action.tag or ''):
            return [_("PDF"), _("Excel"), _("Drill-down")]
        if action._name == 'ir.actions.server':
            return [_("List"), _("Export")]       # the native transfer / count / stock screens open a list
        modes = (getattr(action, 'view_mode', '') or '').split(',')
        badges = []
        if modes and modes[0] == 'list':
            badges.append(_("List"))
        if 'pivot' in modes:
            badges.append(_("Pivot"))
        if 'graph' in modes:
            badges.append(_("Graph"))
        if modes and badges:
            badges.append(_("Export"))
        return badges

    # ------------------------------------------------------------------
    # Landing page
    # ------------------------------------------------------------------
    @api.model
    def nc_report_catalog(self):
        """What the Reports hub renders: only reports THIS user may open.

        Visibility comes from Odoo's own menu filter (groups + the Ring 1 plan
        licensing ``ncollection_core`` adds), plus read access on the model the
        action opens — so a user never sees a card that ends in an access error.
        """
        meta = self._nc_category_meta()
        purposes = self._nc_report_purposes()
        Menu = self.env['ir.ui.menu']
        visible = Menu._visible_menu_ids(self.env.user.has_group('base.group_no_one'))
        categories = []
        for key, entries in self._nc_catalog():
            reports = []
            for xmlid, _new_name in entries:
                rec = self.env.ref(xmlid, raise_if_not_found=False)
                if not rec or rec._name != 'ir.ui.menu':
                    continue
                menu = rec.sudo()
                if not menu.active or menu.id not in visible or not menu.action:
                    continue
                if not self._nc_can_open(menu.action):
                    continue
                reports.append({
                    'menu_id': menu.id,
                    'xmlid': xmlid,
                    'name': menu.name,
                    'action_id': menu.action.id,
                    'action_type': menu.action._name,
                    'purpose': purposes.get(xmlid, ''),
                    'badges': self._nc_report_badges(menu.action),
                })
            if reports:
                name, description = meta[key]
                categories.append({
                    'key': key, 'name': name, 'description': description,
                    'icon': _CATEGORY_ICONS[key], 'reports': reports,
                })
        return {'categories': categories}

    @api.model
    def _nc_can_open(self, action):
        model = getattr(action, 'res_model', False)
        if action._name == 'ir.actions.server':
            model = action.model_id.model     # a card must not lead to an AccessError either
            if not model:
                return False                  # no model to check: fail closed, never open
        if action._name == 'ir.actions.client':
            model = (action.context and self._nc_eval_ctx(action.context)
                     .get('nc_report_model')) or False
        if not model or model not in self.env:
            return True   # server/URL/other action: Odoo's own menu filter decided
        # a report run CREATES its (private, transient) wizard, so that is the
        # right to test for the engine viewer; a plain action only needs read
        right = 'create' if action._name == 'ir.actions.client' else 'read'
        return self.env[model].has_access(right)

    @api.model
    def _nc_eval_ctx(self, text):
        from odoo.tools.safe_eval import safe_eval
        try:
            return safe_eval(text or '{}') or {}
        except Exception:  # noqa: BLE001 - a malformed context is just "no model"
            return {}

    # ------------------------------------------------------------------
    # Viewer
    # ------------------------------------------------------------------
    @api.model
    def _nc_engine_model(self, model):
        engine = type(self.env['ncollection.account.report'])
        Model = self.env.get(model)
        if Model is None or not isinstance(Model, engine) or Model._abstract:
            raise UserError(self.env._("This is not a financial report."))
        return Model

    @api.model
    def _nc_resolve_source(self, model):
        """The model that really computes ``model``: the native engine unless the
        report has an adapter AND the ``source`` parameter selects it AND the
        adapter module is installed. Anything else falls back to native - a
        misconfigured switch can never leave a report without an engine."""
        alt = ALTERNATIVE_SOURCES.get(model)
        if not alt or alt[0] not in self.env:
            return model
        chosen = self.env['ir.config_parameter'].sudo().get_param(
            SOURCE_PARAM_PREFIX + alt[1], 'native')
        return alt[0] if chosen == 'oca' else model

    @api.model
    def nc_report_run(self, model, filters=None):
        """Build the engine wizard for ``filters`` and return its rows.

        The wizard is the SAME object the PDF/XLSX exports read (returned id),
        so what the user sees is what they export. Access is the wizard's own:
        a user without the report's ACL gets the normal AccessError.
        """
        Model = self._nc_engine_model(self._nc_resolve_source(model))
        vals = self._nc_clean_filters(Model, filters or {})
        try:
            wizard = Model.create(vals)
            if wizard.company_id not in self.env.user.company_ids:
                raise AccessError(self.env._("You are not allowed to report on this company."))
            wizard = wizard._nc_in_own_company()
            columns = wizard._nc_columns_effective()
            rows = wizard._nc_display_lines(wizard._nc_compute_lines())
        except (UserError, ValidationError) as err:   # AccessError is a UserError
            if isinstance(err, AccessError):
                raise
            return {'error': str(err.args[0] if err.args else err)}
        return self._nc_payload(wizard, columns, rows)

    @api.model
    def _nc_filter_names(self, Model):
        """The filters a report offers: the shared ones it has, then any extra
        stored user field its wizard defines (Aged: receivable/payable and
        bucket size; asset register: profiles ...). Derived from the wizard, so
        a report that gains a filter shows it with no change here."""
        shared = [n for n in _SCALAR_FILTERS + _M2M_FILTERS if n in Model._fields]
        skip = set(shared) | set(models.MAGIC_COLUMNS) | {'display_name', 'id'}
        extras = [
            n for n, f in Model._fields.items()
            if n not in skip and f.store and not f.compute and not f.related
            and f.type in ('selection', 'integer', 'float', 'boolean', 'char',
                           'date', 'many2many')
        ]
        return shared + extras

    @api.model
    def nc_report_suggest(self, model, field_name, term='', company_id=None, exclude_ids=None, offset=0, limit=20,
                          scope=None):
        """Suggestions for a report's many2many filter (Journals, Accounts, Partners, and the extra many2many
        filters a report defines), INCLUDING an empty term: the picker lists what can be chosen as soon as it is
        focused. Runs as the user (ACL + record rules decide, no sudo), restricted to the report's company where the
        record carries one, so a multi-company user sees the journals / accounts of the company being reported.
        Returns {'records': [{id, name}], 'more': bool}."""
        Model = self._nc_engine_model(self._nc_resolve_source(model))
        Model.check_access('create')          # the same right running the report needs: no report, no suggestions
        if field_name not in self._nc_filter_names(Model):
            raise UserError(self.env._("Unknown filter."))
        field = Model._fields[field_name]
        if field.type != 'many2many':
            raise UserError(self.env._("Unknown filter."))
        Comodel = self.env[field.comodel_name]
        company_ids = self.env.user.company_ids.ids
        company = int(company_id) if company_id and int(company_id) in company_ids else self.env.company.id
        domain = []
        if 'company_ids' in Comodel._fields:                      # account.account (Odoo 19: shared accounts)
            domain.append(('company_ids', 'in', [company]))
        elif 'company_id' in Comodel._fields:
            domain.extend(['|', ('company_id', '=', False), ('company_id', '=', company)])
        if exclude_ids:
            domain.append(('id', 'not in', [int(i) for i in exclude_ids]))
        if Comodel._name == 'res.partner' and 'partner_scope' in Model._fields:
            domain += self._nc_partner_scope_domain(scope or Model._fields['partner_scope'].default(Model))
        limit = max(1, min(int(limit or 20), 80))
        offset = max(0, int(offset or 0))
        term = (term or '').strip()
        if term:
            found = Comodel.name_search(term, domain=domain, limit=offset + limit + 1)
            rows = [(rid, name) for rid, name in found][offset:]
        else:
            records = Comodel.search(domain, offset=offset, limit=limit + 1)
            rows = [(record.id, record.display_name) for record in records]
        more = len(rows) > limit                                  # one extra row was fetched to know this
        rows = rows[:limit]
        if Comodel._name == 'account.journal':                    # "Bank (BNK1)": the code tells two banks apart
            codes = {journal.id: journal.code for journal in Comodel.browse([rid for rid, _name in rows])}
            rows = [(rid, '%s (%s)' % (name, codes[rid]) if codes.get(rid) else name) for rid, name in rows]
        return {'records': [{'id': rid, 'name': name} for rid, name in rows], 'more': more}

    @api.model
    def _nc_partner_scope_domain(self, scope):
        """Partners eligible for a statement / partner-ledger Scope: Odoo's own customer / supplier ranks, on the
        partner or its commercial entity (a partner that is both qualifies for both)."""
        rank = {'receivable': 'customer_rank', 'payable': 'supplier_rank'}.get(scope)
        if not rank:
            return []
        return ['|', (rank, '>', 0), ('commercial_partner_id.%s' % rank, '>', 0)]

    @api.model
    def _nc_clean_filters(self, Model, filters):
        vals = {}
        for name in self._nc_filter_names(Model):
            if name not in filters:
                continue
            value = filters[name]
            field = Model._fields[name]
            if field.type == 'many2many':
                # Only records the user can SEE (ACL + record rules, as the user, no sudo): a forged id of another
                # company's journal / account / partner is dropped, never echoed back with its name.
                ids = [int(i) for i in (value or [])]
                if ids:
                    domain = [('id', 'in', ids)]
                    if field.comodel_name == 'res.partner' and 'partner_scope' in Model._fields:
                        # a partner picked for the OTHER scope never silently narrows this run
                        domain += self._nc_partner_scope_domain(
                            filters.get('partner_scope') or Model._fields['partner_scope'].default(Model))
                    ids = self.env[field.comodel_name].with_context(active_test=False).search(domain).ids
                vals[name] = [(6, 0, ids)]
            elif field.type == 'many2one':
                vals[name] = int(value) if value else False
            elif field.type == 'boolean':
                vals[name] = bool(value)
            elif field.type in ('integer', 'float'):
                vals[name] = field.convert_to_cache(value, Model) if value not in (None, '') else 0
            else:
                vals[name] = value or False
        return vals

    @api.model
    def _nc_payload(self, wizard, columns, rows):
        env = self.env
        currency = wizard.company_id.currency_id
        account_ids = {r['account_id'] for r in rows if r.get('account_id')}
        partner_ids = {r['partner_id'] for r in rows if r.get('partner_id')}
        accounts = {a.id: {'code': a.code or '', 'name': a.name}
                    for a in env['account.account'].browse(account_ids)}
        partners = {p.id: p.display_name
                    for p in env['res.partner'].browse(partner_ids)}
        fields_meta = []
        names = self._nc_filter_names(wizard)
        # each filter's own default, so the viewer can tell an ACTIVE advanced filter from an untouched one
        defaults = wizard.default_get([n for n in names if wizard._fields[n].type != 'many2many'])
        for name in names:
            field = wizard._fields[name]
            item = {'name': name, 'type': field.type,
                    'label': field.get_description(env, ['string'])['string']}
            if field.type == 'selection':
                item['options'] = [list(o) for o in
                                   field._description_selection(env)]
            if field.type in ('many2one', 'many2many'):
                item['relation'] = field.comodel_name
            if name in _SCALAR_FILTERS or name in _M2M_FILTERS:
                item['shared'] = True
            if name in defaults:
                item['default'] = defaults[name]
            fields_meta.append(item)
        values = {}
        for name in names:
            val = wizard[name]
            ftype = wizard._fields[name].type
            if ftype == 'many2many':
                values[name] = [{'id': r.id, 'name': r.display_name} for r in val]
            elif ftype == 'many2one':
                values[name] = val.id
            elif ftype in ('integer', 'float', 'boolean'):
                values[name] = val
            else:
                values[name] = str(val) if val else False
        target = dict(wizard._fields['target_move']._description_selection(env)) \
            if 'target_move' in wizard._fields else {}
        return {
            'wizard': {'model': wizard._name, 'id': wizard.id},
            'source': 'oca' if wizard._name in {a[0] for a in ALTERNATIVE_SOURCES.values()} else 'native',
            'title': wizard._nc_report_title(),
            # The Export menu shows XBRL for EVERY report: a download where a mapping exists, otherwise disabled with
            # the reason (never hidden, never a fake file).
            'xbrl_unavailable': self.env['ncollection.account.report.xbrl']._nc_unavailable_reason(wizard._name),
            'xbrl_profile': self.env['ncollection.account.report.xbrl']._nc_profile(wizard._name),
            'company': wizard.company_id.name,
            'currency': {'id': currency.id, 'symbol': currency.symbol,
                         'name': currency.name, 'position': currency.position,
                         'digits': currency.decimal_places},
            'period': {'from': str(wizard.date_from) if wizard.date_from else False,
                       'to': str(wizard.date_to) if wizard.date_to else False},
            'period_name': wizard._nc_period_label(wizard.date_from, wizard.date_to)
            if wizard.date_from and wizard.date_to else '',
            'target_move': target.get(wizard.target_move, '') if 'target_move' in wizard._fields else '',
            'detail': wizard._nc_has_row_detail(),
            'currency_note': wizard._nc_currency_note(),
            'unit': dict(zip(('factor', 'digits'), wizard._nc_unit())),
            'comparison': 'comparison_type' in wizard._fields and wizard._nc_supports_comparison(),
            'unposted': 'target_move' in wizard._fields and wizard._nc_has_unposted(),
            'notes': self._nc_notes_out(wizard, rows),
            'can_note': env['ncollection.report.note'].has_access('create'),
            'columns': columns,
            # Requirement 04: every column the report offers + where its arrangement is saved (Columns dialog)
            'all_columns': [{'key': c['key'], 'label': c['label']} for c in wizard._nc_columns()],
            'column_key': wizard._nc_column_key(),
            'rows': [dict(self._nc_row_out(r), note_key=wizard._nc_note_key(r)) for r in rows],
            'accounts': accounts,
            'partners': partners,
            'filters': fields_meta,
            'values': values,
        }

    @api.model
    def _nc_notes_out(self, wizard, rows):
        return [{'key': key, 'number': number, 'text': text}
                for key, (number, text) in wizard._nc_notes(rows).items()]

    @api.model
    def nc_report_note_save(self, model, wizard_id, line_key, text):
        """Write, change or (empty text) remove the note on one line, for the company of the run on the screen."""
        wizard = self._nc_engine_model(model).browse(int(wizard_id)).exists()
        if not wizard:
            raise UserError(self.env._("The report run expired — apply the filters again."))
        wizard.check_access('read')
        Note = self.env['ncollection.report.note']
        line_key, text = str(line_key or '')[:120], (text or '').strip()[:2000]
        note = Note.search([('company_id', '=', wizard.company_id.id), ('report_model', '=', wizard._name),
                            ('line_key', '=', line_key)], limit=1)
        if not text:
            note.unlink()
        elif note:
            note.text = text
        elif line_key:
            Note.create({'company_id': wizard.company_id.id, 'report_model': wizard._name, 'line_key': line_key,
                         'text': text})
        own = wizard._nc_in_own_company()
        return self._nc_notes_out(own, own._nc_display_lines(own._nc_compute_lines()))

    @api.model
    def nc_report_unposted(self, model, wizard_id):
        """The draft entries the report on the screen leaves out."""
        wizard = self._nc_engine_model(model).browse(int(wizard_id)).exists()
        if not wizard:
            raise UserError(self.env._("The report run expired — apply the filters again."))
        wizard.check_access('read')
        return {'type': 'ir.actions.act_window', 'name': self.env._("Unposted Entries"), 'res_model': 'account.move',
                'views': [[False, 'list'], [False, 'form']], 'domain': wizard._nc_unposted_domain(),
                'target': 'current'}

    @api.model
    def _nc_row_out(self, row):
        out = {}
        for key, value in row.items():
            out[key] = str(value) if hasattr(value, 'isoformat') else value
        return out

    @api.model
    def nc_report_detail(self, model, wizard_id, row_key):
        """Expand one summary row of the run the user is looking at."""
        Model = self._nc_engine_model(model)
        wizard = Model.browse(int(wizard_id)).exists()
        if wizard:
            # exists() skips record rules: without this a foreign run id would be
            # "found" and only fail later, in whatever route consumes it.
            wizard.check_access("read")
        if not wizard or not wizard._nc_has_row_detail():
            raise UserError(self.env._("The report run expired — apply the filters again."))
        return wizard._nc_in_own_company()._nc_row_detail(row_key)     # QA-B: same company as the run

    @api.model
    def nc_report_export(self, model, wizard_id, kind):
        """The wizard the user is LOOKING at, exported — never a re-run."""
        Model = self._nc_engine_model(model)
        wizard = Model.browse(int(wizard_id)).exists()
        if wizard:
            wizard.check_access("read")      # exists() skips record rules; see nc_report_detail
        if not wizard:
            raise UserError(self.env._("The report run expired — apply the filters again."))
        if kind == 'xbrl':
            reason = self.env['ncollection.account.report.xbrl']._nc_unavailable_reason(wizard._name)
            if reason:
                raise UserError(self.env._("XBRL is not available for %(report)s. %(reason)s",
                                           report=wizard._nc_report_title(), reason=reason))
            return wizard.action_export_xbrl()
        return wizard.action_export_pdf() if kind == 'pdf' else wizard.action_export_xlsx()


class IrUiMenu(models.Model):
    _inherit = 'ir.ui.menu'

    def _register_hook(self):
        result = super()._register_hook()
        service = self.env['ncollection.report.service']
        # Two independent steps: a failure arranging menus must not skip the
        # access hardening, nor the reverse. Neither may take the registry down
        # (a report filed in the wrong folder is cosmetic) -- log and finish.
        for step in (service._nc_arrange_menus, service._nc_harden_oca_wizards):
            try:
                with self.env.cr.savepoint():       # a SQL error must not poison the next step
                    step()
            except Exception:                               # pragma: no cover
                _logger.exception("ncollection_account_reports: %s failed", step.__name__)
        return result
