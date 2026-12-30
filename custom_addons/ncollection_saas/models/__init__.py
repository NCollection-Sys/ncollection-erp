# -*- coding: utf-8 -*-
# Models for the SaaS admin/provisioning layer (Phase 2).
from . import saas_subprocess
from . import provisioning_job
from . import tenant
from . import subscription
from . import config_sync
# Must follow config_sync: it imports the master/derived key env-var names and
# derive_tenant_key from there.
from . import config_sync_rekey
# Must follow config_sync too: imports its bounded-read constants (#308).
from . import exchange_rate
from . import checkout
from . import domain
from . import tenant_domain
from . import backup
from . import fleet_migration
from . import fleet_migration_line
# #459: installing a plan's newly licensed modules into an EXISTING tenant DB.
# After provisioning_job (it imports CORE_TENANT_MODULES/PROVISION_CHANNEL from it).
from . import module_install
# #469: the deliberate, guarded path for localizing an EXISTING tenant DB.
# After module_install so the tenant model's SaaS extensions are all in place.
from . import tenant_localization
from . import res_config_settings
# Release compatibility: the platform's record of each tenant's release gate (before Company Entry, which reads it).
from . import tenant_release
# Platform administrator -> tenant entry ("Enter Company"): allow-list, one-time grant, Summary list.
from . import platform_entry
# Tenant Administration: a Platform Administrator manages a tenant's users through the tenant's service model.
from . import tenant_admin
# The platform's System Branding reaches every tenant over config-sync.
from . import system_branding_sync
# Delete Tenant: a disposable tenant removed for good (database, filestore, platform records), with an audit record.
from . import tenant_deletion
from . import settings_policy
# UAE e-invoicing: numbers only, read from each entitled tenant through the tenant-administration channel.
from . import einvoice_health
# UAE e-invoicing: the per-tenant switch on the tenant form (the gated override behind two buttons).
from . import einvoicing_switch
from . import einvoicing_sandbox
# The AI assistant: how much each company may use in a month, and what it used.
from . import ai_allowance
