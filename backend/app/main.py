from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from langgraph.checkpoint.postgres import PostgresSaver
from psycopg_pool import ConnectionPool
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from sqlalchemy import text

from app.api.routes_auth import router as auth_router
from app.api.routes_runs import policies_router, router as runs_router
from app.core.config import get_settings
from app.core.limiter import limiter
from app.core.observability import RequestLoggingMiddleware, configure_logging
from app.db.session import SessionLocal, init_db
from app.decision.loader import load_decision_rules
from app.graph.pipeline import build_graph
from app.policy.loader import load_policies
from app.risk.loader import load_risk_config

logger = logging.getLogger("agentrail.checkpoint")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    configure_logging(settings.log_level)
    init_db()

    checkpoint_pool: ConnectionPool | None = None
    try:
        if settings.checkpoint_enabled and settings.postgres_url:
            checkpoint_pool = ConnectionPool(
                settings.postgres_url,
                min_size=1,
                max_size=10,
                open=True,
                kwargs={"autocommit": True},
            )
            checkpointer = PostgresSaver(checkpoint_pool)
            checkpointer.setup()
            app.state.checkpointer = checkpointer
        else:
            app.state.checkpointer = None
            logger.warning(
                "CHECKPOINT_ENABLED is false or POSTGRES_URL is unset — runs will not "
                "survive a restart."
            )

        app.state.policies = load_policies(settings.policy_file_path)
        app.state.risk_config = load_risk_config(settings.risk_policy_file_path)
        app.state.decision_rules = load_decision_rules(settings.decision_policy_file_path)

        app.state.graph = build_graph(
            app.state.checkpointer,
            SessionLocal,
            app.state.policies,
            settings.allowed_test_commands_list,
            app.state.risk_config,
            app.state.decision_rules,
        )

        yield
    finally:
        if checkpoint_pool is not None:
            checkpoint_pool.close()


settings = get_settings()

app = FastAPI(title="Agentrail API", version="0.1.0", lifespan=lifespan)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
app.add_middleware(RequestLoggingMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(auth_router)
app.include_router(runs_router)
app.include_router(policies_router)


@app.get("/health")
def health() -> dict[str, str]:
    """Liveness: the process is up."""
    return {"status": "ok", "service": "agentrail"}


@app.get("/ready")
def ready() -> dict[str, str]:
    """Readiness: the process can reach its database."""
    db = SessionLocal()
    try:
        db.execute(text("SELECT 1"))
    except Exception:
        raise HTTPException(status_code=503, detail="database unavailable")
    finally:
        db.close()
    return {"status": "ready"}
