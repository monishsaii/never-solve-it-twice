"""Generate the synthetic Parcelly support world: accounts, diagnostics, tickets and ground truth.

Deterministic (seeded). Writes data/world.json, data/tickets.jsonl, data/ground_truth.json.
Parcelly is a fictional shipping-label / tracking SaaS for online merchants.
"""
from __future__ import annotations

import json
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
rng = random.Random(42)

# --------------------------------------------------------------------------- root causes
# human_only: the fix is not derivable from tools or the KB -> must be escalated the first time.
ROOT_CAUSES = {
    "RC01": dict(
        title="Webhook signing secret rotated, merchant endpoint still uses old secret",
        human_only=False,
        log="webhook delivery failed: 401 signature mismatch (secret version v2, endpoint verified with v1)",
        config={"webhooks": {"secret_version": "v2", "secret_rotated_at": "2026-11-28T09:12:00Z"}},
        fix="Copy the new signing secret from Settings > Webhooks into the merchant endpoint, then use 'Resend failed events'.",
        keywords=["secret"],
    ),
    "RC02": dict(
        title="API key expired",
        human_only=False,
        log="api request rejected: 401 api_key_expired (key pk_live_****, expired 2026-11-30)",
        config={"api_key": {"status": "expired", "expires_at": "2026-11-30"}},
        fix="Generate a new API key in Settings > API Keys and replace the expired key in the merchant integration.",
        keywords=["api key", "expired"],
    ),
    "RC03": dict(
        title="Default parcel dimensions missing for UPS labels",
        human_only=False,
        log="label create failed: 422 parcel_dimensions_required (carrier=ups, default_dimensions=null)",
        config={"labels": {"default_dimensions": None, "carrier": "ups"}},
        fix="Set default parcel dimensions in Settings > Shipping > Parcel defaults (or pass dimensions per order).",
        keywords=["dimension"],
    ),
    "RC04": dict(
        title="Starter-plan rate limit exceeded by bursty order sync",
        human_only=False,
        log="api request throttled: 429 rate_limited (plan=starter, limit=60 rpm, observed=340 rpm)",
        config={"plan": "starter", "rate_limit_rpm": 60},
        fix="Switch the sync to the /v2/labels/batch endpoint with exponential backoff, or upgrade to the Growth plan (600 rpm).",
        keywords=["batch", "rate limit"],
    ),
    "RC05": dict(
        title="DHL carrier credentials expired, tracking not refreshing",
        human_only=False,
        log="tracking poll failed: carrier=dhl auth_failed (credentials expired)",
        config={"carriers": {"dhl": {"status": "auth_failed"}, "ups": {"status": "ok"}}},
        fix="Reconnect the DHL carrier account in Settings > Carriers; tracking backfills within 1 hour.",
        keywords=["reconnect", "dhl"],
    ),
    "RC06": dict(
        title="Warehouse timezone left as UTC, pickups booked for wrong day",
        human_only=False,
        log="pickup scheduled: 2026-12-02T23:30:00Z (warehouse timezone=UTC, cutoff=17:00 local)",
        config={"warehouse": {"timezone": "UTC", "location": "Sydney, AU"}},
        fix="Set the warehouse timezone in Settings > Locations to the warehouse's local timezone and rebook affected pickups.",
        keywords=["timezone"],
    ),
    "RC07": dict(
        title="Strict address validation holds international orders",
        human_only=False,
        log="order held: address_unverified (validation_mode=strict, country=DE)",
        config={"address_validation": {"mode": "strict"}},
        fix="Change address validation from 'strict' to 'suggest' in Settings > Addresses and release held orders.",
        keywords=["suggest", "validation"],
    ),
    "RC08": dict(
        title="SSO fails due to identity-provider clock skew",
        human_only=True,
        log="sso login failed: saml_error (code=SAML-17)",
        config={"sso": {"enabled": True, "provider": "okta-like"}},
        fix="SAML-17 means the IdP clock is ahead of Parcelly: set 'Allowed clock skew' to 120s in Settings > Security > SSO and ask the customer to sync their IdP NTP.",
        keywords=["clock skew"],
    ),
    "RC09": dict(
        title="Bulk CSV import fails because Excel adds a UTF-8 BOM",
        human_only=True,
        log="bulk import rejected: unknown column 'order_id' (row 1)",
        config={"imports": {"last_file": "orders_export.csv", "encoding": "utf-8"}},
        fix="The file has a UTF-8 BOM from Excel: re-save as 'CSV UTF-8 (no BOM)' or tick 'Strip BOM' in the import dialog.",
        keywords=["bom"],
    ),
    "RC10": dict(
        title="EU region degraded (incident INC-2291)",
        human_only=False,
        log="label create slow: upstream timeout (region=eu-west, p95=14s)",
        config={"region": "eu-west"},
        fix="Known incident INC-2291 in eu-west: share the status page, no account change needed; labels queue and complete automatically.",
        keywords=["inc-2291"],
    ),
    "RC11": dict(
        title="Shopify app missing read_fulfillments scope after update",
        human_only=False,
        log="shopify sync failed: 403 missing_scope (required=read_fulfillments)",
        config={"integrations": {"shopify": {"scopes": ["read_orders", "write_orders"]}}},
        fix="Reauthorize the Parcelly Shopify app so it is granted the new read_fulfillments scope, then trigger 'Resync orders'.",
        keywords=["reauthorize", "scope"],
    ),
    "RC12": dict(
        title="Billing currency locked after first invoice",
        human_only=True,
        log="",
        config={"billing": {"currency": "USD", "country": "GB"}},
        fix="Billing currency is locked after the first invoice; open a billing-migration request (form BILL-CUR) so finance switches it from the next cycle.",
        keywords=["bill-cur", "currency"],
    ),
}

# --------------------------------------------------------------------------- ticket phrasings
PHRASES = {
    "RC01": [
        "Our webhooks stopped arriving yesterday. Our endpoint returns 401 for every Parcelly event. Nothing changed on our side.",
        "Hi, we're not receiving shipment.updated webhooks anymore since last week. Our logs show signature verification failing.",
        "Webhook events are all failing with unauthorized errors. Can you check?",
        "Since Friday none of the tracking webhooks reach our server, verification keeps rejecting them.",
        "Your webhooks broke our order status updates — every delivery attempt gets a 401.",
    ],
    "RC02": [
        "All our API calls suddenly return 401. Was something revoked?",
        "Integration down! Our label requests are being rejected as unauthorized since this morning.",
        "We get 'unauthorized' on every request to the Parcelly API from our ERP.",
        "Our nightly script that creates labels started failing with auth errors on Dec 1.",
    ],
    "RC03": [
        "Creating UPS labels fails with a 422 error. FedEx works fine.",
        "Can't print labels for UPS — the API says something about parcel dimensions.",
        "Label generation broken for UPS shipments only, error 422.",
        "Every UPS label fails, other carriers are OK. Help!",
    ],
    "RC04": [
        "During our flash sale label creation started failing with 429 errors.",
        "We're getting 'too many requests' when syncing orders in bulk.",
        "Order sync randomly fails in the morning peak, lots of 429 responses.",
    ],
    "RC05": [
        "Tracking for DHL parcels has been stuck at 'label created' for 3 days.",
        "DHL tracking isn't updating, customers are complaining. UPS tracking looks fine.",
        "Our DHL shipments show no tracking events at all since Monday.",
        "Tracking status frozen for all DHL packages.",
    ],
    "RC06": [
        "Pickups are being booked for the wrong day — courier comes a day late.",
        "Why does Parcelly schedule our pickups for tomorrow when we book before cutoff?",
        "Courier pickups are always off by a day for our Sydney warehouse.",
    ],
    "RC07": [
        "A lot of our German orders are stuck in 'address unverified'.",
        "International orders keep getting held for address verification even though the addresses are correct.",
        "Orders to the EU are on hold, status says address_unverified.",
    ],
    "RC08": [
        "Our team can't log in with SSO, we get error SAML-17.",
        "SSO login broken: 'saml_error SAML-17'. Password login is disabled for us.",
        "Single sign-on fails for everyone in our org with code SAML-17.",
    ],
    "RC09": [
        "Bulk import says unknown column 'order_id' but the column is definitely there.",
        "CSV upload fails on row 1 complaining about order_id. We exported the file from Excel.",
        "Import of orders CSV is rejected: unknown column order_id. Header looks right to me.",
    ],
    "RC10": [
        "Labels are taking forever to generate in the EU, sometimes timing out.",
        "Label creation is extremely slow right now, is something down?",
        "We're seeing timeouts on label creation from our Frankfurt account.",
    ],
    "RC11": [
        "Shopify orders stopped syncing into Parcelly after we updated the app.",
        "New Shopify orders don't show up in Parcelly anymore.",
        "Shopify sync is failing with a permission error.",
    ],
    "RC12": [
        "Our invoices are in USD but we are a UK company, please switch to GBP.",
        "Can you change our billing currency to GBP? Invoices keep coming in dollars.",
    ],
}

COUNTS = {"RC01": 5, "RC02": 4, "RC03": 4, "RC04": 3, "RC05": 4, "RC06": 3, "RC07": 3,
          "RC08": 3, "RC09": 3, "RC10": 3, "RC11": 3, "RC12": 2}

COMPANIES = [
    "Bloom & Twig", "Northwind Coffee", "Pixel Socks", "Kettle Supply", "Aurora Candles", "Fjord Outdoor",
    "Mango Leaf Tea", "Brightline Books", "Copper Hen", "Velvet Moss", "Tidewater Goods", "Orbit Toys",
    "Saffron Spice Co", "Little Atlas", "Granite Gear", "Willow Ceramics", "Lumen Lighting", "Paper Crane",
    "Harbor Hats", "Quill & Ink", "Ember Knives", "Sprout Kids", "Cedar Soap", "Nimbus Audio",
    "Basil Bakery", "Ridge Bikes", "Cobalt Prints", "Juniper Jewelry", "Maple Pantry", "Starling Shoes",
    "Atlas Maps", "Dune Surf", "Fable Games", "Hazel Home", "Indigo Denim", "Kiln Studio",
    "Lark Pet Supply", "Meadow Honey", "Nova Fitness", "Opal Skincare",
]

HEALTHY_LOGS = [
    "label create ok: carrier=fedex",
    "tracking poll ok: carrier=ups",
    "webhook delivered: 200 shipment.updated",
    "api request ok: GET /v2/shipments",
]


def build():
    # Ticket order: first occurrences of every RC spread over the first ~half, repeats later.
    seq: list[str] = []
    pools = {rc: n for rc, n in COUNTS.items()}
    firsts = list(COUNTS)
    rng.shuffle(firsts)
    seq.extend(firsts[:6])
    remaining = [rc for rc in COUNTS for _ in range(COUNTS[rc] - 1)] + firsts[6:]
    rng.shuffle(remaining)
    # make sure the late "first" occurrences come before their own repeats
    out = list(seq)
    seen = set(seq)
    for rc in remaining:
        out.append(rc)
        seen.add(rc)
    # fix ordering: ensure each rc's first appearance precedes others (it does by construction of list order)
    assert len(out) == sum(pools.values()) == 40

    accounts, tickets, truth = {}, [], {}
    occ: dict[str, int] = {}
    for i, rc in enumerate(out):
        spec = ROOT_CAUSES[rc]
        occ[rc] = occ.get(rc, 0) + 1
        acc = f"ACC-{1001 + i}"
        tid = f"T-{2001 + i}"
        logs = rng.sample(HEALTHY_LOGS, 2)
        if spec["log"]:
            logs.insert(rng.randint(0, 2), spec["log"])
        accounts[acc] = {
            "account_id": acc,
            "company": COMPANIES[i],
            "plan": spec["config"].get("plan", rng.choice(["growth", "pro"])),
            "region": spec["config"].get("region", rng.choice(["us-east", "ap-south"])),
            "config": {k: v for k, v in spec["config"].items() if k not in ("plan", "region")},
            "logs": logs,
        }
        text = PHRASES[rc][(occ[rc] - 1) % len(PHRASES[rc])]
        tickets.append({
            "ticket_id": tid,
            "account_id": acc,
            "company": COMPANIES[i],
            "channel": rng.choice(["email", "chat", "web form"]),
            "subject": text.split(".")[0][:70],
            "body": text,
        })
        truth[tid] = {"root_cause": rc, "occurrence": occ[rc], "title": spec["title"],
                      "fix": spec["fix"], "keywords": spec["keywords"], "human_only": spec["human_only"]}

    world = {
        "service_status": {
            "us-east": {"status": "operational"},
            "ap-south": {"status": "operational"},
            "eu-west": {"status": "degraded", "incident": "INC-2291",
                        "summary": "Elevated label-creation latency in eu-west; mitigation in progress."},
        },
        "accounts": accounts,
    }
    DATA.mkdir(exist_ok=True)
    (DATA / "world.json").write_text(json.dumps(world, indent=2), encoding="utf-8")
    (DATA / "tickets.jsonl").write_text("\n".join(json.dumps(t) for t in tickets) + "\n", encoding="utf-8")
    (DATA / "ground_truth.json").write_text(json.dumps(truth, indent=2), encoding="utf-8")
    (DATA / "root_causes.json").write_text(json.dumps(ROOT_CAUSES, indent=2), encoding="utf-8")
    print(f"{len(tickets)} tickets, {len(ROOT_CAUSES)} root causes, "
          f"{sum(1 for t in truth.values() if t['occurrence'] > 1)} repeats")
    print("order:", " ".join(out))


if __name__ == "__main__":
    build()
