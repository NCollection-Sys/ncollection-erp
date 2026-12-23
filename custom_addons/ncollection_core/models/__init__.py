# -*- coding: utf-8 -*-
# Models for ncollection_core land here over Phase 1
# (P1-T08 roles, P1-T09 workspace config, P1-T10 license enforcement,
#  P1-T11 apps/settings stripping, P1-T12 owner workspace settings).
from . import workspace_config
from . import ir_ui_menu
# #459: module management belongs to the platform, never to the tenant.
from . import ir_module
# Code-versus-database drift: why a valid code change can answer HTTP 500 (REGRESSIONS.md R-012b / R-037).
from . import schema_drift
from . import license_enforcement
from . import ir_http
from . import subscription_gate
from . import res_groups
from . import duplicate_mixin
from . import attachment_mixin
from . import document_print_mixin
from . import partner_roles_mixin
from . import platform_entry
from . import role
from . import permission_profile
from . import role_assignment
from . import res_users
from . import res_users_admin
from . import admin_service
from . import canonical_host
from . import res_users_apikeys
from . import launcher_app
# #374 the financial-data role gate, shared by ncollection_account_dashboard
# and ncollection_ai so the rule has ONE definition rather than two that drift.
from . import financial_gate
# Tenant-side config-sync credential installer — shared by the provisioning seed
# and the #221 re-key job so the security-critical apikey write has ONE home.
from . import config_sync_key
# P1-T17 customer dashboard — self-contained subtree, see dashboard/__init__.py
from . import dashboard
# P4-T01 aggregation engine — self-contained subtree, see aggregation/__init__.py
from . import aggregation
# P4-T02 operational KPIs — self-contained subtree, see kpi/__init__.py
from . import kpi
# P8-T10 error telemetry & structured incident logging (Issue #444)
from . import error_log
from . import screen_title
from . import res_partner_website
from . import res_company_delegation
from . import res_partner_duplicate
from . import label_override
from . import settings_policy
from . import list_column_pref
from . import module_settings
from . import settings_unified
from . import settings_coverage
from . import export_permission
from . import properties_definition
from . import order_line_pricing
from . import document_print_setting
from . import order_form_mixin
