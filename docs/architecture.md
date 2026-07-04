# IntelliTrade NEXUS — Technical Architecture

**Version:** 2.0.0 — Greenfield Rebuild  
**Date:** 2026-06-22  
**Architect:** BMad Master / Colin Garchar

---

## System Overview

IntelliTrade NEXUS is the world's first **agentic options intelligence platform** — a system where multiple AI agents collaboratively analyze, debate, and act on market signals in real-time, with full user transparency into the deliberation process.

```
┌─────────────────────────────────────────────────────────────────┐
│                        CLIENT LAYER                             │
│  iOS (Swift 6 + CoreML)   macOS (SwiftUI)   Web (future)       │
└───────────────────────────┬─────────────────────────────────────┘
                            │ WebSocket (Fly.io edge, 30+ PoPs)
┌───────────────────────────▼─────────────────────────────────────┐
│                      NEXUS BACKEND                              │
│                                                                 │
│  ┌─────────────────────────────────────────────────────────┐   │
│  │              CLAUDE AGENT MESH                           │   │
│  │  Orchestrator (Sonnet 4.6) ←→ 8 Worker Agents (Haiku)  │   │
│  │  Persistent memory · Parallel execution · Glass-box UI  │   │
│  └─────────────────────┬───────────────────────────────────┘   │
│                        │ Redis Streams (event bus)              │
│  ┌─────────────────────▼───────────────────────────────────┐   │
│  │              INTELLIGENCE PIPELINE                       │   │
│  │  FlowScanner → ML Predictor → AlertEngine → Broadcaster  │   │
│  │  Black-Scholes IV · ONNX model · Causal graph · DNA      │   │
│  └─────────────────────┬───────────────────────────────────┘   │
│                        │                                        │
│  ┌─────────────────────▼───────────────────────────────────┐   │
│  │              DATA LAYER                                  │   │
│  │  TimescaleDB (flow hypertables) · Redis (cache/streams)  │   │
│  │  PostgreSQL (users/alerts/chat) · S3/R2 (ML artifacts)  │   │
│  └─────────────────────────────────────────────────────────┘   │
└─────────────────────────────────────────────────────────────────┘
```

---

## Agent Mesh Architecture

Eight specialized Claude agents organized in a hub-and-spoke mesh. The Orchestrator (Sonnet 4.6) receives high-conviction flow signals and fans out to workers in parallel. Workers return structured JSON findings. Orchestrator synthesizes into a final alert.

```
                    ORCHESTRATOR (claude-sonnet-4-6)
                           │
          ┌────────────────┼────────────────┐
          │                │                │
     CONTEXT-AGENT    GREEKS-AGENT     SENTIMENT-AGENT
     (News + Earnings) (IV Surface)   (Social + NLP)
          │                │                │
          └────────────────┼────────────────┘
                           │
          ┌────────────────┼────────────────┐
          │                │                │
      RISK-AGENT      MACRO-AGENT      DNA-AGENT
      (Position risk) (Regime detect) (Inst. fingerprint)
          │                │
          └───────┬─────────┘
                  │
            NARRATOR-AGENT
            (Trader Realms lore)
```

### Agent Roles

| Agent | Model | Role | Output |
|---|---|---|---|
| Orchestrator | claude-sonnet-4-6 | Coordinates mesh, synthesizes final alert | Structured AlertDecision |
| ContextAgent | claude-haiku-4-5 | News, earnings, catalysts | ContextReport |
| GreeksAgent | claude-haiku-4-5 | IV surface, term structure, skew | GreeksReport |
| SentimentAgent | claude-haiku-4-5 | Social sentiment, options put/call ratio | SentimentReport |
| RiskAgent | claude-haiku-4-5 | Portfolio risk, correlation, VaR | RiskReport |
| MacroAgent | claude-haiku-4-5 | Market regime, macro calendar events | MacroReport |
| DNAAgent | claude-haiku-4-5 | Institutional fingerprint matching | DNAReport |
| NarratorAgent | claude-haiku-4-5 | RPG quest generation from market events | QuestNarrative |

---

## Predictive Flow ML

### Architecture

```
Historical Flow Data (TimescaleDB)
         │
         ▼
Feature Engineering (60+ features)
  · Premium, vol/OI, DTE, sweep, IV
  · Sector rotation signals
  · Market regime embedding
  · Time-of-day encoding
         │
         ▼
Transformer Model (PyTorch)
  · Input: 30-step flow sequence
  · Output: 15-min price direction probability
  · Trained on 2 years flow + outcome data
         │
         ▼
ONNX Export → CoreML Conversion
         │
         ├──→ On-device iOS inference (<1ms)
         └──→ Server inference (fallback)
```

### Self-Improvement Loop

```
Alert Issued → Trade Outcome Tracked → RLHF-style feedback
                                              │
                                              ▼
                               Weekly fine-tuning job (Modal)
                                              │
                                              ▼
                               New model OTA push to iOS (CoreML)
```

---

## Data Infrastructure

### TimescaleDB Schema

Options flow stored as time-series hypertables, automatically partitioned by `detected_at`. Continuous aggregates pre-compute 1-min, 5-min, 1-hour OHLCV views for dashboards.

```sql
-- Hypertable: 7-day retention in hot storage, 90-day compressed
SELECT create_hypertable('options_flow', 'detected_at',
  chunk_time_interval => INTERVAL '1 day');

-- Continuous aggregate for real-time dashboard
CREATE MATERIALIZED VIEW flow_5min
WITH (timescaledb.continuous) AS
SELECT time_bucket('5 minutes', detected_at) AS bucket,
  ticker, side, sum(premium), avg(score), count(*)
FROM options_flow
GROUP BY bucket, ticker, side;
```

### Redis Streams Event Bus

```
Stream: intellitrade.flow.raw       # Raw flow data from adapters
Stream: intellitrade.flow.scored    # Scored by ML model
Stream: intellitrade.alerts.new     # New alerts from AlertEngine
Stream: intellitrade.agents.events  # Agent mesh internal events
Stream: intellitrade.ws.broadcast   # WebSocket fan-out
```

Consumer groups allow multiple services to independently process each stream with exactly-once guarantees and automatic recovery.

---

## On-Device CoreML Pipeline

```
Python (scikit-learn → ONNX) → coremltools conversion → .mlpackage
                                                              │
                                                              ▼
                                              iOS app bundle (OTA update path)
                                                              │
                                                              ▼
                                          MLModel.prediction() on main actor
                                          Result: FlowScore (0-100), Direction (bull/bear), Confidence (%)
```

Model size: ~2MB (quantized INT8). Runs in <1ms on A14+.

---

## Causal Market Graph

Live directed graph maintained in Redis, updated every scan cycle.

```python
# Granger causality test between ticker pairs
# Updated when flow signal detected
# Edge: (source_ticker) --[causal_strength]--> (downstream_ticker)
# Example: NVDA options sweep → AMD likely follows within 15min (0.73 strength)
```

Stored as adjacency list in Redis. Served to iOS via dedicated WebSocket channel for live graph rendering (using Swift Charts + custom graph layout).

---

## Institutional DNA Fingerprinting

Pattern library of known institutional "signatures":
- **Goldman Tech Desk**: Prefers 30-60 DTE calls, >$1M premium, SPY/QQQ/NVDA
- **Citadel Macro**: Large put sweeps on indices, <7 DTE, pre-FOMC
- **SoftBank**: Mega-premium far OTM calls (the "Nasdaq Whale" pattern)
- **Two Sigma Quant**: High-frequency, small premium, systematic ticker rotation

DNA matching runs via cosine similarity on feature vectors. Confidence score attached to each alert.

---

## Trader Realms 2.0

### AI Dungeon Master (NarratorAgent)

Every significant market event generates an RPG quest narrative:
- SPY flash crash → "The Dark Dragon of Inflation stirs..."
- NVDA sweep → "The Silicon Archmage accumulates power..."
- VIX spike → "Storm clouds gather over the Exchange Mountains..."

Quests have real market triggers (complete 3 trades before expiry day, etc.) and NarratorAgent generates unique story beats for each guild.

### Guild Wars

- Guilds compete on combined paper P&L (not real money)
- Weekly "Battle of the Realms" tournament with XP prize pool
- Guild leaders can set strategy (bull/bear/neutral) → affects quest rewards
- Alliance system (guilds can ally for macro-regime trades)

---

## Tech Stack

| Layer | Technology | Why |
|---|---|---|
| Backend runtime | Python 3.13 + FastAPI + uvicorn | Battle-tested, async-native |
| AI agents | Anthropic SDK (claude-sonnet-4-6 + claude-haiku-4-5) | Multi-agent, tool use, streaming |
| Time-series DB | TimescaleDB (PostgreSQL extension) | Hypertables, continuous aggregates |
| Cache + Event bus | Redis 7 (Streams + Pub/Sub) | Persistent events, fan-out, XADD/XREAD |
| ML training | PyTorch 2.x + ONNX | Transformer flow model |
| CoreML export | coremltools 8 | On-device iOS inference |
| iOS app | Swift 6 + SwiftUI + CoreML | Native, Swift Concurrency |
| macOS app | SwiftUI (Catalyst + native) | Shared codebase |
| Infrastructure | Fly.io (global) + Cloudflare R2 | 30+ PoPs, edge WS, cheap storage |
| Observability | OpenTelemetry + Grafana Cloud | Distributed tracing |
| Market data | Polygon.io (primary) + yfinance (fallback) | Best options coverage |
| Brokerage | Schwab API + paper trading engine | OAuth2, real + sim trades |

---

## Sprint Plan

| Sprint | Focus | Duration |
|---|---|---|
| **1** | Core infrastructure: project setup, TimescaleDB schema, Redis Streams, enhanced models | 1 week |
| **2** | Claude multi-agent mesh: 8 agents, orchestration, deliberation UI | 1 week |
| **3** | Predictive ML: feature engineering, Transformer model, ONNX/CoreML export | 1 week |
| **4** | iOS/macOS rebuild: CoreML integration, Causal Graph UI, agent deliberation feed | 1 week |
| **5** | Trader Realms 2.0: AI Dungeon Master, Guild Wars, Time Machine paper trading | 1 week |
| **6** | Edge deployment: Fly.io global, Cloudflare, monitoring, load testing, TestFlight | 1 week |
