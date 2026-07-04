#!/usr/bin/env bash
# VMEDA Release Pipeline — system, iOS, web, macOS via Claude Code automation
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
API="${NEXUS_API_URL:-http://localhost:8000}"
TOKEN="${NEXUS_AUTH_TOKEN:-}"

echo "╔══════════════════════════════════════════════════════════╗"
echo "║  VMEDA Multi-Platform Release Pipeline                   ║"
echo "╚══════════════════════════════════════════════════════════╝"
echo ""
echo "  Targets: backend → ios → web → macos"
echo "  API     : $API"
echo ""

# ── Option A: Direct Claude Code (no auth needed) ─────────────────────────────
if command -v claude >/dev/null 2>&1; then
  echo "▶ Running release pipeline via Claude Code CLI..."
  claude -p "$(cat <<'PROMPT'
Run the IntelliTrade NEXUS VMEDA multi-platform release pipeline in order:

1. BACKEND: cd ~/Developer/IntelliTrade-nexus/backend && pytest tests/ -x -q (if tests exist)
2. BACKEND: flyctl deploy --remote-only (if flyctl available and logged in)
3. iOS: xcodebuild -scheme "IntelliTrade iOS" -destination "generic/platform=iOS" build (in ~/Developer/IntelliTrade)
4. WEB: npm install && npm run build (in the intellitrade web PWA project)
5. macOS: xcodebuild -scheme IntelliTrade -destination "generic/platform=macOS" build

Report success/failure for each step. Stop on critical failures.
PROMPT
)" --print
  exit $?
fi

# ── Option B: Trigger via NEXUS API ───────────────────────────────────────────
echo "▶ Claude Code CLI not found — triggering via NEXUS API..."
AUTH_HEADER=""
if [ -n "$TOKEN" ]; then
  AUTH_HEADER="-H Authorization: Bearer $TOKEN"
fi

curl -sf -X POST "$API/vmeda/release" \
  $AUTH_HEADER \
  -H "Content-Type: application/json" \
  -d '{"platforms":["backend","ios","web","macos"]}' | python3 -m json.tool

echo ""
echo "▶ Pipeline started. Poll status:"
echo "  curl $API/vmeda/status $AUTH_HEADER"
