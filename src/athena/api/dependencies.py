import asyncio
import os
from pathlib import Path
from typing import Any

from fastapi import Request
from langchain_core.language_models import BaseChatModel

from athena.api.worker import IngestionWorker
from athena.config import AthenaConfig
from athena.kg.config import KGConfig, build_kg_chat_model
from athena.kg.intelligence import ContextualExplainer
from athena.kg.storage.repositories import InMemoryKGStore
from athena.kg.storage.snapshot import (
    build_ingestion_dependencies,
    build_snapshot_payload,
    load_kg_snapshot,
    write_snapshot_payload,
)


class AppContainer:
    """Application service container wiring KG storage, LangGraph worker, explainer, and AgentService."""

    def __init__(
        self,
        *,
        kg_config: KGConfig | None = None,
        store: InMemoryKGStore | None = None,
        llm: BaseChatModel | None = None,
        pdf_dir: Path | None = None,
        http_client: object | None = None,
        workspace_base_dir: Path | None = None,
        agent_service: Any | None = None,
    ) -> None:
        self.kg_config = kg_config or KGConfig()
        self.workspace_base_dir = Path(
            workspace_base_dir
            or os.getenv("ATHENA_WORKSPACE", "").strip()
            or "athena_workspace"
        )
        self._snapshot_path: Path | None = (
            self.workspace_base_dir / "kg_store.json" if store is None else None
        )
        self.store = store or InMemoryKGStore()
        if self._snapshot_path is not None:
            load_kg_snapshot(self.store, self._snapshot_path)
        if pdf_dir is not None:
            self.pdf_dir = pdf_dir
        elif os.getenv("ATHENA_KG_PDF_DIR", "").strip():
            self.pdf_dir = self.kg_config.pdf_storage_dir
        else:
            self.pdf_dir = self.workspace_base_dir / "kg_papers"
        self.pdf_dir.mkdir(parents=True, exist_ok=True)
        self._agent_service = agent_service

        if llm is None:
            llm = self._build_default_chat_model()

        async def _on_chunk_progress(job_id: str, stage: str, done: int, total: int) -> None:
            if total <= 0:
                return
            lo, hi = (32, 48) if stage == "entity_extractor" else (48, 64)
            pct = lo + int((done / total) * (hi - lo))
            await self.worker.publish_progress(
                job_id,
                {
                    "event": "progress",
                    "stage": stage,
                    "progress_pct": pct,
                    "completed_chunks": done,
                    "total_chunks": total,
                },
            )

        deps = build_ingestion_dependencies(
            store=self.store,
            kg_config=self.kg_config,
            llm=llm,
            http_client=http_client,
            on_chunk_progress=_on_chunk_progress,
        )
        self.worker = IngestionWorker(
            store=self.store,
            deps=deps,
            on_persisted=self._save_snapshot if self._snapshot_path is not None else None,
        )
        self.explainer = ContextualExplainer(
            graph_port=self.store, passage_port=self.store, llm=llm
        )
        self._llm = llm
        self._snapshot_lock = asyncio.Lock()
        self.project_locks: dict[str, asyncio.Lock] = {}

    def get_project_lock(self, project_root: Path) -> asyncio.Lock:
        key = str(project_root.resolve())
        lock = self.project_locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self.project_locks[key] = lock
        return lock

    async def _save_snapshot(self) -> None:
        """Serialize snapshot payload on the event loop, then write atomically off-thread."""
        if self._snapshot_path is None:
            return
        async with self._snapshot_lock:
            payload = build_snapshot_payload(self.store)
            await asyncio.to_thread(write_snapshot_payload, payload, self._snapshot_path)

    def get_agent_service(self) -> Any:
        """Lazily build and return AgentService sharing this container's KG store (no split-brain)."""
        if self._agent_service is None:
            from athena.desktop.services.agent_service import AgentService
            from athena.engine.kg_bridge import EngineKGBridge

            shared_bridge = EngineKGBridge(
                workspace_base_dir=self.workspace_base_dir,
                athena_config=AthenaConfig(),
                kg_config=self.kg_config,
                llm=self._llm,
                store=self.store,
                snapshot_path=self._snapshot_path,
            )
            self._agent_service = AgentService(
                workspace_base_dir=self.workspace_base_dir,
                kg_bridge=shared_bridge,
            )
        return self._agent_service

    @staticmethod
    def _build_default_chat_model() -> BaseChatModel:
        cfg = AthenaConfig()
        return build_kg_chat_model(
            cfg.model_name,
            api_mode=cfg.api_mode,
            reasoning_effort=cfg.reasoning_effort,
            timeout=cfg.request_timeout_seconds,
        )  # type: ignore[return-value]


def get_container(request: Request) -> AppContainer:
    """FastAPI dependency returning the AppContainer attached to app.state."""
    return request.app.state.container
