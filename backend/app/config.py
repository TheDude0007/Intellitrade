from pydantic_settings import BaseSettings, SettingsConfigDict
from functools import lru_cache
from typing import Literal


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # App
    app_env: Literal["development", "staging", "production"] = "development"
    app_name: str = "IntelliTrade NEXUS"
    secret_key: str = "change-me-in-production-32-chars-minimum-required"
    algorithm: str = "HS256"
    access_token_expire_minutes: int = 60
    refresh_token_expire_days: int = 30

    # Database — TimescaleDB in prod, SQLite in dev
    database_url: str = "sqlite+aiosqlite:///./intellitrade_nexus.db"

    # Redis — Streams + cache
    redis_url: str = "redis://localhost:6379/0"
    redis_stream_maxlen: int = 10_000  # cap each stream at 10k entries

    # Anthropic — multi-agent mesh
    anthropic_api_key: str = ""
    agent_orchestrator_model: str = "claude-sonnet-4-6"
    agent_worker_model: str = "claude-haiku-4-5-20251001"
    agent_max_tokens: int = 1024
    agent_mesh_timeout_seconds: float = 8.0   # max time for full mesh run

    # VMEDA Orchestration — multi-instance mesh + Claude Code automation
    vmeda_mesh_instances: int = 3             # parallel orchestrator instances per node
    claude_code_enabled: bool = True          # enable Claude Code CLI automation layer
    claude_code_cli_path: str = ""            # auto-detect via PATH if empty
    claude_code_timeout_seconds: float = 300.0

    # Market Data
    polygon_api_key: str = ""
    unusual_whales_key: str = ""

    # Apple Auth + APNs
    apple_bundle_id: str = "com.intellitrade.nexus"
    apple_team_id: str = ""
    apple_key_id: str = ""
    apple_private_key: str = ""
    apns_use_sandbox: bool = True  # False in production (TestFlight/App Store)

    # Schwab Brokerage
    schwab_client_id: str = ""
    schwab_client_secret: str = ""
    schwab_redirect_uri: str = "https://api.intellitrade.app/auth/schwab/callback"

    # Flow Scanner
    flow_scan_interval_seconds: int = 30
    flow_min_premium: float = 50_000
    flow_min_vol_oi_ratio: float = 1.5
    flow_score_threshold: float = 45.0
    flow_agent_mesh_threshold: float = 65.0  # only run full mesh on high-conviction flow

    # ML / Prediction
    ml_model_path: str = "backend/ml/models/flow_predictor.onnx"
    ml_prediction_enabled: bool = True
    ml_confidence_threshold: float = 0.60  # min confidence to attach prediction

    # Causal Graph
    causal_window_minutes: int = 15    # lookback for causal inference
    causal_min_strength: float = 0.40  # min Granger strength to add edge

    # Institutional DNA
    dna_min_confidence: float = 0.55   # min similarity score for fingerprint match

    # Paper Trading
    paper_trading_starting_balance: float = 100_000.0

    # Fly.io / Infrastructure
    fly_region: str = "iad"

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def use_timescale(self) -> bool:
        return "postgresql" in self.database_url or "postgres" in self.database_url

    @property
    def agent_mesh_enabled(self) -> bool:
        return bool(self.anthropic_api_key)


@lru_cache
def get_settings() -> Settings:
    return Settings()
