# Parcelly Runbook: Webhooks and API authentication

## Webhook deliveries failing with 401
Parcelly signs every webhook with the account's signing secret (header Parcelly-Signature).
Secrets are versioned (v1, v2, ...). When an admin rotates the secret in **Settings > Webhooks**, the
merchant endpoint must be updated with the new secret, otherwise verification fails and the endpoint
returns 401.
- Diagnose: get_logs shows signature mismatch and a secret version; get_config shows webhooks.secret_rotated_at.
- Fix: copy the current signing secret into the merchant endpoint, then click **Resend failed events** (events are retained 72h).

## API requests rejected with 401
- api_key_expired: live keys expire after 12 months. Generate a new key in **Settings > API Keys** and replace it in the integration. Old keys cannot be extended.
- api_key_revoked: a teammate revoked the key; check the audit log.

## 429 rate_limited
Limits per plan: Starter 60 rpm, Growth 600 rpm, Pro 3000 rpm.
Bursty syncs should use POST /v2/labels/batch (up to 100 labels per call) with exponential backoff, or upgrade the plan.
