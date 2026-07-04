"""
IntelliTrade NEXUS — Database Models

Notable additions over v1:
- OptionsFlow: added ml_prediction, ml_confidence, causal_triggers, institutional_dna
- Alert: added agent_deliberation (JSON), mesh_duration_ms, prediction fields
- PaperTrade: full paper trading ledger
- CausalEdge: causal market graph
- InstitutionalPattern: DNA fingerprint library
- AgentEvent: persistent log of agent mesh deliberations (glass-box AI)
- QuestNarrative: AI-generated Trader Realms lore
"""
from datetime import datetime, timezone
from typing import Any
from sqlalchemy import (
    String, Float, Boolean, DateTime, Integer, Text,
    ForeignKey, Enum as SAEnum, JSON, Index,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.db.database import Base
import enum


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# ─── Enums ───────────────────────────────────────────────────────────────────

class SubscriptionTier(str, enum.Enum):
    free = "free"
    pro = "pro"
    elite = "elite"
    founder = "founder"


class TradeStatus(str, enum.Enum):
    open = "open"
    closed = "closed"
    cancelled = "cancelled"


class SecurityType(str, enum.Enum):
    stock = "stock"
    option = "option"
    crypto = "crypto"
    future = "future"


class RiskLevel(str, enum.Enum):
    low = "low"
    medium = "medium"
    high = "high"
    critical = "critical"


class TimeHorizon(str, enum.Enum):
    scalp = "scalp"
    day_trade = "dayTrade"
    short_squeeze = "shortSqueeze"
    quick_swing = "quickSwing"
    cyclical_swing = "cyclicalSwing"
    long_hold = "longHold"


class FlowSide(str, enum.Enum):
    call = "call"
    put = "put"


class AlertSentiment(str, enum.Enum):
    bullish = "bullish"
    bearish = "bearish"
    neutral = "neutral"


class AgentEventType(str, enum.Enum):
    mesh_started = "mesh_started"
    worker_completed = "worker_completed"
    orchestrator_synthesized = "orchestrator_synthesized"
    alert_issued = "alert_issued"
    alert_skipped = "alert_skipped"


class MarketRegime(str, enum.Enum):
    bull_trending = "bull_trending"
    bear_trending = "bear_trending"
    ranging = "ranging"
    high_volatility = "high_volatility"
    low_volatility = "low_volatility"


# ─── User ─────────────────────────────────────────────────────────────────────

class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    apple_id: Mapped[str | None] = mapped_column(String(255), unique=True, nullable=True)
    full_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    avatar_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    subscription_tier: Mapped[SubscriptionTier] = mapped_column(
        SAEnum(SubscriptionTier), default=SubscriptionTier.free
    )
    # Trader Realms
    xp: Mapped[int] = mapped_column(Integer, default=0)
    trader_avatar: Mapped[str] = mapped_column(String(50), default="scalper")
    guild_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("guilds.id"), nullable=True)
    # Alpha graph: running Elo-style alpha score based on alert accuracy
    alpha_score: Mapped[float] = mapped_column(Float, default=1000.0)
    # Brokerage
    schwab_access_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    schwab_refresh_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    paper_balance: Mapped[float] = mapped_column(Float, default=100_000.0)
    # Push
    push_token: Mapped[str | None] = mapped_column(String(512), nullable=True)
    notifications_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # Timestamps
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    alerts: Mapped[list["Alert"]] = relationship(back_populates="creator", lazy="select")
    watchlist: Mapped[list["WatchlistItem"]] = relationship(back_populates="user", lazy="select")
    paper_trades: Mapped[list["PaperTrade"]] = relationship(back_populates="user", lazy="select")
    tournament_entries: Mapped[list["TournamentEntry"]] = relationship(back_populates="user")
    guild: Mapped["Guild | None"] = relationship(back_populates="members", foreign_keys=[guild_id])


class RefreshToken(Base):
    __tablename__ = "refresh_tokens"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# ─── Options Flow (time-series — TimescaleDB hypertable in prod) ──────────────

class OptionsFlow(Base):
    __tablename__ = "options_flow"
    __table_args__ = (
        Index("ix_flow_ticker_detected", "ticker", "detected_at"),
        Index("ix_flow_score_detected", "score", "detected_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    ticker: Mapped[str] = mapped_column(String(10), index=True)
    strike: Mapped[float] = mapped_column(Float)
    expiry: Mapped[str] = mapped_column(String(10))
    dte: Mapped[int] = mapped_column(Integer)
    side: Mapped[FlowSide] = mapped_column(SAEnum(FlowSide))
    premium: Mapped[float] = mapped_column(Float, index=True)
    volume: Mapped[int] = mapped_column(Integer)
    open_interest: Mapped[int] = mapped_column(Integer)
    implied_vol: Mapped[float | None] = mapped_column(Float, nullable=True)
    iv_percentile: Mapped[float | None] = mapped_column(Float, nullable=True)
    iv_rank: Mapped[float | None] = mapped_column(Float, nullable=True)
    delta: Mapped[float | None] = mapped_column(Float, nullable=True)
    gamma: Mapped[float | None] = mapped_column(Float, nullable=True)
    theta: Mapped[float | None] = mapped_column(Float, nullable=True)
    vega: Mapped[float | None] = mapped_column(Float, nullable=True)
    is_sweep: Mapped[bool] = mapped_column(Boolean, default=False)
    is_block: Mapped[bool] = mapped_column(Boolean, default=False)  # block trade (single fill)
    sentiment: Mapped[AlertSentiment] = mapped_column(SAEnum(AlertSentiment))
    score: Mapped[float] = mapped_column(Float, default=0.0)
    spot_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    exchange: Mapped[str | None] = mapped_column(String(20), nullable=True)
    source: Mapped[str] = mapped_column(String(32), default="polygon")

    # ML Prediction (new in v2)
    ml_prediction: Mapped[str | None] = mapped_column(String(10), nullable=True)  # "bullish" | "bearish" | "neutral"
    ml_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)     # 0.0–1.0
    ml_model_version: Mapped[str | None] = mapped_column(String(20), nullable=True)

    # Causal triggers (tickers this flow historically causes to move)
    causal_triggers: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # {"AMD": 0.72, "INTC": 0.51}

    # Institutional DNA
    institutional_match: Mapped[str | None] = mapped_column(String(100), nullable=True)  # e.g. "Goldman Tech Desk"
    institutional_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)

    # Market context at time of detection
    market_regime: Mapped[MarketRegime | None] = mapped_column(SAEnum(MarketRegime), nullable=True)
    vix_at_detection: Mapped[float | None] = mapped_column(Float, nullable=True)

    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


# ─── Alert ────────────────────────────────────────────────────────────────────

class Alert(Base):
    __tablename__ = "alerts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    ticker: Mapped[str] = mapped_column(String(10), index=True)
    security_type: Mapped[SecurityType] = mapped_column(SAEnum(SecurityType))
    fill_price: Mapped[float] = mapped_column(Float)
    target_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    stop_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    trade_status: Mapped[TradeStatus] = mapped_column(SAEnum(TradeStatus), default=TradeStatus.open, index=True)
    pnl_percentage: Mapped[float | None] = mapped_column(Float, nullable=True)
    risk_level: Mapped[RiskLevel] = mapped_column(SAEnum(RiskLevel))
    time_horizon: Mapped[TimeHorizon] = mapped_column(SAEnum(TimeHorizon))
    sentiment: Mapped[AlertSentiment] = mapped_column(SAEnum(AlertSentiment))

    # AI-generated content (new in v2: full agent deliberation stored)
    rationale: Mapped[str | None] = mapped_column(Text, nullable=True)
    agent_deliberation: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # full mesh output
    mesh_duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    orchestrator_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)

    # Flow intelligence
    flow_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    ml_prediction: Mapped[str | None] = mapped_column(String(10), nullable=True)
    ml_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    institutional_match: Mapped[str | None] = mapped_column(String(100), nullable=True)

    # Option details (for option-type alerts)
    strike: Mapped[float | None] = mapped_column(Float, nullable=True)
    expiry: Mapped[str | None] = mapped_column(String(10), nullable=True)
    dte: Mapped[int | None] = mapped_column(Integer, nullable=True)
    option_side: Mapped[str | None] = mapped_column(String(4), nullable=True)  # "call" | "put"

    execution_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    creator: Mapped["User"] = relationship(back_populates="alerts")
    reactions: Mapped[list["AlertReaction"]] = relationship(back_populates="alert")


class AlertReaction(Base):
    __tablename__ = "alert_reactions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    alert_id: Mapped[str] = mapped_column(String(36), ForeignKey("alerts.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"))
    emoji: Mapped[str] = mapped_column(String(8))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    alert: Mapped["Alert"] = relationship(back_populates="reactions")


# ─── Agent Events (glass-box AI transparency log) ─────────────────────────────

class AgentEvent(Base):
    """Persistent log of every agent mesh run — enables the glass-box deliberation UI."""
    __tablename__ = "agent_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    flow_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("options_flow.id"), nullable=True)
    alert_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("alerts.id"), nullable=True)
    event_type: Mapped[AgentEventType] = mapped_column(SAEnum(AgentEventType))
    agent_name: Mapped[str] = mapped_column(String(50))   # e.g. "context_agent", "orchestrator"
    ticker: Mapped[str | None] = mapped_column(String(10), nullable=True)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)   # full agent input/output
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


# ─── Causal Market Graph ───────────────────────────────────────────────────────

class CausalEdge(Base):
    """Directed causal edge between two tickers, updated via Granger causality tests."""
    __tablename__ = "causal_edges"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    source_ticker: Mapped[str] = mapped_column(String(10), index=True)
    target_ticker: Mapped[str] = mapped_column(String(10), index=True)
    causal_strength: Mapped[float] = mapped_column(Float)    # 0.0–1.0 (Granger F-stat normalized)
    lag_minutes: Mapped[int] = mapped_column(Integer)        # typical delay in minutes
    sample_size: Mapped[int] = mapped_column(Integer)        # number of flow events used
    last_updated: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# ─── Institutional DNA Library ────────────────────────────────────────────────

class InstitutionalPattern(Base):
    """Known institutional trading patterns for DNA fingerprinting."""
    __tablename__ = "institutional_patterns"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)  # e.g. "Goldman Tech Desk"
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Feature vector stored as JSON (dte_range, premium_range, preferred_tickers, etc.)
    feature_vector: Mapped[dict] = mapped_column(JSON)
    match_count: Mapped[int] = mapped_column(Integer, default=0)  # times matched historically
    last_seen: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# ─── Paper Trading ────────────────────────────────────────────────────────────

class PaperTrade(Base):
    __tablename__ = "paper_trades"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True)
    alert_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("alerts.id"), nullable=True)
    ticker: Mapped[str] = mapped_column(String(10))
    security_type: Mapped[SecurityType] = mapped_column(SAEnum(SecurityType))
    side: Mapped[str] = mapped_column(String(5))    # "long" | "short"
    quantity: Mapped[float] = mapped_column(Float)
    entry_price: Mapped[float] = mapped_column(Float)
    exit_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    pnl: Mapped[float | None] = mapped_column(Float, nullable=True)
    pnl_percent: Mapped[float | None] = mapped_column(Float, nullable=True)
    status: Mapped[TradeStatus] = mapped_column(SAEnum(TradeStatus), default=TradeStatus.open)
    is_replay: Mapped[bool] = mapped_column(Boolean, default=False)  # Time Machine trade
    replay_date: Mapped[str | None] = mapped_column(String(10), nullable=True)   # YYYY-MM-DD
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    user: Mapped["User"] = relationship(back_populates="paper_trades")


# ─── Watchlist ────────────────────────────────────────────────────────────────

class WatchlistItem(Base):
    __tablename__ = "watchlist_items"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True)
    ticker: Mapped[str] = mapped_column(String(10))
    company_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    added_price: Mapped[float] = mapped_column(Float, default=0.0)
    alert_threshold_high: Mapped[float | None] = mapped_column(Float, nullable=True)
    alert_threshold_low: Mapped[float | None] = mapped_column(Float, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    tags: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON-encoded list[str]
    is_favorite: Mapped[bool] = mapped_column(Boolean, default=False)
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    user: Mapped["User"] = relationship(back_populates="watchlist")


# ─── Chat ─────────────────────────────────────────────────────────────────────

class Channel(Base):
    __tablename__ = "channels"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_dm: Mapped[bool] = mapped_column(Boolean, default=False)
    room_type: Mapped[str] = mapped_column(String(20), default="general")
    allow_voice: Mapped[bool] = mapped_column(Boolean, default=True)
    allow_reactions: Mapped[bool] = mapped_column(Boolean, default=True)
    auto_stock_data: Mapped[bool] = mapped_column(Boolean, default=False)
    guild_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("guilds.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    messages: Mapped[list["Message"]] = relationship(back_populates="channel", lazy="select")


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    channel_id: Mapped[str] = mapped_column(String(36), ForeignKey("channels.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"))
    content: Mapped[str] = mapped_column(Text)
    message_type: Mapped[str] = mapped_column(String(20), default="text")
    reply_to_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    reactions: Mapped[dict] = mapped_column(JSON, default=dict)
    stock_ticker: Mapped[str | None] = mapped_column(String(10), nullable=True)
    stock_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    sentiment: Mapped[str | None] = mapped_column(String(10), nullable=True)
    voice_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    is_pinned: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)

    channel: Mapped["Channel"] = relationship(back_populates="messages")


# ─── Trader Realms 2.0 ────────────────────────────────────────────────────────

class Guild(Base):
    __tablename__ = "guilds"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    badge_emoji: Mapped[str] = mapped_column(String(8), default="⚔️")
    strategy: Mapped[str] = mapped_column(String(10), default="neutral")  # bull|bear|neutral
    total_xp: Mapped[int] = mapped_column(Integer, default=0)
    paper_pnl: Mapped[float] = mapped_column(Float, default=0.0)
    leader_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    members: Mapped[list["User"]] = relationship(back_populates="guild", foreign_keys="User.guild_id")


class QuestNarrative(Base):
    """AI Dungeon Master generated quests from market events."""
    __tablename__ = "quest_narratives"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    title: Mapped[str] = mapped_column(String(255))
    narrative: Mapped[str] = mapped_column(Text)   # AI-generated story text
    market_trigger: Mapped[str] = mapped_column(String(255))  # e.g. "NVDA sweep $2M"
    quest_type: Mapped[str] = mapped_column(String(20))  # daily|guild|lore|market
    xp_reward: Mapped[int] = mapped_column(Integer, default=100)
    target_metric: Mapped[str | None] = mapped_column(String(100), nullable=True)  # e.g. "paper_pnl > 500"
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    guild_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("guilds.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Tournament(Base):
    __tablename__ = "tournaments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_guild_war: Mapped[bool] = mapped_column(Boolean, default=False)
    entry_fee_xp: Mapped[int] = mapped_column(Integer, default=0)
    prize_pool_xp: Mapped[int] = mapped_column(Integer, default=0)
    max_participants: Mapped[int | None] = mapped_column(Integer, nullable=True)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    entries: Mapped[list["TournamentEntry"]] = relationship(back_populates="tournament")


class TournamentEntry(Base):
    __tablename__ = "tournament_entries"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tournament_id: Mapped[str] = mapped_column(String(36), ForeignKey("tournaments.id", ondelete="CASCADE"))
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"))
    guild_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("guilds.id"), nullable=True)
    score: Mapped[float] = mapped_column(Float, default=0.0)
    paper_pnl: Mapped[float] = mapped_column(Float, default=0.0)
    rank: Mapped[int | None] = mapped_column(Integer, nullable=True)
    joined_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    tournament: Mapped["Tournament"] = relationship(back_populates="entries")
    user: Mapped["User"] = relationship(back_populates="tournament_entries")


# ─── Economic Calendar ────────────────────────────────────────────────────────

class EconomicEvent(Base):
    __tablename__ = "economic_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    title: Mapped[str] = mapped_column(String(255))
    country: Mapped[str] = mapped_column(String(3))
    impact: Mapped[str] = mapped_column(String(10))
    event_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    forecast: Mapped[str | None] = mapped_column(String(50), nullable=True)
    previous: Mapped[str | None] = mapped_column(String(50), nullable=True)
    actual: Mapped[str | None] = mapped_column(String(50), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
