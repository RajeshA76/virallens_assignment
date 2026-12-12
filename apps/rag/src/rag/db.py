"""Postgres connection pool (replaces bootdev's pickle/.npy cache files)."""

from __future__ import annotations

import logging
import time
from contextlib import contextmanager
from functools import lru_cache
from importlib import resources
from typing import Iterator

import psycopg
from pgvector.psycopg import register_vector
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from rag.config import get_settings

log = logging.getLogger(__name__)


def _configure(conn: psycopg.Connection) -> None:
    register_vector(conn)


@lru_cache
def get_pool() -> ConnectionPool:
    return ConnectionPool(
        get_settings().database_url,
        min_size=1,
        max_size=10,
        kwargs={"row_factory": dict_row},
        configure=_configure,
        open=True,
    )


@contextmanager
def connection() -> Iterator[psycopg.Connection]:
    """A pooled connection inside a transaction (commit on success, rollback on error)."""
    with get_pool().connection() as conn:
        yield conn


def init_db(wait_s: float = 60.0) -> None:
    """Apply schema.sql. public.documents is created by the Express API's migration, so on a
    fresh database wait for it rather than failing when both services start together."""
    sql = resources.files("rag").joinpath("schema.sql").read_text()
    deadline = time.monotonic() + wait_s
    with psycopg.connect(get_settings().database_url, autocommit=True) as conn:
        while conn.execute("SELECT to_regclass('public.documents') IS NULL AS missing").fetchone()[0]:
            if time.monotonic() > deadline:
                raise RuntimeError("public.documents does not exist; start the Express API first")
            log.warning("waiting for the Express API to create public.documents ...")
            time.sleep(2)
        conn.execute(sql)
