from collections import deque
from datetime import UTC, datetime
import json
from typing import Any, Sequence

from athena.kg.resolution.entity_resolver import ExistingEntityRecord, PendingMergeItem
from athena.kg.resolution.normalizer import jaccard_token_similarity, normalize_entity_name
from athena.kg.schemas import (
    EntityType,
    EvidencePassage,
    KGEdge,
    KGNode,
    PaperNode,
    RelationshipType,
)
from athena.kg.storage.neo4j_schema import Neo4jStorage
from athena.research.models import DocumentChunk


class InMemoryKGStore:
    """In-memory implementation of KG storage, query, and job state ports for local/test runs."""

    def __init__(self) -> None:
        self.nodes: dict[str, KGNode] = {}
        self.edges: dict[str, KGEdge] = {}
        self.chunks_by_doc: dict[str, list[DocumentChunk]] = {}
        self.documents: dict[str, dict[str, Any]] = {}
        self.jobs: dict[str, dict[str, Any]] = {}
        self.pending_merges: dict[str, dict[str, Any]] = {}
        self.metadata_cache: dict[str, dict[str, Any]] = {}

    async def get(self, lookup_key: str) -> dict[str, Any] | None:
        return self.metadata_cache.get(lookup_key)

    async def set(self, lookup_key: str, provider: str, payload: dict[str, Any]) -> None:
        self.metadata_cache[lookup_key] = payload

    async def find_exact_or_alias(
        self, normalized_names: Sequence[str], entity_type: EntityType
    ) -> ExistingEntityRecord | None:
        target_set = set(normalized_names)
        for node in self.nodes.values():
            if node.entity_type != entity_type:
                continue
            node_norms = {
                normalize_entity_name(node.canonical_name),
                *(normalize_entity_name(a) for a in node.aliases),
            }
            if target_set & node_norms:
                return ExistingEntityRecord(
                    id=node.id,
                    entity_type=node.entity_type,
                    canonical_name=node.canonical_name,
                    aliases=list(node.aliases),
                    description=node.description,
                    doi=node.doi if isinstance(node, PaperNode) else None,
                )
        return None

    async def search_similar_vectors(
        self, query_text: str, entity_type: EntityType, *, top_k: int = 5
    ) -> list[tuple[ExistingEntityRecord, float]]:
        scored: list[tuple[ExistingEntityRecord, float]] = []
        for node in self.nodes.values():
            if node.entity_type != entity_type:
                continue
            sim = jaccard_token_similarity(query_text, f"{node.canonical_name} {node.description}")
            if sim > 0.0:
                scored.append(
                    (
                        ExistingEntityRecord(
                            id=node.id,
                            entity_type=node.entity_type,
                            canonical_name=node.canonical_name,
                            aliases=list(node.aliases),
                            description=node.description,
                        ),
                        sim,
                    )
                )
        scored.sort(key=lambda item: item[1], reverse=True)
        return scored[:top_k]

    async def find_paper(
        self, *, doi: str | None, normalized_title: str
    ) -> PaperNode | None:
        for node in self.nodes.values():
            if not isinstance(node, PaperNode):
                continue
            if doi and node.doi and node.doi.lower() == doi.lower():
                return node
            if normalized_title and normalize_entity_name(node.title) == normalized_title:
                return node
        return None

    async def persist_ingestion(
        self,
        *,
        document_id: str,
        paper_node: PaperNode,
        entities: Sequence[KGNode],
        edges: Sequence[KGEdge],
        cited_papers: Sequence[PaperNode],
        chunks: Sequence[DocumentChunk],
    ) -> str:
        orig_paper_id = paper_node.id
        # Upgrade existing stub PaperNode if DOI/title matches
        existing = await self.find_paper(
            doi=paper_node.doi,
            normalized_title=normalize_entity_name(paper_node.title),
        )
        effective_paper_id = existing.id if existing is not None else orig_paper_id
        if effective_paper_id != orig_paper_id:
            paper_node = paper_node.model_copy(update={"id": effective_paper_id})

        self.nodes[paper_node.id] = paper_node
        for ent in entities:
            if ent.id in self.nodes:
                prev = self.nodes[ent.id]
                merged_aliases = list(dict.fromkeys([*prev.aliases, *ent.aliases]))
                desc = ent.description if len(ent.description) > len(prev.description) else prev.description
                self.nodes[ent.id] = prev.model_copy(
                    update={"aliases": merged_aliases, "description": desc, "updated_at": datetime.now(UTC)}
                )
            else:
                self.nodes[ent.id] = ent

        for cited in cited_papers:
            if cited.id not in self.nodes:
                self.nodes[cited.id] = cited

        # Remove prior edges originating from this document so re-ingestion doesn't duplicate them.
        stale_edge_ids = [
            eid for eid, e in self.edges.items() if e.source_document_id == document_id
        ]
        for eid in stale_edge_ids:
            self.edges.pop(eid, None)

        for edge in edges:
            src_id = effective_paper_id if edge.source_id == orig_paper_id else edge.source_id
            dst_id = effective_paper_id if edge.target_id == orig_paper_id else edge.target_id
            if src_id == dst_id:
                continue
            updated_edge = edge.model_copy(update={"source_id": src_id, "target_id": dst_id})
            self.edges[updated_edge.id] = updated_edge

        self.chunks_by_doc[document_id] = list(chunks)
        if document_id in self.documents:
            self.documents[document_id].update(
                {
                    "title": paper_node.title,
                    "doi": paper_node.doi,
                    "publication_year": paper_node.publication_year,
                    "neo4j_paper_id": paper_node.id,
                    "ingest_status": "indexed",
                }
            )
        return paper_node.id

    async def get_entity_summary(self, entity_id: str) -> dict[str, Any] | None:
        node = self.nodes.get(entity_id)
        if node is None:
            return None
        data = node.model_dump(mode="json")
        return data

    async def get_entity_facts(
        self, entity_id: str, *, paper_id: str | None = None, limit: int = 25
    ) -> list[dict[str, Any]]:
        facts: list[dict[str, Any]] = []
        for edge in self.edges.values():
            if edge.source_id != entity_id and edge.target_id != entity_id:
                continue
            if paper_id and edge.source_document_id != paper_id:
                continue
            src = self.nodes.get(edge.source_id)
            dst = self.nodes.get(edge.target_id)
            facts.append(
                {
                    "edge_id": edge.id,
                    "source_id": edge.source_id,
                    "source_name": src.canonical_name if src else edge.source_id,
                    "target_id": edge.target_id,
                    "target_name": dst.canonical_name if dst else edge.target_id,
                    "relationship_type": edge.relationship_type.value,
                    "supporting_evidence": edge.supporting_evidence,
                    "page_number": edge.page_number,
                    "section": edge.section,
                    "confidence": edge.confidence,
                    "is_inferred": edge.is_inferred,
                    "source_document_id": edge.source_document_id,
                    "citation_purpose": edge.citation_purpose.value if edge.citation_purpose else None,
                }
            )
        facts.sort(key=lambda item: float(item["confidence"]), reverse=True)
        return facts[:limit]

    async def search_passages(
        self,
        query: str,
        *,
        document_ids: Sequence[str] | None = None,
        top_k: int = 5,
    ) -> list[EvidencePassage]:
        import math
        import re
        from collections import Counter

        def _tokenize(text: str) -> list[str]:
            # Preserve scientific identifiers, versions, decimals, and 1-char variables (Q, K, V, k, p).
            return [
                tok
                for tok in re.findall(r"[a-z0-9]+(?:[.\-+][a-z0-9]+)*", text.lower())
                if tok
            ]

        query_tokens = _tokenize(query)
        if not query_tokens:
            return []
        doc_filter = set(document_ids) if document_ids else None

        entries: list[tuple[str, str, Any, list[str], Counter[str]]] = []
        for doc_id, chunks in self.chunks_by_doc.items():
            if doc_filter is not None and doc_id not in doc_filter:
                continue
            doc_title = str((self.documents.get(doc_id) or {}).get("title") or "")
            for chunk in chunks:
                toks = _tokenize(f"{chunk.section} {chunk.text}")
                if not toks:
                    continue
                entries.append((doc_id, doc_title, chunk, toks, Counter(toks)))

        if not entries:
            return []

        n_docs = len(entries)
        avg_dl = sum(len(toks) for _, _, _, toks, _ in entries) / n_docs
        df: dict[str, int] = {}
        unique_q = list(dict.fromkeys(query_tokens))
        for qt in unique_q:
            df[qt] = sum(1 for _, _, _, _, counts in entries if qt in counts)

        k1 = 1.5
        b = 0.75
        scored: list[tuple[float, int, str, EvidencePassage]] = []
        for doc_id, doc_title, chunk, toks, counts in entries:
            dl = len(toks)
            score = 0.0
            for qt in unique_q:
                tf = counts.get(qt, 0)
                if tf == 0:
                    continue
                n_q = df[qt]
                idf = math.log(1.0 + (n_docs - n_q + 0.5) / (n_q + 0.5))
                denom = tf + k1 * (1.0 - b + b * (dl / avg_dl))
                score += idf * ((tf * (k1 + 1.0)) / denom)
            if score > 0.0:
                scored.append(
                    (
                        score,
                        -chunk.page_number,
                        chunk.chunk_id,
                        EvidencePassage(
                            document_id=doc_id,
                            paper_title=doc_title,
                            page_number=chunk.page_number,
                            section=chunk.section,
                            excerpt=chunk.text,
                            score=round(score, 4),
                        ),
                    )
                )
        scored.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
        return [passage for _, _, _, passage in scored[:top_k]]

    async def get_neighborhood(
        self,
        *,
        seed_id: str | None = None,
        paper_id: str | None = None,
        depth: int = 1,
        limit: int = 50,
        offset: int = 0,
        entity_types: set[str] | None = None,
        relationship_types: set[str] | None = None,
    ) -> dict[str, Any]:
        # Filter candidate edges first
        candidate_edges = [
            e
            for e in self.edges.values()
            if (not paper_id or e.source_document_id == paper_id)
            and (not relationship_types or e.relationship_type.value in relationship_types)
        ]

        if seed_id is not None:
            reachable: set[str] = {seed_id}
            frontier: set[str] = {seed_id}
            for _ in range(max(1, min(depth, 2))):
                next_frontier: set[str] = set()
                for e in candidate_edges:
                    if e.source_id in frontier:
                        next_frontier.add(e.target_id)
                    if e.target_id in frontier:
                        next_frontier.add(e.source_id)
                reachable.update(next_frontier)
                frontier = next_frontier
            candidate_edges = [
                e for e in candidate_edges if e.source_id in reachable and e.target_id in reachable
            ]

        if entity_types:
            candidate_edges = [
                e
                for e in candidate_edges
                if (
                    (self.nodes.get(e.source_id) and self.nodes[e.source_id].entity_type.value in entity_types)
                    and (self.nodes.get(e.target_id) and self.nodes[e.target_id].entity_type.value in entity_types)
                )
                or (seed_id and (e.source_id == seed_id or e.target_id == seed_id))
            ]

        candidate_edges.sort(key=lambda e: e.confidence, reverse=True)
        sliced_edges = candidate_edges[offset : offset + limit]
        has_more = len(candidate_edges) > offset + limit

        node_ids: set[str] = set()
        if seed_id and seed_id in self.nodes:
            node_ids.add(seed_id)
        for e in sliced_edges:
            node_ids.add(e.source_id)
            node_ids.add(e.target_id)

        return {
            "nodes": [self.nodes[nid].model_dump(mode="json") for nid in node_ids if nid in self.nodes],
            "edges": [e.model_dump(mode="json") for e in sliced_edges],
            "has_more": has_more,
            "next_cursor": str(offset + limit) if has_more else None,
        }

    async def search_entities(
        self, query: str, *, entity_types: set[str] | None = None, limit: int = 20
    ) -> list[dict[str, Any]]:
        norm_q = normalize_entity_name(query)
        matches: list[dict[str, Any]] = []
        for node in self.nodes.values():
            if entity_types and node.entity_type.value not in entity_types:
                continue
            haystack = " ".join([node.canonical_name, *node.aliases, node.description])
            if not norm_q or norm_q in normalize_entity_name(haystack):
                matches.append(node.model_dump(mode="json"))
        return matches[:limit]

    async def find_shortest_path(
        self, source_id: str, target_id: str, *, max_hops: int = 4
    ) -> dict[str, Any]:
        if source_id not in self.nodes or target_id not in self.nodes:
            return {"nodes": [], "edges": []}
        if source_id == target_id:
            return {"nodes": [self.nodes[source_id].model_dump(mode="json")], "edges": []}

        adj: dict[str, list[tuple[str, KGEdge]]] = {}
        for edge in self.edges.values():
            adj.setdefault(edge.source_id, []).append((edge.target_id, edge))
            adj.setdefault(edge.target_id, []).append((edge.source_id, edge))

        queue: deque[tuple[str, list[str], list[KGEdge]]] = deque([(source_id, [source_id], [])])
        visited = {source_id}

        while queue:
            curr, path_nodes, path_edges = queue.popleft()
            if len(path_edges) >= max_hops:
                continue
            for nxt, edge in adj.get(curr, []):
                if nxt == target_id:
                    final_nodes = [*path_nodes, nxt]
                    final_edges = [*path_edges, edge]
                    return {
                        "nodes": [self.nodes[n].model_dump(mode="json") for n in final_nodes if n in self.nodes],
                        "edges": [e.model_dump(mode="json") for e in final_edges],
                    }
                if nxt not in visited:
                    visited.add(nxt)
                    queue.append((nxt, [*path_nodes, nxt], [*path_edges, edge]))

        return {"nodes": [], "edges": []}


class Neo4jKGRepository:
    """Live Neo4j Cypher repository implementing paginated graph exploration and persistence."""

    def __init__(self, storage: Neo4jStorage) -> None:
        self._storage = storage

    async def find_exact_or_alias(
        self, normalized_names: Sequence[str], entity_type: EntityType
    ) -> ExistingEntityRecord | None:
        driver = self._storage._ensure_driver()
        cypher = """
        MATCH (e:Entity)
        WHERE e.entity_type = $entity_type
          AND (
            coalesce(e.normalized_name, toLower(e.canonical_name)) IN $names
            OR any(a IN coalesce(e.aliases, []) WHERE toLower(a) IN $names)
          )
        RETURN e LIMIT 1
        """
        async with driver.session() as session:
            result = await session.run(
                cypher, {"entity_type": entity_type.value, "names": list(normalized_names)}
            )
            record = await result.single()
            if record is None:
                return None
            props = dict(record["e"])
            return ExistingEntityRecord(
                id=props["id"],
                entity_type=EntityType(props["entity_type"]),
                canonical_name=props["canonical_name"],
                aliases=list(props.get("aliases") or []),
                description=props.get("description") or "",
                doi=props.get("doi"),
            )

    async def find_paper(
        self, *, doi: str | None, normalized_title: str
    ) -> PaperNode | None:
        driver = self._storage._ensure_driver()
        cypher = """
        MATCH (p:Paper)
        WHERE ($doi IS NOT NULL AND toLower(p.doi) = toLower($doi))
           OR ($title <> '' AND coalesce(p.normalized_title, toLower(p.title)) = $title)
        RETURN p LIMIT 1
        """
        async with driver.session() as session:
            result = await session.run(cypher, {"doi": doi, "title": normalized_title})
            record = await result.single()
            if record is None:
                return None
            props = dict(record["p"])
            meta = json.loads(props.get("metadata_json") or "{}")
            return PaperNode(
                id=props["id"],
                canonical_name=props["canonical_name"],
                title=props.get("title") or props["canonical_name"],
                doi=props.get("doi"),
                document_id=props.get("document_id"),
                publication_year=props.get("publication_year"),
                ingested=bool(props.get("ingested", False)),
                metadata=meta,
            )

    async def persist_ingestion(
        self,
        *,
        document_id: str,
        paper_node: PaperNode,
        entities: Sequence[KGNode],
        edges: Sequence[KGEdge],
        cited_papers: Sequence[PaperNode],
        chunks: Sequence[DocumentChunk],
    ) -> str:
        await self._storage.upsert_node(paper_node)
        for entity in entities:
            await self._storage.upsert_node(entity)
        for cited in cited_papers:
            await self._storage.upsert_node(cited)
        for edge in edges:
            await self._storage.upsert_edge(edge)
        return paper_node.id

    async def get_neighborhood(
        self,
        *,
        seed_id: str | None = None,
        paper_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        driver = self._storage._ensure_driver()
        cypher = """
        MATCH (a:Entity)-[r]->(b:Entity)
        WHERE ($seed_id IS NULL OR a.id = $seed_id OR b.id = $seed_id)
          AND ($paper_id IS NULL OR r.source_document_id = $paper_id)
        WITH a, r, b
        ORDER BY r.confidence DESC
        SKIP $offset LIMIT $limit_plus_one
        RETURN a, r, b
        """
        async with driver.session() as session:
            result = await session.run(
                cypher,
                {
                    "seed_id": seed_id,
                    "paper_id": paper_id,
                    "offset": offset,
                    "limit_plus_one": limit + 1,
                },
            )
            records = [rec async for rec in result]

        has_more = len(records) > limit
        records = records[:limit]
        nodes_map: dict[str, dict[str, Any]] = {}
        edges_list: list[dict[str, Any]] = []

        for rec in records:
            for key in ("a", "b"):
                props = dict(rec[key])
                nodes_map[props["id"]] = props
            edge_props = dict(rec["r"])
            edge_props["source_id"] = dict(rec["a"])["id"]
            edge_props["target_id"] = dict(rec["b"])["id"]
            edges_list.append(edge_props)

        return {
            "nodes": list(nodes_map.values()),
            "edges": edges_list,
            "has_more": has_more,
            "next_cursor": str(offset + limit) if has_more else None,
        }
