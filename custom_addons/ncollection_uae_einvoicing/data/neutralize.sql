-- a neutralized copy never speaks for the company: production must be confirmed again, webhooks switched on again
UPDATE ncollection_einvoice_provider
   SET nc_live_key = NULL, nc_live_confirmed_at = NULL, nc_live_confirmed_by = NULL, nc_webhook_enabled = false;
-- and no route is trusted: an activation administrator confirms the database first. A backup taken before the version
-- with several providers has no such table yet; its records are taken over with production not confirmed
DO $$
BEGIN
    IF to_regclass('ncollection_einvoice_route') IS NOT NULL THEN
        UPDATE ncollection_einvoice_route SET tenant_key = NULL;
    END IF;
END $$;
