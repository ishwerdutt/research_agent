import asyncio
from datetime import UTC, datetime
import json
import logging
from typing import Any, AsyncIterator
from uuid import uuid4

from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

from athena.kg.storage.repositories import InMemoryKGStore
from athena.kg.workflow import IngestionDependencies, build_ingestion_graph

logger = logging.getLogger(__name__)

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
        on_persisted: Any | None = None,
    ) -> None:
        self._store = store
        self._checkpointer = checkpointer or MemorySaver()
        self._graph = build_ingestion_graph(deps, checkpointer=self._checkpointer)
        self._on_persisted = on_persisted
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
            raise KeyError(
                f"Job '{job_id}' checkpoint is unavailable (server may have restarted)."
            )
        if job.get("status") != "interrupted":
            raise ValueError(
                f"Job '{job_id}' is not awaiting review (status={job.get('status')!r})."
            )
        existing = self._tasks.get(job_id)
        if existing is not None and not existing.done():
            raise ValueError(f"Job '{job_id}' already has an active task running.")
        # Verify the checkpoint still exists (MemorySaver state is lost on restart).
        state = await self._graph.aget_state({"configurable": {"thread_id": job_id}})
        if state is None or not getattr(state, "next", None):
            raise KeyError(
                f"Job '{job_id}' checkpoint is unavailable (server may have restarted)."
            )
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

        current_task = asyncio.current_task()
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
                            "warnings": job.get("parser_warnings", []),
                        },
                    )
                    break

                for stage_name, stage_output in update.items():
                    pct = _STAGE_PROGRESS.get(stage_name, job["progress_pct"])
                    job["current_stage"] = stage_name
                    job["progress_pct"] = pct
                    warnings: list[str] = []
                    if isinstance(stage_output, dict):
                        raw_warnings = stage_output.get("parser_warnings")
                        if isinstance(raw_warnings, list) and raw_warnings:
                            warnings = [str(w) for w in raw_warnings]
                            job["parser_warnings"] = warnings
                            if doc_id in self._store.documents:
                                self._store.documents[doc_id]["parser_warnings"] = warnings
                    event_payload: dict[str, Any] = {
                        "event": "progress",
                        "stage": stage_name,
                        "progress_pct": pct,
                    }
                    if warnings:
                        event_payload["warnings"] = warnings
                    await self._publish(job_id, event_payload)

            if not interrupted:
                # Save snapshot before publishing completion, without failing an already-indexed job
                # if snapshot persistence hits a transient disk error.
                if callable(self._on_persisted):
                    try:
                        await self._on_persisted() if asyncio.iscoroutinefunction(self._on_persisted) else await asyncio.to_thread(self._on_persisted)
                    except Exception:
                        logger.exception("Failed to persist KG snapshot after job %s", job_id)
                job["status"] = "completed"
                job["progress_pct"] = 100
                job["pending_merge_ids"] = []
                await self._publish(
                    job_id,
                    {
                        "event": "completed",
                        "stage": "graph_persister",
                        "progress_pct": 100,
                        "warnings": job.get("parser_warnings", []),
                    },
                )
        except Exception as exc:
            logger.exception("KG ingestion job %s failed", job_id)
            job["status"] = "failed"
            job["error_message"] = str(exc)
            if doc_id in self._store.documents:
                self._store.documents[doc_id]["ingest_status"] = "failed"
                self._store.documents[doc_id]["error_message"] = str(exc)
            await self._publish(
                job_id,
                {"event": "failed", "stage": job["current_stage"], "error": str(exc)},
            )
        finally:
            if self._tasks.get(job_id) is current_task:
                self._tasks.pop(job_id, None)

    async def publish_progress(self, job_id: str, event: dict[str, Any]) -> None:
        """Publish an intermediate progress event (clamped monotonically)."""
        job = self._store.jobs.get(job_id)
        if job is not None:
            if job.get("status") in {"interrupted", "completed", "failed"}:
                return
            if "progress_pct" in event:
                new_pct = max(int(job.get("progress_pct", 0)), int(event["progress_pct"]))
                job["progress_pct"] = min(99, new_pct)
                event = {**event, "progress_pct": job["progress_pct"]}
        await self._publish(job_id, event)

    async def _publish(self, job_id: str, event: dict[str, Any]) -> None:
        for q in list(self._subscribers.get(job_id, [])):
            if q.full():
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            q.put_nowait(event)

    async def subscribe(self, job_id: str) -> AsyncIterator[str]:
        """Yield SSE-formatted data frames for a job until completion, review gate, or failure."""
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=128)
        self._subscribers.setdefault(job_id, []).append(q)
        try:
            job = self._store.jobs.get(job_id)
            if job is not None:
                status = job["status"]
                if status == "interrupted":
                    initial = {
                        "event": "awaiting_review",
                        "status": status,
                        "stage": job["current_stage"],
                        "progress_pct": job["progress_pct"],
                        "pending_merge_ids": job.get("pending_merge_ids", []),
                        "warnings": job.get("parser_warnings", []),
                    }
                    yield f"data: {json.dumps(initial)}\n\n"
                    return
                if status == "completed":
                    initial = {
                        "event": "completed",
                        "status": status,
                        "stage": job["current_stage"],
                        "progress_pct": 100,
                        "warnings": job.get("parser_warnings", []),
                    }
                    yield f"data: {json.dumps(initial)}\n\n"
                    return
                if status == "failed":
                    initial = {
                        "event": "failed",
                        "status": status,
                        "stage": job["current_stage"],
                        "progress_pct": job["progress_pct"],
                        "error": job.get("error_message"),
                    }
                    yield f"data: {json.dumps(initial)}\n\n"
                    return
                initial = {
                    "event": "snapshot",
                    "status": status,
                    "stage": job["current_stage"],
                    "progress_pct": job["progress_pct"],
                    "warnings": job.get("parser_warnings", []),
                }
                yield f"data: {json.dumps(initial)}\n\n"

            while True:
                event = await q.get()
                yield f"data: {json.dumps(event)}\n\n"
                if event.get("event") in {"completed", "failed", "awaiting_review"}:
                    return
        finally:
            subs = self._subscribers.get(job_id, [])
            if q in subs:
                subs.remove(q)
            if not subs:
                self._subscribers.pop(job_id, None)

    async def wait_for_job(self, job_id: str) -> None:
        task = self._tasks.get(job_id)
        if task is not None:
            await task
