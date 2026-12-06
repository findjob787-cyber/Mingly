"""
Per-request database sessions and start-up (indexes) for MongoDB.

``get_db``           FastAPI dependency - one Session per request.
``AsyncSessionLocal`` for background tasks: ``async with AsyncSessionLocal() as db:``
``init_db``          connects, then creates every index the models declare.
"""
from __future__ import annotations

import logging
from typing import AsyncGenerator

from src.config import get_settings
from src.database import mongo
from src.database.orm import Base, Session, configure, create_indexes  # noqa: F401  (Base re-exported)

settings = get_settings()
log = logging.getLogger("mingly.db")


def AsyncSessionLocal() -> Session:  # noqa: N802 - kept for the existing call sites
    return Session()


async def get_db() -> AsyncGenerator[Session, None]:
    session = Session()
    try:
        yield session
    finally:
        await session.close()


async def init_db() -> None:
    """Connect to MongoDB and create indexes (safe to run on every start)."""
    from src.database import models  # noqa: F401  (registers the models)

    configure()
    await mongo.get_database().command("ping")
    n = await create_indexes()
    log.info("Database ready (MongoDB '%s', %d indexes).", settings.mongodb_db, n)
    print(f"[DB] MongoDB ready: database '{settings.mongodb_db}', {n} indexes.")


async def close_db() -> None:
    await mongo.close_client()
