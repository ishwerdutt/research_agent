import os

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from athena.api.dependencies import AppContainer
from athena.api.routes import citations, entities, graph, papers, reviews, workbench

_DEFAULT_CORS_ORIGINS: list[str] = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:4173",
    "http://127.0.0.1:4173",
]


def _allowed_cors_origins() -> list[str]:
    raw = os.getenv("ATHENA_CORS_ORIGINS", "").strip()
    if not raw:
        return list(_DEFAULT_CORS_ORIGINS)
    origins = [origin.strip() for origin in raw.split(",") if origin.strip()]
    return origins or list(_DEFAULT_CORS_ORIGINS)


def create_app(container: AppContainer | None = None) -> FastAPI:
    """Create and configure the Athena Research Workbench & Knowledge Graph API."""
    app = FastAPI(
        title="Athena Research Workbench API",
        version="0.2.0",
    )
    allowed_origins = _allowed_cors_origins()
    app.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins,
        allow_credentials="*" not in allowed_origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.state.container = container or AppContainer()

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    prefix = "/api/v1"
    app.include_router(workbench.router, prefix=prefix)
    app.include_router(papers.router, prefix=prefix)
    app.include_router(graph.router, prefix=prefix)
    app.include_router(entities.router, prefix=prefix)
    app.include_router(citations.router, prefix=prefix)
    app.include_router(reviews.router, prefix=prefix)
    return app
