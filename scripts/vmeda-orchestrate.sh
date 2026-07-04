#!/usr/bin/env bash
# VMEDA Orchestration — launch multiple mesh instances + Claude Code release pipeline
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BACKEND="$ROOT/backend"
INSTANCES="${VMEDA_MESH_INSTANCES:-3}"
PORT="${VMEDA_PORT:-8000}"

echo "╔══════════════════════════════════════════════════════════╗"
echo "║  IntelliTrade NEXUS — VMEDA Orchestration Launcher       ║"
echo "╚══════════════════════════════════════════════════════════╝"
echo ""
echo "  Mesh instances : $INSTANCES"
echo "  Backend port   : $PORT"
echo "  Node           : ${HOSTNAME:-local}"
echo ""

# ── Check deps ────────────────────────────────────────────────────────────────
if [ ! -d "$BACKEND/.venv" ]; then
  echo "▶ No venv found — running make setup..."
  make -C "$ROOT" setup
fi

export VMEDA_MESH_INSTANCES="$INSTANCES"

# ── Start backend with VMEDA coordinator ─────────────────────────────────────
echo "▶ Starting NEXUS backend with VMEDA coordinator ($INSTANCES mesh instances)..."
cd "$BACKEND"
exec ../backend/.venv/bin/uvicorn app.main:app \
  --reload \
  --host 0.0.0.0 \
  --port "$PORT"
