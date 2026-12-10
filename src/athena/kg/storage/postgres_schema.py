from typing import Any

POSTGRES_DDL_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS collections (
        id              UUID PRIMARY KEY,
        name            TEXT NOT NULL,
        description     TEXT,
        created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    """.strip(),
    """
    CREATE TABLE IF NOT EXISTS documents (
        id               UUID PRIMARY KEY,
        sha256           CHAR(64) UNIQUE NOT NULL,
        filename         TEXT NOT NULL,
        storage_path     TEXT NOT NULL,
        file_size_bytes  BIGINT NOT NULL,
        page_count       INTEGER,
        doi              TEXT,
        title            TEXT,
        publication_year INTEGER,
        ingest_status    TEXT NOT NULL CHECK (ingest_status IN (
                             'queued', 'processing', 'awaiting_review', 'indexed', 'failed'
                         )),
        neo4j_paper_id   TEXT UNIQUE,
        error_message    TEXT,
        created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at       TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    """.strip(),
    "CREATE INDEX IF NOT EXISTS idx_documents_doi ON documents(doi) WHERE doi IS NOT NULL;",
    "CREATE INDEX IF NOT EXISTS idx_documents_status ON documents(ingest_status);",
    """
    CREATE TABLE IF NOT EXISTS document_collections (
        collection_id   UUID REFERENCES collections(id) ON DELETE CASCADE,
        document_id     UUID REFERENCES documents(id) ON DELETE CASCADE,
        added_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        PRIMARY KEY (collection_id, document_id)
    );
    """.strip(),
    """
    CREATE TABLE IF NOT EXISTS ingestion_jobs (
        id              UUID PRIMARY KEY,
        document_id     UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
        thread_id       TEXT NOT NULL UNIQUE,
        current_stage   TEXT NOT NULL,
        progress_pct    INTEGER NOT NULL DEFAULT 0 CHECK (progress_pct BETWEEN 0 AND 100),
        status          TEXT NOT NULL CHECK (status IN (
                            'pending', 'running', 'interrupted', 'completed', 'failed'
                        )),
        token_usage     JSONB NOT NULL DEFAULT '{}'::jsonb,
        started_at      TIMESTAMPTZ,
        completed_at    TIMESTAMPTZ,
        created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    """.strip(),
    """
    CREATE TABLE IF NOT EXISTS ingestion_events (
        id              BIGSERIAL PRIMARY KEY,
        job_id          UUID NOT NULL REFERENCES ingestion_jobs(id) ON DELETE CASCADE,
        stage           TEXT NOT NULL,
        message         TEXT NOT NULL,
        payload         JSONB NOT NULL DEFAULT '{}'::jsonb,
        created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    """.strip(),
    """
    CREATE TABLE IF NOT EXISTS pending_entity_merges (
        id                    UUID PRIMARY KEY,
        job_id                UUID NOT NULL REFERENCES ingestion_jobs(id) ON DELETE CASCADE,
        candidate_name        TEXT NOT NULL,
        candidate_type        TEXT NOT NULL,
        candidate_context     TEXT NOT NULL,
        target_neo4j_id       TEXT NOT NULL,
        target_canonical_name TEXT NOT NULL,
        similarity_score      REAL NOT NULL,
        llm_rationale         TEXT,
        decision              TEXT NOT NULL DEFAULT 'pending' CHECK (decision IN (
                                  'pending', 'approved_merge', 'rejected_new_entity'
                              )),
        decided_at            TIMESTAMPTZ,
        created_at            TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    """.strip(),
    """
    CREATE TABLE IF NOT EXISTS external_metadata_cache (
        lookup_key      TEXT PRIMARY KEY,
        provider        TEXT NOT NULL,
        payload         JSONB NOT NULL,
        fetched_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    """.strip(),
)


class PostgresStorage:
    """Async PostgreSQL connection and schema manager for operational KG metadata."""

    def __init__(self, dsn: str) -> None:
        self._dsn = dsn
        self._engine: Any = None

    def _ensure_engine(self) -> Any:
        if self._engine is None:
            from sqlalchemy.ext.asyncio import create_async_engine

            self._engine = create_async_engine(self._dsn, pool_pre_ping=True)
        return self._engine

    async def initialize_schema(self) -> None:
        """Create all operational tables and indexes idempotently."""
        from sqlalchemy import text

        engine = self._ensure_engine()
        async with engine.begin() as conn:
            for statement in POSTGRES_DDL_STATEMENTS:
                await conn.execute(text(statement))

    async def health_check(self) -> bool:
        """Return True if PostgreSQL responds to a lightweight SELECT 1 query."""
        from sqlalchemy import text

        engine = self._ensure_engine()
        async with engine.connect() as conn:
            result = await conn.execute(text("SELECT 1"))
            return result.scalar() == 1

    async def close(self) -> None:
        """Dispose the async SQLAlchemy engine pool."""
        if self._engine is not None:
            await self._engine.dispose()
            self._engine = None
