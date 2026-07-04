"""
Database setup — supports SQLite (dev) and TimescaleDB/PostgreSQL (prod).

TimescaleDB hypertable setup runs automatically on first start when
`USE_TIMESCALE=true` is detected. Hypertables partition options_flow by
detected_at with 1-day chunks and compress chunks older than 7 days.
"""
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine, async_sessionmaker
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy import text
import logging

from app.config import get_settings

settings = get_settings()
logger = logging.getLogger(__name__)

# Convert postgres:// to postgresql+asyncpg:// for async support
_db_url = settings.database_url
if _db_url.startswith("postgresql://") or _db_url.startswith("postgres://"):
    _db_url = _db_url.replace("postgresql://", "postgresql+asyncpg://", 1)
    _db_url = _db_url.replace("postgres://", "postgresql+asyncpg://", 1)

_is_sqlite = "sqlite" in _db_url
_engine_kwargs: dict = {
    "echo": not settings.is_production,
    "pool_pre_ping": True,
}
if not _is_sqlite:
    _engine_kwargs["pool_size"] = 10 if settings.use_timescale else 5
    _engine_kwargs["max_overflow"] = 20 if settings.use_timescale else 10
else:
    _engine_kwargs["connect_args"] = {"check_same_thread": False}

engine = create_async_engine(_db_url, **_engine_kwargs)

AsyncSessionLocal = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


async def get_db():
    async with AsyncSessionLocal() as session:
        yield session


async def init_db() -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    if settings.use_timescale:
        await _setup_timescale()


async def _setup_timescale() -> None:
    """Convert options_flow to a TimescaleDB hypertable and set up compression."""
    async with AsyncSessionLocal() as session:
        try:
            # Check if already a hypertable
            result = await session.execute(text(
                "SELECT COUNT(*) FROM timescaledb_information.hypertables "
                "WHERE hypertable_name = 'options_flow'"
            ))
            count = result.scalar()
            if count == 0:
                await session.execute(text(
                    "SELECT create_hypertable('options_flow', 'detected_at', "
                    "chunk_time_interval => INTERVAL '1 day', if_not_exists => TRUE)"
                ))
                await session.execute(text(
                    "ALTER TABLE options_flow SET ("
                    "timescaledb.compress, "
                    "timescaledb.compress_segmentby = 'ticker,side'"
                    ")"
                ))
                await session.execute(text(
                    "SELECT add_compression_policy('options_flow', INTERVAL '7 days', if_not_exists => TRUE)"
                ))
                logger.info("TimescaleDB: options_flow hypertable created with compression")
            # Create continuous aggregate for 5-min OHLCV view
            await session.execute(text("""
                CREATE MATERIALIZED VIEW IF NOT EXISTS flow_5min
                WITH (timescaledb.continuous, timescaledb.materialized_only = false) AS
                SELECT
                    time_bucket('5 minutes', detected_at) AS bucket,
                    ticker, side,
                    SUM(premium) AS total_premium,
                    AVG(score) AS avg_score,
                    COUNT(*) AS flow_count,
                    SUM(CASE WHEN is_sweep THEN 1 ELSE 0 END) AS sweep_count
                FROM options_flow
                GROUP BY bucket, ticker, side
                WITH NO DATA
            """))
            await session.commit()
            logger.info("TimescaleDB: continuous aggregates ready")
        except Exception as e:
            logger.warning("TimescaleDB setup partial (may be running SQLite fallback): %s", e)
