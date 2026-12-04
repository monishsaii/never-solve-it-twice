# Parcelly Runbook: Labels, carriers and tracking

## Label creation fails with 422
- parcel_dimensions_required: UPS and DHL Express require parcel dimensions. If the order has none, Parcelly uses
  **Settings > Shipping > Parcel defaults**. If labels.default_dimensions is null, set defaults or pass dimensions per order.
- invalid_weight: weight must be > 0.

## Tracking not updating
Parcelly polls carriers every 15 minutes using the merchant's carrier credentials.
- If get_logs shows auth_failed for a carrier, the stored credentials expired or were changed.
  Fix: reconnect the carrier in **Settings > Carriers**. Tracking backfills within 1 hour.

## Slow labels / timeouts
Check check_service_status for the account region. During an incident, share the status page link and incident id;
labels are queued and complete automatically. No account change is needed.
