from pathlib import Path

from fastapi import Request
from langchain_core.language_models import BaseChatModel

from athena.config import AthenaConfig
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
from athena.kg.storage.repositories import InMemoryKGStore
from athena.kg.validation import EvidenceValidator
from athena.kg.workflow import IngestionDependencies
from athena.api.worker import IngestionWorker


class AppContainer:
    """Application service container wiring KG storage, LangGraph worker, and explainer."""

    def __init__(
        self,
        *,
        kg_config: KGConfig | None = None,
        store: InMemoryKGStore | None = None,
        llm: BaseChatModel | None = None,
        pdf_dir: Path | None = None,
        http_client: object | None = None,
    ) -> None:
        self.kg_config = kg_config or KGConfig()
        self.store = store or InMemoryKGStore()
        self.pdf_dir = pdf_dir or self.kg_config.pdf_storage_dir
        self.pdf_dir.mkdir(parents=True, exist_ok=True)

        if llm is None:
            llm = self._build_default_chat_model()

        grobid = (
            GrobidClient(self.kg_config.grobid_url)
            if self.kg_config.use_grobid
            else None
        )
        loader = DocumentIngestionLoader(
            grobid_client=grobid, use_grobid=self.kg_config.use_grobid
        )

        deps = IngestionDependencies(
            loader=loader,
            entity_extractor=StructuredEntityExtractor(llm),
            relationship_extractor=StructuredRelationshipExtractor(llm),
            entity_resolver=EntityResolver(catalog=self.store, llm=llm),
            citation_resolver=CitationResolver(
                paper_lookup=self.store,
                metadata_client=AcademicMetadataClient(
                    s2_api_key=self.kg_config.semantic_scholar_api_key,
                    crossref_mailto=self.kg_config.crossref_mailto,
                    cache=self.store,
                    http_client=http_client,  # type: ignore[arg-type]
                ),
                purpose_classifier=CitationPurposeClassifier(llm=llm),
            ),
            evidence_validator=EvidenceValidator(),
            persister=self.store,
        )
        self.worker = IngestionWorker(store=self.store, deps=deps)
        self.explainer = ContextualExplainer(
            graph_port=self.store, passage_port=self.store, llm=llm
        )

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
