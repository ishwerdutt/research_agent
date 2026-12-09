"""Headless NDJSON engine exposing AgentService and EventBus to external app hosts."""

from athena.engine.protocol import (
    ENGINE_PROTOCOL_VERSION,
    EngineError,
    EngineRequest,
    EngineResponse,
    serialize_paper,
    serialize_project,
    serialize_turn_result,
)
from athena.engine.stdio_server import EngineServer

__all__ = [
    "ENGINE_PROTOCOL_VERSION",
    "EngineError",
    "EngineRequest",
    "EngineResponse",
    "EngineServer",
    "serialize_paper",
    "serialize_project",
    "serialize_turn_result",
]
