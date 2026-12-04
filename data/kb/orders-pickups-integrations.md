# Parcelly Runbook: Orders, pickups and integrations

## Pickups booked for the wrong day
Pickup cutoffs are evaluated in the warehouse timezone (**Settings > Locations**). New locations default to UTC.
If the warehouse is far from UTC, bookings before the local cutoff land on the next day.
Fix: set the location's local timezone and rebook affected pickups.

## Orders held as address_unverified
Address validation modes: strict (hold anything not exactly matched), suggest (auto-correct and ship), off.
Strict mode holds many international addresses. Recommend suggest in **Settings > Addresses**, then release held orders.

## Shopify orders not syncing
After Parcelly app updates Shopify may require new scopes. 403 missing_scope in the logs means the merchant must
**reauthorize** the Parcelly app in Shopify admin, then click **Resync orders**.

## Bulk CSV import
Required columns: order_id, name, address1, city, postal_code, country, weight_g. Max 10,000 rows.
