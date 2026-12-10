import pytest

from athena.kg.config import KGConfig, build_kg_chat_model


def test_kg_config_defaults_and_psycopg_dsn(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in (
        "ATHENA_NEO4J_URI",
        "ATHENA_NEO4J_USER",
        "ATHENA_NEO4J_PASSWORD",
        "ATHENA_POSTGRES_DSN",
        "ATHENA_QDRANT_URL",
        "ATHENA_GROBID_URL",
        "ATHENA_USE_GROBID",
        "ATHENA_EMBEDDING_MODEL",
        "ATHENA_EMBEDDING_DIMENSIONS",
    ):
        monkeypatch.delenv(var, raising=False)

    cfg = KGConfig()
    assert cfg.neo4j_uri == "bolt://localhost:7687"
    assert cfg.use_grobid is True
    assert cfg.embedding_dimensions == 1536
    assert cfg.postgres_psycopg_dsn.startswith("postgresql://")
    assert "+asyncpg" not in cfg.postgres_psycopg_dsn


def test_kg_config_env_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ATHENA_NEO4J_URI", "bolt://neo4j.internal:7687")
    monkeypatch.setenv("ATHENA_USE_GROBID", "false")
    monkeypatch.setenv("ATHENA_EMBEDDING_DIMENSIONS", "768")

    cfg = KGConfig()
    assert cfg.neo4j_uri == "bolt://neo4j.internal:7687"
    assert cfg.use_grobid is False
    assert cfg.embedding_dimensions == 768


def test_kg_config_rejects_invalid_dimensions() -> None:
    with pytest.raises(ValueError, match="embedding_dimensions"):
        KGConfig(embedding_dimensions=0)


def test_build_kg_chat_model_omits_unsupported_temperature(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-dummy")
    llm = build_kg_chat_model("gpt-6-luna", api_mode="chat_completions")
    assert getattr(llm, "temperature", "missing") is None
