#!/usr/bin/env bash
# IntelliTrade NEXUS — One-Touch Quickstart
# ──────────────────────────────────────────
#   ./quickstart.sh           → setup + launch local dev server
#   ./quickstart.sh deploy    → setup + deploy to Fly.io
#   ./quickstart.sh provision → provision Fly.io infra (run once per account)
set -euo pipefail

MODE="${1:-dev}"
BACKEND="backend"
VENV="$BACKEND/.venv"
PYTHON="$VENV/bin/python3"
PIP="$VENV/bin/pip"
UVICORN="$VENV/bin/uvicorn"
FLY_APP="intellitrade-nexus"

GREEN='\033[0;32m'; YELLOW='\033[1;33m'; RED='\033[0;31m'; NC='\033[0m'
log()  { echo -e "${GREEN}▶ $*${NC}"; }
warn() { echo -e "${YELLOW}⚠ $*${NC}"; }
die()  { echo -e "${RED}✗ $*${NC}" >&2; exit 1; }

# ── Prerequisites ─────────────────────────────────────────────────────────────
check_python() {
  if ! command -v python3 &>/dev/null; then
    die "python3 not found. Install Python 3.11+ from https://python.org"
  fi
  local ver
  ver=$(python3 -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')")
  local major minor
  major=$(echo "$ver" | cut -d. -f1)
  minor=$(echo "$ver" | cut -d. -f2)
  if [[ "$major" -lt 3 || ( "$major" -eq 3 && "$minor" -lt 11 ) ]]; then
    die "Python 3.11+ required (found $ver)"
  fi
  log "Python $ver ✓"
}

check_flyctl() {
  if ! command -v fly &>/dev/null; then
    warn "flyctl not found — installing..."
    if [[ "$OSTYPE" == "darwin"* ]]; then
      brew install flyctl 2>/dev/null || curl -L https://fly.io/install.sh | sh
    else
      curl -L https://fly.io/install.sh | sh
    fi
  fi
  fly auth whoami &>/dev/null || die "Not logged in to Fly.io. Run: fly auth login"
  log "flyctl authenticated ✓"
}

# ── Setup ─────────────────────────────────────────────────────────────────────
setup() {
  log "Setting up IntelliTrade NEXUS..."

  check_python

  if [[ ! -d "$VENV" ]]; then
    log "Creating Python virtual environment..."
    python3 -m venv "$VENV"
  fi

  log "Installing dependencies..."
  "$PIP" install --upgrade pip -q
  "$PIP" install -r "$BACKEND/requirements.txt" -q

  if [[ ! -f "$BACKEND/.env" ]]; then
    cp "$BACKEND/.env.example" "$BACKEND/.env"
    warn "Created backend/.env — open it and add your ANTHROPIC_API_KEY before starting"
    echo ""
    echo "  Required:"
    echo "    ANTHROPIC_API_KEY=sk-ant-...   (console.anthropic.com)"
    echo ""
    echo "  Optional (falls back to yfinance / disables features):"
    echo "    POLYGON_API_KEY    — live options tape"
    echo "    UNUSUAL_WHALES_KEY — sweep/dark pool feed"
    echo "    APPLE_TEAM_ID      — Apple Sign-In + APNs push"
    echo ""
    if [[ "$MODE" == "dev" ]]; then
      read -rp "Press Enter after editing backend/.env to continue..." _
    fi
  fi

  log "Setup complete ✓"
}

# ── Local dev ─────────────────────────────────────────────────────────────────
run_dev() {
  setup
  echo ""
  log "Starting NEXUS API on http://localhost:8000"
  log "  Swagger docs: http://localhost:8000/docs"
  log "  WebSocket:    ws://localhost:8000/ws"
  echo ""
  log "Press Ctrl+C to stop"
  echo ""
  cd "$BACKEND"
  "../$UVICORN" app.main:app \
    --reload \
    --host 0.0.0.0 \
    --port 8000 \
    --log-level info
}

# ── Provision Fly.io (run once) ───────────────────────────────────────────────
run_provision() {
  check_flyctl
  log "Provisioning Fly.io infrastructure..."
  bash "$BACKEND/scripts/setup-fly.sh"
}

# ── Deploy to Fly.io ─────────────────────────────────────────────────────────
run_deploy() {
  setup
  check_flyctl
  log "Deploying to Fly.io ($FLY_APP)..."
  cd "$BACKEND"
  fly deploy --remote-only --app "$FLY_APP"
  echo ""
  log "Deployed → https://${FLY_APP}.fly.dev ✓"
  echo ""
  log "Next: deploy the Cloudflare Worker"
  echo "  cd cloudflare && wrangler deploy"
}

# ── Route ─────────────────────────────────────────────────────────────────────
echo ""
echo "╔══════════════════════════════════════════════════╗"
echo "║   IntelliTrade NEXUS — Quickstart                ║"
echo "╚══════════════════════════════════════════════════╝"
echo ""

case "$MODE" in
  dev)       run_dev ;;
  deploy)    run_deploy ;;
  provision) run_provision ;;
  *)         die "Unknown mode '$MODE'. Usage: ./quickstart.sh [dev|deploy|provision]" ;;
esac
