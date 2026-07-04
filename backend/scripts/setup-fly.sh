#!/usr/bin/env bash
# IntelliTrade NEXUS — One-time Fly.io provisioning
# Run once: bash scripts/setup-fly.sh
# Requires: flyctl authenticated (fly auth login)
set -euo pipefail

APP="intellitrade-nexus"
REGION="iad"
ORG="personal"

echo "▶ Provisioning IntelliTrade NEXUS on Fly.io ($REGION)..."
echo ""

# ── 1. Create app ─────────────────────────────────────────────────────────────
if fly apps list | grep -q "^$APP"; then
  echo "  ✓ App '$APP' already exists"
else
  fly apps create "$APP" --org "$ORG"
  echo "  ✓ App created"
fi

# ── 2. Fly Volume for ML models (1 GB) ───────────────────────────────────────
echo "▶ Creating volume for ML model artifacts..."
fly volumes create ml_models \
  --app "$APP" \
  --region "$REGION" \
  --size 1 \
  --count 1 2>/dev/null || echo "  ✓ Volume already exists"

# ── 3. Fly Managed Postgres ───────────────────────────────────────────────────
echo "▶ Provisioning Fly Postgres..."
DB_APP="${APP}-db"
if ! fly postgres list 2>/dev/null | grep -q "$DB_APP"; then
  fly postgres create \
    --name "$DB_APP" \
    --region "$REGION" \
    --vm-size "shared-cpu-1x" \
    --volume-size 10 \
    --initial-cluster-size 1
  echo "  ✓ Postgres cluster created"
else
  echo "  ✓ Postgres cluster already exists"
fi
fly postgres attach "$DB_APP" --app "$APP" 2>/dev/null || echo "  ✓ Postgres already attached"

# ── 4. Upstash Redis (Fly Redis extension) ────────────────────────────────────
echo "▶ Provisioning Redis (Upstash)..."
fly ext redis create \
  --name "${APP}-redis" \
  --region "$REGION" \
  --plan free \
  --app "$APP" 2>/dev/null || echo "  ✓ Redis already provisioned"

# ── 5. Secrets ────────────────────────────────────────────────────────────────
echo ""
echo "▶ Setting secrets (press Enter to skip optional keys)..."

prompt_secret() {
  local name="$1" hint="$2" required="${3:-false}"
  while true; do
    read -rsp "  $name ($hint): " val; echo ""
    if [[ -n "$val" ]]; then
      echo "$name=$val"
      return
    elif [[ "$required" == "true" ]]; then
      echo "  ⚠ $name is required" >&2
    else
      return
    fi
  done
}

# Collect secrets
ANTHROPIC=$(prompt_secret "ANTHROPIC_API_KEY" "sk-ant-..." "true")
SECRET=$(prompt_secret "SECRET_KEY" "32+ random chars" "true")
POLYGON=$(prompt_secret "POLYGON_API_KEY" "optional, falls back to yfinance" "false")
UW_KEY=$(prompt_secret "UNUSUAL_WHALES_KEY" "optional" "false")
APPLE_TEAM=$(prompt_secret "APPLE_TEAM_ID" "optional, for Apple Sign-In" "false")
APPLE_KEY_ID=$(prompt_secret "APPLE_KEY_ID" "optional" "false")
APPLE_PK=$(prompt_secret "APPLE_PRIVATE_KEY" "optional (paste p8 contents)" "false")
SCHWAB_ID=$(prompt_secret "SCHWAB_CLIENT_ID" "optional" "false")
SCHWAB_SEC=$(prompt_secret "SCHWAB_CLIENT_SECRET" "optional" "false")

# Build fly secrets set arguments (skip empty)
SECRETS=()
[[ -n "$ANTHROPIC" ]] && SECRETS+=("$ANTHROPIC")
[[ -n "$SECRET"    ]] && SECRETS+=("$SECRET")
[[ -n "$POLYGON"   ]] && SECRETS+=("$POLYGON")
[[ -n "$UW_KEY"    ]] && SECRETS+=("$UW_KEY")
[[ -n "$APPLE_TEAM"   ]] && SECRETS+=("$APPLE_TEAM")
[[ -n "$APPLE_KEY_ID" ]] && SECRETS+=("$APPLE_KEY_ID")
[[ -n "$APPLE_PK"     ]] && SECRETS+=("$APPLE_PK")
[[ -n "$SCHWAB_ID"    ]] && SECRETS+=("$SCHWAB_ID")
[[ -n "$SCHWAB_SEC"   ]] && SECRETS+=("$SCHWAB_SEC")

if [[ ${#SECRETS[@]} -gt 0 ]]; then
  fly secrets set "${SECRETS[@]}" --app "$APP"
  echo "  ✓ Secrets stored in Fly vault"
fi

# ── 6. Summary ────────────────────────────────────────────────────────────────
echo ""
echo "╔══════════════════════════════════════════════════════════╗"
echo "║  IntelliTrade NEXUS — Fly.io provisioning complete       ║"
echo "╠══════════════════════════════════════════════════════════╣"
echo "║  App:      https://${APP}.fly.dev                        ║"
echo "║  Database: Fly Postgres (${DB_APP})                      ║"
echo "║  Cache:    Upstash Redis (${APP}-redis)                  ║"
echo "║                                                          ║"
echo "║  Next steps:                                             ║"
echo "║  1. cd backend && flyctl deploy --remote-only            ║"
echo "║  2. Point api.intellitrade.app CNAME → ${APP}.fly.dev   ║"
echo "║  3. Enable Cloudflare proxy (orange cloud)               ║"
echo "║  4. Deploy Cloudflare Worker: wrangler deploy            ║"
echo "╚══════════════════════════════════════════════════════════╝"
