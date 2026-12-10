import asyncio
from datetime import UTC, datetime
import json
from pathlib import Path
from typing import Any
from uuid import uuid4

from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

from athena.config import AthenaConfig
from athena.core.events import AthenaEvent, EventBus, EventType
from athena.kg.config import KGConfig, build_kg_chat_model
from athena.kg.extraction import (
    StructuredEntityExtractor,
    StructuredRelationshipExtractor,
)
from athena.kg.intelligence import ContextualExplainer
from athena.kg.parsing import DocumentIngestionLoader, GrobidClient
from athena.kg.resolution import (
    AcademicMetadataClient,
    CitationPurposeClassifier,
    CitationResolver,
    EntityResolver,
)
from athena.kg.schemas import KGEdge, KGNode, PaperNode, RelationshipType
from athena.kg.storage.repositories import InMemoryKGStore
from athena.kg.validation import EvidenceValidator
from athena.kg.workflow import IngestionDependencies, build_ingestion_graph
from athena.research.models import DocumentChunk


class EngineKGBridge:
    """Synchronous bridge exposing the async Athena KG stack to EngineServer."""

    def __init__(
        self,
        *,
        workspace_base_dir: Path,
        athena_config: AthenaConfig,
        kg_config: KGConfig | None = None,
        event_bus: EventBus | None = None,
        llm: Any | None = None,
    ) -> None:
        self._kg_config = kg_config or KGConfig()
        self._snapshot_path = workspace_base_dir / "kg_store.json"
        self._event_bus = event_bus
        self._store = InMemoryKGStore()
        self._load_snapshot()

        if llm is None:
            llm = build_kg_chat_model(
                athena_config.model_name,
                api_mode=athena_config.api_mode,
                reasoning_effort=athena_config.reasoning_effort,
                timeout=athena_config.request_timeout_seconds,
            )

        grobid = (
            GrobidClient(self._kg_config.grobid_url)
            if self._kg_config.use_grobid
            else None
        )
        loader = DocumentIngestionLoader(
            grobid_client=grobid, use_grobid=self._kg_config.use_grobid
        )
        deps = IngestionDependencies(
            loader=loader,
            entity_extractor=StructuredEntityExtractor(llm),
            relationship_extractor=StructuredRelationshipExtractor(llm),
            entity_resolver=EntityResolver(catalog=self._store, llm=llm),
            citation_resolver=CitationResolver(
                paper_lookup=self._store,
                metadata_client=AcademicMetadataClient(
                    s2_api_key=self._kg_config.semantic_scholar_api_key,
                    crossref_mailto=self._kg_config.crossref_mailto,
                    cache=self._store,
                ),
                purpose_classifier=CitationPurposeClassifier(llm=llm),
            ),
            evidence_validator=EvidenceValidator(),
            persister=self._store,
        )
        self._checkpointer = MemorySaver()
        self._graph = build_ingestion_graph(deps, checkpointer=self._checkpointer)
        self._explainer = ContextualExplainer(
            graph_port=self._store, passage_port=self._store, llm=llm
        )

    def ingest_paper(
        self,
        *,
        project_id: str,
        pdf_path: str,
        document_id: str | None = None,
    ) -> dict[str, Any]:
        """Run the 9-stage LangGraph ingestion pipeline synchronously for the stdio engine."""
        doc_id = document_id or Path(pdf_path).stem
        job_id = str(uuid4())
        self._store.documents[doc_id] = {
            "id": doc_id,
            "project_id": project_id,
            "filename": Path(pdf_path).name,
            "storage_path": pdf_path,
            "title": Path(pdf_path).stem,
            "ingest_status": "processing",
            "last_job_id": job_id,
        }
        result = asyncio.run(
            self._run_graph(
                job_id=job_id,
                doc_id=doc_id,
                payload={
                    "job_id": job_id,
                    "document_id": doc_id,
                    "file_path": pdf_path,
                },
            )
        )
        self._save_snapshot()
        return result

    def decide_merge(self, *, merge_id: str, decision: str) -> dict[str, Any]:
        merge = self._store.pending_merges.get(merge_id)
        if merge is None:
            raise KeyError(f"Unknown merge_id '{merge_id}'")
        merge["decision"] = decision
        merge["decided_at"] = datetime.now(UTC).isoformat()

        job_id = merge["job_id"]
        job_merges = [
            m for m in self._store.pending_merges.values() if m["job_id"] == job_id
        ]
        still_pending = [m for m in job_merges if m["decision"] == "pending"]
        resumed_result: dict[str, Any] | None = None
        if not still_pending:
            decisions = {m["id"]: m["decision"] for m in job_merges}
            resumed_result = asyncio.run(
                self._run_graph(
                    job_id=job_id,
                    doc_id=merge["document_id"],
                    payload=Command(resume=decisions),
                )
            )
            self._save_snapshot()
        return {
            "merge_id": merge_id,
            "decision": decision,
            "job_resumed": not still_pending,
            "result": resumed_result,
        }

    def neighborhood(self, params: dict[str, Any]) -> dict[str, Any]:
        cursor = params.get("cursor")
        offset = int(cursor) if isinstance(cursor, str) and cursor.isdigit() else 0
        et = params.get("entity_types") or []
        rt = params.get("relationship_types") or []
        return asyncio.run(
            self._store.get_neighborhood(
                seed_id=params.get("seed_id") or None,
                paper_id=params.get("paper_id") or None,
                depth=int(params.get("depth", 1)),
                limit=int(params.get("limit", 50)),
                offset=offset,
                entity_types=set(et) if et else None,
                relationship_types=set(rt) if rt else None,
            )
        )

    def expand_node(self, params: dict[str, Any]) -> dict[str, Any]:
        node_id = str(params["node_id"])
        exclude_ids = set(params.get("exclude_ids") or [])
        et = params.get("entity_types") or []
        rt = params.get("relationship_types") or []
        res = asyncio.run(
            self._store.get_neighborhood(
                seed_id=node_id,
                paper_id=params.get("paper_id") or None,
                depth=1,
                limit=int(params.get("limit", 30)),
                entity_types=set(et) if et else None,
                relationship_types=set(rt) if rt else None,
            )
        )
        res["nodes"] = [n for n in res["nodes"] if n["id"] not in exclude_ids]
        return res

    def search(self, params: dict[str, Any]) -> dict[str, Any]:
        et = params.get("entity_types") or []
        nodes = asyncio.run(
            self._store.search_entities(
                str(params.get("query") or ""),
                entity_types=set(et) if et else None,
                limit=int(params.get("limit", 20)),
            )
        )
        return {"nodes": nodes}

    def find_path(self, params: dict[str, Any]) -> dict[str, Any]:
        return asyncio.run(
            self._store.find_shortest_path(
                str(params["source_id"]),
                str(params["target_id"]),
                max_hops=int(params.get("max_hops", 4)),
            )
        )

    def explain_entity(self, params: dict[str, Any]) -> dict[str, Any]:
        entity_id = str(params["entity_id"])
        explanation = asyncio.run(
            self._explainer.explain(
                entity_id,
                question=params.get("question") or None,
                paper_id=params.get("paper_id") or None,
                synthesize=bool(params.get("synthesize", True)),
            )
        )
        if explanation is None:
            raise KeyError(f"Entity '{entity_id}' not found")
        summary = asyncio.run(self._store.get_entity_summary(entity_id))
        return {
            "entity": summary,
            "explanation": explanation.model_dump(mode="json"),
        }

    def list_merges(self) -> dict[str, Any]:
        pending = [
            m
            for m in self._store.pending_merges.values()
            if m.get("decision") == "pending"
        ]
        return {"merges": pending}

    def paper_highlights(self, document_id: str) -> dict[str, Any]:
        highlights: list[dict[str, Any]] = []
        for edge in self._store.edges.values():
            if edge.source_document_id != document_id:
                continue
            target = self._store.nodes.get(edge.target_id)
            highlights.append(
                {
                    "edge_id": edge.id,
                    "relationship_type": edge.relationship_type.value,
                    "entity_id": edge.target_id,
                    "entity_name": target.canonical_name if target else edge.target_id,
                    "entity_type": target.entity_type.value if target else None,
                    "page_number": edge.page_number or 1,
                    "section": edge.section,
                    "supporting_evidence": edge.supporting_evidence,
                    "citation_marker": edge.citation_marker,
                }
            )
        return {"document_id": document_id, "highlights": highlights}

    def paper_citations(self, document_id: str) -> dict[str, Any]:
        citations: list[dict[str, Any]] = []
        for edge in self._store.edges.values():
            if edge.relationship_type != RelationshipType.CITES:
                continue
            if edge.source_document_id != document_id:
                continue
            target = self._store.nodes.get(edge.target_id)
            citations.append(
                {
                    "edge_id": edge.id,
                    "target_paper_id": edge.target_id,
                    "title": target.title
                    if isinstance(target, PaperNode)
                    else (target.canonical_name if target else edge.target_id),
                    "doi": target.doi if isinstance(target, PaperNode) else None,
                    "ingested": target.ingested if isinstance(target, PaperNode) else False,
                    "citation_purpose": edge.citation_purpose.value
                    if edge.citation_purpose
                    else None,
                    "citation_marker": edge.citation_marker,
                    "supporting_evidence": edge.supporting_evidence,
                    "page_number": edge.page_number,
                    "section": edge.section,
                }
            )
        return {"document_id": document_id, "citations": citations}

    async def _run_graph(
        self, *, job_id: str, doc_id: str, payload: Any
    ) -> dict[str, Any]:
        config = {"configurable": {"thread_id": job_id}}
        interrupted = False
        pending_merge_ids: list[str] = []
        persisted_paper_id: str | None = None

        async for update in self._graph.astream(
            payload, config=config, stream_mode="updates"
        ):
            if "__interrupt__" in update:
                interrupted = True
                intr = update["__interrupt__"][0].value
                for item in intr.get("pending_merges", []):
                    mid = item["merge_id"]
                    pending_merge_ids.append(mid)
                    self._store.pending_merges[mid] = {
                        **item,
                        "id": mid,
                        "job_id": job_id,
                        "document_id": doc_id,
                        "decision": "pending",
                    }
                if doc_id in self._store.documents:
                    self._store.documents[doc_id]["ingest_status"] = "awaiting_review"
                self._emit(
                    "kg_progress",
                    {
                        "job_id": job_id,
                        "document_id": doc_id,
                        "stage": "human_merge_gate",
                        "status": "awaiting_review",
                        "pending_merge_ids": pending_merge_ids,
                    },
                )
                break

            for stage_name, stage_data in update.items():
                if isinstance(stage_data, dict) and stage_data.get("persisted_paper_id"):
                    persisted_paper_id = str(stage_data["persisted_paper_id"])
                self._emit(
                    "kg_progress",
                    {
                        "job_id": job_id,
                        "document_id": doc_id,
                        "stage": stage_name,
                        "status": "running",
                    },
                )

        status = "awaiting_review" if interrupted else "indexed"
        if not interrupted:
            self._emit(
                "kg_progress",
                {
                    "job_id": job_id,
                    "document_id": doc_id,
                    "stage": "graph_persister",
                    "status": "indexed",
                    "paper_id": persisted_paper_id,
                },
            )
        return {
            "job_id": job_id,
            "document_id": doc_id,
            "status": status,
            "paper_id": persisted_paper_id,
            "pending_merge_ids": pending_merge_ids,
            "node_count": len(self._store.nodes),
            "edge_count": len(self._store.edges),
        }

    def _emit(self, status_kind: str, payload: dict[str, Any]) -> None:
        if self._event_bus is not None:
            event_type = (
                EventType.APPROVAL_REQUIRED
                if payload.get("status") == "awaiting_review"
                else EventType.AGENT_COMPLETED
                if payload.get("status") == "indexed"
                else EventType.TOOL_EXECUTION_STARTED
            )
            self._event_bus.publish(
                AthenaEvent(
                    event_type=event_type,
                    agent_name="kg_pipeline",
                    payload={"kind": status_kind, **payload},
                )
            )

    def _save_snapshot(self) -> None:
        self._snapshot_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "nodes": [n.model_dump(mode="json") for n in self._store.nodes.values()],
            "edges": [e.model_dump(mode="json") for e in self._store.edges.values()],
            "documents": self._store.documents,
            "chunks_by_doc": {
                doc_id: [c.model_dump(mode="json") for c in chunks]
                for doc_id, chunks in self._store.chunks_by_doc.items()
            },
            "pending_merges": self._store.pending_merges,
        }
        self._snapshot_path.write_text(json.dumps(payload), encoding="utf-8")

    def _load_snapshot(self) -> None:
        if not self._snapshot_path.is_file():
            return
        try:
            data = json.loads(self._snapshot_path.read_text(encoding="utf-8"))
        except Exception:
            return
        for raw_node in data.get("nodes", []):
            if raw_node.get("entity_type") == "Paper":
                if not str(raw_node.get("title") or "").strip():
                    raw_node = {
                        **raw_node,
                        "title": raw_node.get("canonical_name") or "Untitled Paper",
                    }
                node: KGNode = PaperNode.model_validate(raw_node)
            else:
                node = KGNode.model_validate(raw_node)
            self._store.nodes[node.id] = node
        for raw_edge in data.get("edges", []):
            edge = KGEdge.model_validate(raw_edge)
            self._store.edges[edge.id] = edge
        self._store.documents = dict(data.get("documents", {}))
        self._store.pending_merges = dict(data.get("pending_merges", {}))
        for doc_id, raw_chunks in data.get("chunks_by_doc", {}).items():
            self._store.chunks_by_doc[doc_id] = [
                DocumentChunk.model_validate(c) for c in raw_chunks
            ]
