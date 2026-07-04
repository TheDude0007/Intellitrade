"""
IntelliTrade NEXUS — Claude Multi-Agent Mesh

World's first trading platform where users can watch AI agents deliberate
in real-time. Eight specialized agents run in parallel via asyncio.gather(),
synthesized by a claude-sonnet-4-6 Orchestrator into a structured AlertDecision.

Flow:
  FlowScanner detects high-conviction signal
        │
        ▼
  AgentMesh.run(flow) ─────────────────────────────────────────────────────┐
        │                                                                    │
   [parallel]                                                               │
   ContextAgent   GreeksAgent   SentimentAgent   MacroAgent                 │
   RiskAgent      DNAAgent      NarratorAgent                               │
        │                                                                    │
   [gather results]                                                         │
        │                                                                    │
   Orchestrator synthesizes → AlertDecision                                 │
        │                                                                    │
   Events broadcast via WebSocket (glass-box deliberation stream) ──────────┘
"""
import asyncio
import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import anthropic

from app.config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()

# ─── Data Structures ─────────────────────────────────────────────────────────

@dataclass
class FlowSignal:
    """Normalized flow signal passed into the mesh."""
    flow_id: str
    ticker: str
    side: str          # "call" | "put"
    strike: float
    expiry: str
    dte: int
    premium: float
    volume: int
    open_interest: int
    implied_vol: float | None
    is_sweep: bool
    score: float
    spot_price: float
    sentiment: str
    source: str = "yfinance"
    detected_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


@dataclass
class WorkerResult:
    agent_name: str
    success: bool
    output: dict[str, Any]
    input_tokens: int = 0
    output_tokens: int = 0
    duration_ms: int = 0
    error: str | None = None


@dataclass
class AlertDecision:
    """Final synthesized decision from Orchestrator."""
    should_alert: bool
    confidence: float               # 0.0–1.0
    rationale: str
    risk_level: str                 # low|medium|high|critical
    time_horizon: str
    target_price: float | None
    stop_price: float | None
    key_risks: list[str]
    institutional_match: str | None
    ml_alignment: bool              # does ML prediction agree?
    narrator_quest: str | None      # AI-generated quest snippet
    agent_summaries: dict[str, str] # per-agent one-liners for glass-box UI
    total_duration_ms: int
    raw_worker_results: dict[str, Any]


# ─── System Prompts ─────────────────────────────────────────────────────────

_WORKER_SYSTEM = """You are a specialized AI analyst inside IntelliTrade NEXUS, a
professional options trading intelligence platform. Your role: {role}.

Rules:
- Be concise and precise. Your output is parsed by the Orchestrator.
- Return ONLY valid JSON matching the schema below. No markdown, no explanation.
- If data is unavailable, use null or make a conservative inference.
- Think like a seasoned institutional trader, not a retail analyst.

Output schema: {schema}"""

_ORCHESTRATOR_SYSTEM = """You are the Orchestrator of IntelliTrade NEXUS — an AI trading
intelligence platform. You have received parallel analysis from 6 specialized agents.
Your job: synthesize their findings into a final AlertDecision.

Rules:
- Weigh agent findings proportionally to their confidence and relevance.
- If agents disagree, resolve by majority + context weight.
- Be decisive. Ambiguity is not useful to traders.
- Return ONLY valid JSON matching the AlertDecision schema.
- Keep `rationale` under 3 sentences. Traders need signal, not noise.

AlertDecision schema:
{
  "should_alert": bool,
  "confidence": float (0.0-1.0),
  "rationale": "string (≤3 sentences, trader-grade)",
  "risk_level": "low|medium|high|critical",
  "time_horizon": "scalp|dayTrade|shortSqueeze|quickSwing|cyclicalSwing|longHold",
  "target_price": float | null,
  "stop_price": float | null,
  "key_risks": ["string", ...],
  "institutional_match": "string | null",
  "ml_alignment": bool,
  "narrator_quest": "string | null (1-2 sentences of RPG narrative)",
  "agent_summaries": {"agent_name": "one-liner", ...}
}"""

# ─── Worker Agent Configs ─────────────────────────────────────────────────────

WORKER_CONFIGS = {
    "context_agent": {
        "role": "News and catalysts analyst. Identify upcoming earnings, FDA dates, macro events, and recent news that contextualize this options flow.",
        "schema": '{"earnings_date": "YYYY-MM-DD | null", "catalyst": "string | null", "news_sentiment": "bullish|bearish|neutral", "catalyst_strength": "low|medium|high", "summary": "string"}',
    },
    "greeks_agent": {
        "role": "Options greeks and IV analyst. Analyze the implied volatility context, IV rank, and greeks implications of this flow.",
        "schema": '{"iv_context": "low|normal|elevated|extreme", "iv_rank_estimate": float, "key_greek": "delta|gamma|theta|vega", "greeks_implication": "string", "summary": "string"}',
    },
    "sentiment_agent": {
        "role": "Market sentiment analyst. Assess put/call ratio, options flow skew, and overall market sentiment for this ticker.",
        "schema": '{"put_call_ratio_context": "bullish|neutral|bearish", "flow_skew": "bullish|neutral|bearish", "retail_sentiment": "bullish|neutral|bearish", "smart_money_sentiment": "bullish|neutral|bearish", "summary": "string"}',
    },
    "macro_agent": {
        "role": "Macro and regime analyst. Assess the current market regime and macro context for this trade.",
        "schema": '{"market_regime": "bull_trending|bear_trending|ranging|high_volatility|low_volatility", "macro_headwind": "string | null", "macro_tailwind": "string | null", "regime_alignment": bool, "summary": "string"}',
    },
    "risk_agent": {
        "role": "Risk management analyst. Identify key risks, suggest stop loss and target levels, and classify risk level.",
        "schema": '{"risk_level": "low|medium|high|critical", "suggested_stop_pct": float, "suggested_target_pct": float, "max_loss_scenario": "string", "key_risks": ["string"], "summary": "string"}',
    },
    "dna_agent": {
        "role": "Institutional pattern analyst. Match this flow to known institutional trading signatures (Goldman Tech Desk, Citadel Macro, SoftBank Whale, Two Sigma Quant, Renaissance).",
        "schema": '{"match": "string | null", "confidence": float, "pattern_description": "string | null", "historical_outcome": "string | null", "summary": "string"}',
    },
}

NARRATOR_CONFIG = {
    "role": "AI Dungeon Master for Trader Realms, an RPG layer inside IntelliTrade. Generate a 1-2 sentence quest narrative triggered by this market event. Use epic fantasy/sci-fi language. The quest should reference the ticker and trade direction as lore elements.",
    "schema": '{"quest_title": "string", "narrative": "string (1-2 sentences, epic tone)", "quest_type": "daily|guild|lore|market"}',
}


# ─── Agent Mesh ───────────────────────────────────────────────────────────────

class AgentMesh:
    """
    Orchestrates parallel Claude worker agents and synthesizes via Orchestrator.
    Each mesh run is a fully async, structured multi-agent workflow.
    """

    def __init__(self) -> None:
        if not settings.anthropic_api_key:
            self._client = None
            logger.warning("AgentMesh: no API key — mesh disabled, using heuristic fallback")
        else:
            self._client = anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key)

    async def run(
        self,
        signal: FlowSignal,
        *,
        broadcast_fn=None,  # async callable(event_type: str, payload: dict)
    ) -> AlertDecision:
        """
        Run the full 8-agent mesh for a flow signal.
        broadcast_fn is called with each agent's result for real-time glass-box UI.
        """
        if not self._client:
            return self._heuristic_fallback(signal)

        start = time.monotonic()

        # Build shared context for all agents
        context = _build_context(signal)

        # Broadcast mesh start event (glass-box UI)
        if broadcast_fn:
            await broadcast_fn("mesh_started", {
                "flow_id": signal.flow_id,
                "ticker": signal.ticker,
                "agents": list(WORKER_CONFIGS.keys()) + ["narrator_agent"],
            })

        # Run worker agents in parallel (timeout-guarded)
        worker_tasks = {
            name: asyncio.create_task(
                self._run_worker(name, cfg, context),
                name=f"agent-{name}",
            )
            for name, cfg in WORKER_CONFIGS.items()
        }
        narrator_task = asyncio.create_task(
            self._run_worker("narrator_agent", NARRATOR_CONFIG, context),
            name="agent-narrator",
        )

        # Wait for all workers with a shared timeout
        try:
            all_tasks = list(worker_tasks.values()) + [narrator_task]
            done, pending = await asyncio.wait(
                all_tasks,
                timeout=settings.agent_mesh_timeout_seconds - 1.0,  # leave 1s for orchestrator
            )
            for t in pending:
                t.cancel()
        except Exception as e:
            logger.error("AgentMesh wait error: %s", e)

        # Collect results
        worker_results: dict[str, WorkerResult] = {}
        for name, task in worker_tasks.items():
            try:
                worker_results[name] = task.result()
            except Exception as e:
                worker_results[name] = WorkerResult(agent_name=name, success=False, output={}, error=str(e))

        narrator_result: WorkerResult
        try:
            narrator_result = narrator_task.result()
        except Exception:
            narrator_result = WorkerResult(agent_name="narrator_agent", success=False, output={})

        # Broadcast each worker completion (glass-box UI)
        if broadcast_fn:
            for name, result in {**worker_results, "narrator_agent": narrator_result}.items():
                await broadcast_fn("worker_completed", {
                    "agent": name,
                    "ticker": signal.ticker,
                    "success": result.success,
                    "summary": result.output.get("summary", ""),
                    "duration_ms": result.duration_ms,
                })

        # Orchestrator synthesis
        decision = await self._orchestrate(signal, context, worker_results, narrator_result)

        total_ms = int((time.monotonic() - start) * 1000)
        decision.total_duration_ms = total_ms

        # Broadcast final decision (glass-box UI)
        if broadcast_fn:
            await broadcast_fn("orchestrator_synthesized", {
                "ticker": signal.ticker,
                "should_alert": decision.should_alert,
                "confidence": decision.confidence,
                "rationale": decision.rationale,
                "duration_ms": total_ms,
            })

        return decision

    async def _run_worker(
        self, name: str, config: dict, context: str
    ) -> WorkerResult:
        start = time.monotonic()
        system = _WORKER_SYSTEM.format(role=config["role"], schema=config["schema"])
        try:
            msg = await self._client.messages.create(
                model=settings.agent_worker_model,
                max_tokens=settings.agent_max_tokens,
                system=system,
                messages=[{"role": "user", "content": context}],
            )
            raw = msg.content[0].text.strip()
            # Strip markdown code fences if present
            if raw.startswith("```"):
                raw = raw.split("```")[1]
                if raw.startswith("json"):
                    raw = raw[4:]
            output = json.loads(raw)
            duration_ms = int((time.monotonic() - start) * 1000)
            return WorkerResult(
                agent_name=name,
                success=True,
                output=output,
                input_tokens=msg.usage.input_tokens,
                output_tokens=msg.usage.output_tokens,
                duration_ms=duration_ms,
            )
        except json.JSONDecodeError as e:
            logger.warning("AgentMesh worker %s: invalid JSON: %s", name, e)
            return WorkerResult(agent_name=name, success=False, output={},
                                duration_ms=int((time.monotonic() - start) * 1000),
                                error=f"JSON parse error: {e}")
        except Exception as e:
            logger.error("AgentMesh worker %s error: %s", name, e)
            return WorkerResult(agent_name=name, success=False, output={},
                                duration_ms=int((time.monotonic() - start) * 1000),
                                error=str(e))

    async def _orchestrate(
        self,
        signal: FlowSignal,
        context: str,
        worker_results: dict[str, WorkerResult],
        narrator_result: WorkerResult,
    ) -> AlertDecision:
        start = time.monotonic()

        # Build orchestrator input with all worker findings
        findings_text = "\n\n".join([
            f"=== {name.upper()} ===\n{json.dumps(r.output, indent=2)}"
            for name, r in worker_results.items()
            if r.success and r.output
        ])

        narrator_text = ""
        if narrator_result.success and narrator_result.output:
            narrator_text = f"\n\n=== NARRATOR_AGENT ===\n{json.dumps(narrator_result.output, indent=2)}"

        orchestrator_input = f"""FLOW SIGNAL:
{context}

WORKER AGENT FINDINGS:
{findings_text}{narrator_text}

Synthesize all findings into an AlertDecision. Be decisive."""

        try:
            msg = await self._client.messages.create(
                model=settings.agent_orchestrator_model,
                max_tokens=settings.agent_max_tokens,
                system=_ORCHESTRATOR_SYSTEM,
                messages=[{"role": "user", "content": orchestrator_input}],
            )
            raw = msg.content[0].text.strip()
            if raw.startswith("```"):
                raw = raw.split("```")[1]
                if raw.startswith("json"):
                    raw = raw[4:]
            data = json.loads(raw)

            narrator_quest = None
            if narrator_result.success and narrator_result.output:
                narrator_quest = narrator_result.output.get("narrative")

            return AlertDecision(
                should_alert=bool(data.get("should_alert", False)),
                confidence=float(data.get("confidence", 0.5)),
                rationale=str(data.get("rationale", "")),
                risk_level=str(data.get("risk_level", "medium")),
                time_horizon=str(data.get("time_horizon", "quickSwing")),
                target_price=data.get("target_price"),
                stop_price=data.get("stop_price"),
                key_risks=data.get("key_risks", []),
                institutional_match=data.get("institutional_match"),
                ml_alignment=bool(data.get("ml_alignment", False)),
                narrator_quest=data.get("narrator_quest") or narrator_quest,
                agent_summaries=data.get("agent_summaries", {}),
                total_duration_ms=int((time.monotonic() - start) * 1000),
                raw_worker_results={
                    name: r.output for name, r in {
                        **worker_results, "narrator_agent": narrator_result
                    }.items()
                },
            )
        except Exception as e:
            logger.error("AgentMesh orchestrator error: %s", e)
            return self._heuristic_fallback(signal)

    def _heuristic_fallback(self, signal: FlowSignal) -> AlertDecision:
        """Fast heuristic decision when Claude is unavailable."""
        direction = "bullish" if signal.side == "call" else "bearish"
        otm_pct = abs(signal.strike - signal.spot_price) / signal.spot_price * 100 if signal.spot_price else 0
        risk = "high" if signal.dte <= 7 else "medium" if signal.dte <= 30 else "low"

        rationale = (
            f"Unusual {signal.side.upper()} sweep on ${signal.ticker}: "
            f"${signal.premium/1_000:.0f}K premium at ${signal.strike} "
            f"({'%.1f' % otm_pct}% OTM), {signal.dte}DTE. "
            f"Flow score: {signal.score:.0f}/100. Direction: {direction.upper()}."
        )

        target = round(signal.spot_price * (1.07 if signal.side == "call" else 0.93), 2) if signal.spot_price else None
        stop = round(signal.spot_price * (0.97 if signal.side == "call" else 1.03), 2) if signal.spot_price else None

        return AlertDecision(
            should_alert=signal.score >= settings.flow_score_threshold,
            confidence=min(signal.score / 100.0, 0.85),
            rationale=rationale,
            risk_level=risk,
            time_horizon="dayTrade" if signal.dte <= 1 else "quickSwing",
            target_price=target,
            stop_price=stop,
            key_risks=["Limited data — heuristic mode", "No AI mesh confirmation"],
            institutional_match=None,
            ml_alignment=False,
            narrator_quest=None,
            agent_summaries={},
            total_duration_ms=0,
            raw_worker_results={},
        )


def _build_context(signal: FlowSignal) -> str:
    """Build the shared context string passed to all worker agents."""
    direction = "BULLISH" if signal.side == "call" else "BEARISH"
    otm_pct = abs(signal.strike - signal.spot_price) / signal.spot_price * 100 if signal.spot_price else 0
    moneyness = "OTM" if (
        (signal.side == "call" and signal.strike > signal.spot_price) or
        (signal.side == "put" and signal.strike < signal.spot_price)
    ) else "ITM"

    return f"""Ticker: {signal.ticker}
Side: {signal.side.upper()} ({direction})
Strike: ${signal.strike:,.2f} ({moneyness}, {otm_pct:.1f}% from spot)
Spot Price: ${signal.spot_price:,.2f}
Expiry: {signal.expiry} ({signal.dte} DTE)
Premium: ${signal.premium/1_000:,.0f}K total
Volume: {signal.volume:,} contracts
Open Interest: {signal.open_interest:,} contracts
Vol/OI Ratio: {signal.volume / max(signal.open_interest, 1):.2f}x
Is Sweep: {signal.is_sweep}
Implied Volatility: {f'{signal.implied_vol:.1%}' if signal.implied_vol else 'N/A'}
Flow Score: {signal.score:.1f}/100
Source: {signal.source}
Detected At: {signal.detected_at}"""


# Singleton
agent_mesh = AgentMesh()
