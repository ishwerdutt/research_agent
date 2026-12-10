import asyncio
from datetime import UTC, datetime
import json
from typing import Any, AsyncIterator
from uuid import uuid4

from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

from athena.kg.storage.repositories import InMemoryKGStore
from athena.kg.workflow import IngestionDependencies, build_ingestion_graph

_STAGE_PROGRESS: dict[str, int] = {
    "document_loader": 12,
    "metadata_extractor": 22,
    "reference_extractor": 32,
    "entity_extractor": 48,
    "relationship_extractor": 64,
    "entity_resolver": 76,
    "human_merge_gate": 80,
    "citation_resolver": 86,
    "evidence_validator": 93,
    "graph_persister": 100,
}


class IngestionWorker:
    """Manages async LangGraph ingestion tasks, checkpointing, HITL resume, and SSE streams."""

    def __init__(
        self,
        *,
        store: InMemoryKGStore,
        deps: IngestionDependencies,
        checkpointer: Any | None = None,
    ) -> None:
        self._store = store
        self._checkpointer = checkpointer or MemorySaver()
        self._graph = build_ingestion_graph(deps, checkpointer=self._checkpointer)
        self._subscribers: dict[str, list[asyncio.Queue[dict[str, Any]]]] = {}
        self._tasks: dict[str, asyncio.Task[None]] = {}

    def enqueue(self, *, document_id: str, file_path: str) -> str:
        job_id = str(uuid4())
        now = datetime.now(UTC).isoformat()
        self._store.jobs[job_id] = {
            "job_id": job_id,
            "document_id": document_id,
            "status": "pending",
            "current_stage": "queued",
            "progress_pct": 0,
            "error_message": None,
            "pending_merge_ids": [],
            "created_at": now,
        }
        task = asyncio.create_task(
            self._run_graph(
                job_id=job_id,
                payload={"job_id": job_id, "document_id": document_id, "file_path": file_path},
            )
        )
        self._tasks[job_id] = task
        return job_id

    async def resume(self, job_id: str, decisions: dict[str, str]) -> None:
        job = self._store.jobs.get(job_id)
        if job is None:
            raise KeyError(f"Unknown job '{job_id}'")
        job["status"] = "running"
        task = asyncio.create_task(
            self._run_graph(job_id=job_id, payload=Command(resume=decisions))
        )
        self._tasks[job_id] = task

    async def _run_graph(self, *, job_id: str, payload: Any) -> None:
        job = self._store.jobs[job_id]
        doc_id = job["document_id"]
        job["status"] = "running"
        if doc_id in self._store.documents:
            self._store.documents[doc_id]["ingest_status"] = "processing"

        config = {"configurable": {"thread_id": job_id}}
        try:
            interrupted = False
            async for update in self._graph.astream(payload, config=config, stream_mode="updates"):
                if "__interrupt__" in update:
                    interrupted = True
                    intr = update["__interrupt__"][0].value
                    pending_list = intr.get("pending_merges", [])
                    merge_ids: list[str] = []
                    for item in pending_list:
                        mid = item["merge_id"]
                        merge_ids.append(mid)
                        self._store.pending_merges[mid] = {
                            **item,
                            "id": mid,
                            "job_id": job_id,
                            "decision": "pending",
                        }
                    job["status"] = "interrupted"
                    job["current_stage"] = "human_merge_gate"
                    job["progress_pct"] = _STAGE_PROGRESS["human_merge_gate"]
                    job["pending_merge_ids"] = merge_ids
                    if doc_id in self._store.documents:
                        self._store.documents[doc_id]["ingest_status"] = "awaiting_review"
                    await self._publish(
                        job_id,
                        {
                            "event": "awaiting_review",
                            "stage": "human_merge_gate",
                            "progress_pct": job["progress_pct"],
                            "pending_merge_ids": merge_ids,
                        },
                    )
                    break

                for stage_name in update:
                    pct = _STAGE_PROGRESS.get(stage_name, job["progress_pct"])
                    job["current_stage"] = stage_name
                    job["progress_pct"] = pct
                    await self._publish(
                        job_id,
                        {
                            "event": "progress",
                            "stage": stage_name,
                            "progress_pct": pct,
                        },
                    )

            if not interrupted:
                job["status"] = "completed"
                job["progress_pct"] = 100
                job["pending_merge_ids"] = []
                await self._publish(
                    job_id,
                    {"event": "completed", "stage": "graph_persister", "progress_pct": 100},
                )
        except Exception as exc:
            job["status"] = "failed"
            job["error_message"] = str(exc)
            if doc_id in self._store.documents:
                self._store.documents[doc_id]["ingest_status"] = "failed"
                self._store.documents[doc_id]["error_message"] = str(exc)
            await self._publish(
                job_id,
                {"event": "failed", "stage": job["current_stage"], "error": str(exc)},
            )

    async def _publish(self, job_id: str, event: dict[str, Any]) -> None:
        for q in list(self._subscribers.get(job_id, [])):
            await q.put(event)

    async def subscribe(self, job_id: str) -> AsyncIterator[str]:
        """Yield SSE-formatted data frames for a job until completion or failure."""
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._subscribers.setdefault(job_id, []).append(q)
        try:
            job = self._store.jobs.get(job_id)
            if job is not None:
                initial = {
                    "event": "snapshot",
                    "status": job["status"],
                    "stage": job["current_stage"],
                    "progress_pct": job["progress_pct"],
                }
                yield f"data: {json.dumps(initial)}\n\n"
                if job["status"] in {"completed", "failed"}:
                    return

            while True:
                event = await q.get()
                yield f"data: {json.dumps(event)}\n\n"
                if event.get("event") in {"completed", "failed", "awaiting_review"}:
                    return
        finally:
            subs = self._subscribers.get(job_id, [])
            if q in subs:
                subs.remove(q)

    async def wait_for_job(self, job_id: str) -> None:
        task = self._tasks.get(job_id)
        if task is not None:
            await task
