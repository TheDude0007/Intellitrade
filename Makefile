# IntelliTrade NEXUS — One-Touch Developer Makefile
# ─────────────────────────────────────────────────
#   make setup      Install deps + copy .env (first time)
#   make dev        Start local dev server (http://localhost:8000)
#   make provision  Provision Fly.io infra (run once per account)
#   make deploy     Deploy to Fly.io (push latest build)
#   make logs       Stream live Fly.io logs
#   make shell      SSH into running Fly.io machine
#   make cloudflare Deploy Cloudflare Worker
#   make clean      Remove venv + compiled files

BACKEND   := backend
VENV      := $(BACKEND)/.venv
PYTHON    := $(VENV)/bin/python3
PIP       := $(VENV)/bin/pip
UVICORN   := $(VENV)/bin/uvicorn
FLY_APP   := intellitrade-nexus

.DEFAULT_GOAL := help

.PHONY: help setup dev provision deploy logs shell cloudflare clean check-fly vmeda vmeda-release vmeda-status

# ── Help ─────────────────────────────────────────────────────────────────────
help:
	@echo ""
	@echo "  IntelliTrade NEXUS — Developer Commands"
	@echo ""
	@echo "  make setup       Install Python deps + copy .env template (first run)"
	@echo "  make dev         Launch local server  →  http://localhost:8000/docs"
	@echo "  make provision   Provision Fly.io app, Postgres, Redis (run once)"
	@echo "  make deploy      Build + deploy to Fly.io"
	@echo "  make logs        Stream live Fly.io logs"
	@echo "  make shell       SSH into Fly.io machine"
	@echo "  make cloudflare  Deploy Cloudflare edge Worker"
	@echo "  make vmeda       Start VMEDA orchestration (multi-instance mesh)"
	@echo "  make vmeda-release  Run multi-platform release pipeline"
	@echo "  make vmeda-status   Show VMEDA layer status"
	@echo "  make clean       Remove .venv and compiled artifacts"
	@echo ""

# ── Setup (first time) ────────────────────────────────────────────────────────
setup:
	@echo "▶ Creating Python venv..."
	python3 -m venv $(VENV)
	@echo "▶ Installing dependencies..."
	$(PIP) install --upgrade pip -q
	$(PIP) install -r $(BACKEND)/requirements.txt -q
	@if [ ! -f $(BACKEND)/.env ]; then \
		cp $(BACKEND)/.env.example $(BACKEND)/.env; \
		echo "▶ Created $(BACKEND)/.env from template — add your ANTHROPIC_API_KEY"; \
	else \
		echo "▶ $(BACKEND)/.env already exists — skipping copy"; \
	fi
	@echo ""
	@echo "✓ Setup complete. Edit backend/.env then run: make dev"

# ── Local dev server ──────────────────────────────────────────────────────────
dev: $(VENV)
	@echo "▶ Starting IntelliTrade NEXUS (http://localhost:8000/docs)..."
	cd $(BACKEND) && ../$(UVICORN) app.main:app --reload --host 0.0.0.0 --port 8000

$(VENV):
	@echo "⚠ No venv found — run: make setup"
	@exit 1

# ── Fly.io provisioning (run once) ───────────────────────────────────────────
provision: check-fly
	@echo "▶ Provisioning Fly.io infrastructure..."
	bash $(BACKEND)/scripts/setup-fly.sh

# ── Deploy to Fly.io ─────────────────────────────────────────────────────────
deploy: check-fly
	@echo "▶ Deploying $(FLY_APP) to Fly.io..."
	cd $(BACKEND) && fly deploy --remote-only --app $(FLY_APP)
	@echo "✓ Deployed → https://$(FLY_APP).fly.dev"

# ── Live logs ─────────────────────────────────────────────────────────────────
logs: check-fly
	fly logs --app $(FLY_APP)

# ── SSH shell ─────────────────────────────────────────────────────────────────
shell: check-fly
	fly ssh console --app $(FLY_APP)

# ── Cloudflare Worker ─────────────────────────────────────────────────────────
cloudflare:
	@command -v wrangler >/dev/null 2>&1 || npm install -g wrangler
	cd cloudflare && wrangler deploy

# ── Check flyctl installed ───────────────────────────────────────────────────
check-fly:
	@command -v fly >/dev/null 2>&1 || { \
		echo "⚠ flyctl not found. Install: https://fly.io/docs/hands-on/install-flyctl/"; \
		echo "  macOS: brew install flyctl"; \
		exit 1; \
	}
	@fly auth whoami >/dev/null 2>&1 || { \
		echo "⚠ Not logged in to Fly.io. Run: fly auth login"; \
		exit 1; \
	}

# ── VMEDA Orchestration ───────────────────────────────────────────────────────
vmeda:
	@VMEDA_MESH_INSTANCES=$${VMEDA_MESH_INSTANCES:-3} bash scripts/vmeda-orchestrate.sh

vmeda-release:
	@bash scripts/vmeda-release.sh

vmeda-status:
	@curl -sf http://localhost:8000/health 2>/dev/null | python3 -m json.tool || \
	 echo "⚠ Server not running — start with: make vmeda"

# ── Clean ─────────────────────────────────────────────────────────────────────
clean:
	rm -rf $(VENV)
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
	find . -name "*.pyc" -delete 2>/dev/null || true
	rm -f $(BACKEND)/intellitrade_nexus.db
	@echo "✓ Cleaned"
