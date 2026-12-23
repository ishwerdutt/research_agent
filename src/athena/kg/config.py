from dataclasses import dataclass, field
import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[3] / ".env")
load_dotenv()


def _env_str(name: str, default: str) -> str:
    value = os.getenv(name, "").strip()
    return value or default


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    return int(raw)


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name, "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class KGConfig:
    """Configuration for the Knowledge Graph databases, parsers, and external APIs."""

    neo4j_uri: str = field(default_factory=lambda: _env_str("ATHENA_NEO4J_URI", "bolt://localhost:7687"))
    neo4j_user: str = field(default_factory=lambda: _env_str("ATHENA_NEO4J_USER", "neo4j"))
    neo4j_password: str = field(default_factory=lambda: _env_str("ATHENA_NEO4J_PASSWORD", "athena_dev_password"))

    postgres_dsn: str = field(
        default_factory=lambda: _env_str(
            "ATHENA_POSTGRES_DSN",
            "postgresql+asyncpg://athena:athena_dev_password@localhost:5432/athena",
        )
    )
    qdrant_url: str = field(default_factory=lambda: _env_str("ATHENA_QDRANT_URL", "http://localhost:6333"))
    grobid_url: str = field(default_factory=lambda: _env_str("ATHENA_GROBID_URL", "http://localhost:8070"))
    use_grobid: bool = field(default_factory=lambda: _env_bool("ATHENA_USE_GROBID", True))

    embedding_model: str = field(
        default_factory=lambda: _env_str("ATHENA_EMBEDDING_MODEL", "text-embedding-3-small")
    )
    embedding_dimensions: int = field(
        default_factory=lambda: _env_int("ATHENA_EMBEDDING_DIMENSIONS", 1536)
    )

    semantic_scholar_api_key: str | None = field(
        default_factory=lambda: os.getenv("ATHENA_S2_API_KEY", "").strip() or None
    )
    crossref_mailto: str | None = field(
        default_factory=lambda: os.getenv("ATHENA_CROSSREF_MAILTO", "").strip() or None
    )

    pdf_storage_dir: Path = field(
        default_factory=lambda: Path(
            _env_str("ATHENA_KG_PDF_DIR", "athena_workspace/kg_papers")
        )
    )
    max_chunks: int | None = field(
        default_factory=lambda: (
            int(os.getenv("ATHENA_KG_MAX_CHUNKS", "").strip())
            if os.getenv("ATHENA_KG_MAX_CHUNKS", "").strip()
            else None
        )
    )

    def __post_init__(self) -> None:
        if self.embedding_dimensions <= 0:
            raise ValueError("embedding_dimensions must be positive")
        if self.max_chunks is not None and self.max_chunks <= 0:
            raise ValueError("max_chunks must be positive when set")
        if not self.neo4j_uri:
            raise ValueError("neo4j_uri must not be empty")
        if not self.postgres_dsn:
            raise ValueError("postgres_dsn must not be empty")
        if not self.qdrant_url:
            raise ValueError("qdrant_url must not be empty")

    @property
    def postgres_psycopg_dsn(self) -> str:
        """Return a standard libpq/psycopg DSN (used by LangGraph PostgresSaver)."""
        if self.postgres_dsn.startswith("postgresql+asyncpg://"):
            return "postgresql://" + self.postgres_dsn.removeprefix("postgresql+asyncpg://")
        return self.postgres_dsn


def build_kg_chat_model(
    model_name: str,
    *,
    api_mode: str = "chat_completions",
    reasoning_effort: str | None = None,
    timeout: float = 45.0,
) -> object:
    """Create a ChatOpenAI client omitting unsupported temperature=0.0 on reasoning models."""
    from langchain_openai import ChatOpenAI

    kwargs: dict[str, object] = {"model": model_name, "timeout": timeout}
    if api_mode == "responses":
        kwargs["use_responses_api"] = True
    if reasoning_effort:
        kwargs["reasoning_effort"] = reasoning_effort
    return ChatOpenAI(**kwargs)
