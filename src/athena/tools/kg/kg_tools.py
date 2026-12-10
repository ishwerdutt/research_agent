from collections.abc import Callable
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from athena.core.harness.errors import ToolError
from athena.research import PaperIndex
from athena.tools.base import Permission, ToolDefinition
from athena.tools.registry import ToolRegistry


class SearchKGInput(BaseModel):
    query: str = Field(default="", description="Concept, method, algorithm, paper, or researcher name.")
    entity_types: list[str] = Field(default_factory=list, description="Optional entity type filters.")
    limit: int = Field(default=15, ge=1, le=50)


class SearchKGOutput(BaseModel):
    total: int
    nodes: list[dict[str, Any]] = Field(default_factory=list)


class NeighborhoodKGInput(BaseModel):
    seed_id: str | None = Field(default=None, description="Optional center node ID.")
    paper_id: str | None = Field(default=None, description="Optional document ID scope.")
    depth: int = Field(default=1, ge=1, le=2)
    limit: int = Field(default=30, ge=1, le=100)


class NeighborhoodKGOutput(BaseModel):
    nodes: list[dict[str, Any]] = Field(default_factory=list)
    edges: list[dict[str, Any]] = Field(default_factory=list)
    has_more: bool = False


class ExplainKGEntityInput(BaseModel):
    entity_id: str = Field(description="Knowledge graph entity ID to inspect.")
    question: str | None = Field(default=None, description="Optional focused question.")
    paper_id: str | None = Field(default=None, description="Optional paper scope.")


class ExplainKGEntityOutput(BaseModel):
    entity: dict[str, Any]
    explanation: dict[str, Any]


class FindKGPathInput(BaseModel):
    source_id: str = Field(description="Start node ID.")
    target_id: str = Field(description="Target node ID.")
    max_hops: int = Field(default=4, ge=1, le=6)


class FindKGPathOutput(BaseModel):
    nodes: list[dict[str, Any]] = Field(default_factory=list)
    edges: list[dict[str, Any]] = Field(default_factory=list)


class BuildPaperKGInput(BaseModel):
    pdf_filename: str | None = Field(
        default=None,
        description="Optional PDF filename in paper/; defaults to the first ingested PDF.",
    )


class BuildPaperKGOutput(BaseModel):
    status: str
    document_id: str
    paper_id: str | None = None
    node_count: int = 0
    edge_count: int = 0
    pending_merge_ids: list[str] = Field(default_factory=list)


def create_kg_tools(
    kg_bridge_getter: Callable[[], Any],
    *,
    project_id: str,
    paper_dir: Path,
    paper_index: PaperIndex | None = None,
) -> list[ToolDefinition]:
    """Build Knowledge Graph tools backed by the shared EngineKGBridge."""

    def search_knowledge_graph(args: SearchKGInput) -> SearchKGOutput:
        res = kg_bridge_getter().search(
            {
                "query": args.query,
                "entity_types": args.entity_types,
                "limit": args.limit,
            }
        )
        nodes = list(res.get("nodes") or [])
        return SearchKGOutput(total=len(nodes), nodes=nodes)

    def query_knowledge_graph_neighborhood(
        args: NeighborhoodKGInput,
    ) -> NeighborhoodKGOutput:
        res = kg_bridge_getter().neighborhood(
            {
                "seed_id": args.seed_id,
                "paper_id": args.paper_id,
                "depth": args.depth,
                "limit": args.limit,
            }
        )
        return NeighborhoodKGOutput(
            nodes=list(res.get("nodes") or []),
            edges=list(res.get("edges") or []),
            has_more=bool(res.get("has_more", False)),
        )

    def explain_knowledge_graph_entity(
        args: ExplainKGEntityInput,
    ) -> ExplainKGEntityOutput:
        try:
            res = kg_bridge_getter().explain_entity(
                {
                    "entity_id": args.entity_id,
                    "question": args.question,
                    "paper_id": args.paper_id,
                    "synthesize": False,
                }
            )
        except KeyError as exc:
            raise ToolError(str(exc)) from exc
        return ExplainKGEntityOutput(
            entity=dict(res["entity"] or {}),
            explanation=dict(res["explanation"]),
        )

    def find_knowledge_graph_path(args: FindKGPathInput) -> FindKGPathOutput:
        res = kg_bridge_getter().find_path(
            {
                "source_id": args.source_id,
                "target_id": args.target_id,
                "max_hops": args.max_hops,
            }
        )
        return FindKGPathOutput(
            nodes=list(res.get("nodes") or []),
            edges=list(res.get("edges") or []),
        )

    def build_paper_knowledge_graph(args: BuildPaperKGInput) -> BuildPaperKGOutput:
        target_pdf: Path | None = None
        doc_id: str | None = None

        if paper_index is not None:
            papers = paper_index.list_papers()
            for p in papers:
                if args.pdf_filename is None or Path(p.source_path).name == args.pdf_filename:
                    target_pdf = Path(p.source_path)
                    doc_id = p.document_id
                    break

        if target_pdf is None and paper_dir.is_dir():
            pdfs = sorted(paper_dir.glob("*.pdf"))
            if args.pdf_filename:
                pdfs = [p for p in pdfs if p.name == args.pdf_filename]
            if pdfs:
                target_pdf = pdfs[0]

        if target_pdf is None or not target_pdf.is_file():
            raise ToolError("No PDF paper found in project paper/ directory to ingest into the Knowledge Graph.")

        res = kg_bridge_getter().ingest_paper(
            project_id=project_id,
            pdf_path=str(target_pdf),
            document_id=doc_id,
        )
        return BuildPaperKGOutput(
            status=str(res.get("status", "indexed")),
            document_id=str(res.get("document_id", "")),
            paper_id=res.get("paper_id"),
            node_count=int(res.get("node_count", 0)),
            edge_count=int(res.get("edge_count", 0)),
            pending_merge_ids=list(res.get("pending_merge_ids") or []),
        )

    return [
        ToolDefinition(
            name="search_knowledge_graph",
            description="Search entities (papers, concepts, methods, algorithms, researchers, datasets, benchmarks) in the persistent Knowledge Graph.",
            input_schema=SearchKGInput,
            output_schema=SearchKGOutput,
            handler=search_knowledge_graph,
            permission=Permission.SEARCH,
            requires_approval=False,
        ),
        ToolDefinition(
            name="query_knowledge_graph_neighborhood",
            description="Retrieve Knowledge Graph nodes, directed relationships, and page-cited supporting evidence around an entity or paper.",
            input_schema=NeighborhoodKGInput,
            output_schema=NeighborhoodKGOutput,
            handler=query_knowledge_graph_neighborhood,
            permission=Permission.READ,
            requires_approval=False,
        ),
        ToolDefinition(
            name="explain_knowledge_graph_entity",
            description="Fetch verified graph facts, supporting paper passages, and uncertainty notes for a Knowledge Graph entity.",
            input_schema=ExplainKGEntityInput,
            output_schema=ExplainKGEntityOutput,
            handler=explain_knowledge_graph_entity,
            permission=Permission.READ,
            requires_approval=False,
        ),
        ToolDefinition(
            name="find_knowledge_graph_path",
            description="Find the shortest evidence-backed path between two entities in the Knowledge Graph.",
            input_schema=FindKGPathInput,
            output_schema=FindKGPathOutput,
            handler=find_knowledge_graph_path,
            permission=Permission.READ,
            requires_approval=False,
        ),
        ToolDefinition(
            name="build_paper_knowledge_graph",
            description="Extract entities, relationships, and citations from the active PDF paper into Athena's persistent interactive Knowledge Graph.",
            input_schema=BuildPaperKGInput,
            output_schema=BuildPaperKGOutput,
            handler=build_paper_knowledge_graph,
            permission=Permission.WRITE,
            requires_approval=False,
        ),
    ]


def register_kg_tools(
    registry: ToolRegistry,
    kg_bridge_getter: Callable[[], Any],
    *,
    project_id: str,
    paper_dir: Path,
    paper_index: PaperIndex | None = None,
) -> ToolRegistry:
    """Register Knowledge Graph tools onto a ToolRegistry."""
    for tool in create_kg_tools(
        kg_bridge_getter,
        project_id=project_id,
        paper_dir=paper_dir,
        paper_index=paper_index,
    ):
        registry.register(tool)
    return registry
