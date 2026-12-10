from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from athena.api.dependencies import AppContainer
from athena.api.routes import citations, entities, graph, papers, reviews


def create_app(container: AppContainer | None = None) -> FastAPI:
    """Create and configure the Athena Knowledge Graph FastAPI application."""
    app = FastAPI(
        title="Athena Research Knowledge Graph API",
        version="0.1.0",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.state.container = container or AppContainer()

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    prefix = "/api/v1"
    app.include_router(papers.router, prefix=prefix)
    app.include_router(graph.router, prefix=prefix)
    app.include_router(entities.router, prefix=prefix)
    app.include_router(citations.router, prefix=prefix)
    app.include_router(reviews.router, prefix=prefix)
    return app
