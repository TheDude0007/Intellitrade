# IntelliTrade NEXUS

## Project
Greenfield rebuild of IntelliTrade — world's first multi-agent options intelligence platform.

## Stack
- **Backend**: Python 3.13 + FastAPI + SQLAlchemy async
- **DB**: SQLite (dev) / TimescaleDB (prod) + Redis Streams
- **AI**: Claude claude-sonnet-4-6 Orchestrator + claude-haiku-4-5-20251001 workers (8-agent mesh)
- **ML**: ONNX (server) + CoreML (iOS on-device)
- **iOS/macOS**: Swift 6 + SwiftUI (existing project at ~/Developer/IntelliTrade)

## Running locally (no Docker)
```bash
cd backend
cp .env.example .env     # add your ANTHROPIC_API_KEY
.venv/bin/uvicorn app.main:app --reload
# → http://localhost:8000/docs
```

## Running with Docker (TimescaleDB + Redis)
```bash
cd backend
docker-compose up
```

## Key innovations
1. **Claude multi-agent mesh** (`app/agents/mesh.py`) — 8 agents run in parallel via asyncio.gather
2. **Redis Streams event bus** (`app/ws/streams.py`) — persistent, replayable events
3. **Predictive ML** (`app/ml/predictor.py`) — ONNX model, falls back to heuristic
4. **Causal market graph** (`app/causal/engine.py`) — Granger causality between assets
5. **DNA fingerprinting** (`app/flow/scanner.py::match_dna`) — institutional pattern matching
6. **Glass-box AI** — agent.event WebSocket stream shows real-time deliberations
7. **Trader Realms 2.0** — AI DM quests, Guild Wars, paper trading, Time Machine

## Sprint progress
- [x] Sprint 1: Core infrastructure, all modules, multi-agent mesh, ML predictor, causal engine
- [x] Sprint 2: Train ML model → ONNX exported (82% acc, 10k synthetic samples); predictor uses ONNX (not heuristic)
- [x] Sprint 3: CoreML export (RandomForest → .mlpackage) + iOS integration (FlowPredictorService + prediction badges on OptionsFlowEntryRow)
- [x] Sprint 4: Causal graph iOS visualization — Canvas force-directed network, tap-to-select, drag-to-pin, zoom/pan, downstream panel, WS-ready
- [x] Sprint 5: Trader Realms 2.0 iOS views — Quest Board (AI DM, progress, lore), Guild Wars, Paper Trading, Time Machine; entry banner in CompeteView
- [x] Sprint 6: Fly.io deployment + Cloudflare edge — fly.toml, .dockerignore, setup-fly.sh, GitHub Actions CI/CD, Cloudflare Worker (KV edge cache, WS passthrough, security headers)
- [x] Sprint 7: Live data pipeline + APNs push alerts — Polygon.io WebSocket tape, Unusual Whales secondary feed, APNs HTTP/2 client, device token registration, alert outcome tracker (→ ML self-improvement stream)
- [x] Sprint 8: VMEDA orchestration — multi-instance mesh pool, Claude Code automation, multi-platform release pipeline (backend/ios/web/macos)

## VMEDA Orchestration
Five-layer architecture for scaled multi-platform release:

| Layer | Code | Purpose |
|---|---|---|
| **V** Viewport | `PlatformTarget` in `app/vmeda/layers.py` | Web PWA, iOS, macOS, backend surfaces |
| **M** Mesh | `app/vmeda/coordinator.py` | N parallel Claude orchestrator instances (`VMEDA_MESH_INSTANCES=3`) |
| **E** Event | `app/ws/streams.py` | Redis Streams persistent event bus |
| **D** Deployment | `.github/workflows/vmeda-release.yml` | Fly.io + TestFlight + App Store pipeline |
| **A** Automation | `app/vmeda/claude_code.py` | Claude Code CLI build/test/deploy |

### Commands
```bash
make vmeda              # Start backend with 3 mesh instances
make vmeda-release      # Run full platform release pipeline
curl localhost:8000/vmeda/status  # Layer health (requires auth)
```

### Claude Code integration
Project settings in `.claude/settings.json`. Run automation:
```bash
claude -p "Run VMEDA release pipeline for iOS" --print
# or via API:
curl -X POST localhost:8000/vmeda/release -H "Authorization: Bearer $TOKEN"
```

## Architecture
See `docs/architecture.md` for full system diagram.
