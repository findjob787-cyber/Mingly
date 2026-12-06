"""
MongoDB connection (MongoDB Atlas, via PyMongo's native async client).

One client per process, created on first use. The URL and database name come
from .env (MONGODB_URL / MONGODB_DB) - never hard-code them.
"""
from __future__ import annotations

import logging

from pymongo import AsyncMongoClient
from pymongo.asynchronous.database import AsyncDatabase

from src.config import get_settings

settings = get_settings()
log = logging.getLogger("mingly.db")

if not settings.mongodb_url.startswith(("mongodb://", "mongodb+srv://")):
    raise RuntimeError(
        "MONGODB_URL must be a MongoDB connection string, e.g. "
        "mongodb+srv://<user>:<url-encoded-password>@<cluster>.mongodb.net/"
    )

_client: AsyncMongoClient | None = None


def get_client() -> AsyncMongoClient:
    global _client
    if _client is None:
        _client = AsyncMongoClient(
            settings.mongodb_url,
            tz_aware=True,                      # datetimes come back timezone-aware (UTC)
            maxPoolSize=settings.db_pool_size,
            minPoolSize=0,
            serverSelectionTimeoutMS=settings.db_connect_timeout_ms,
            connectTimeoutMS=settings.db_connect_timeout_ms,
            retryWrites=True,
            appname="mingly",
        )
    return _client


def get_database() -> AsyncDatabase:
    return get_client()[settings.mongodb_db]


def collection(name: str):
    return get_database()[name]


async def close_client() -> None:
    global _client
    if _client is not None:
        await _client.close()
        _client = None
