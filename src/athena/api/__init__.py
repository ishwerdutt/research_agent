"""FastAPI application package for Athena Interactive Research Knowledge Graph."""

from athena.api.dependencies import AppContainer
from athena.api.main import create_app

__all__ = ["AppContainer", "create_app"]
