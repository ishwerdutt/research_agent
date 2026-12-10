from langchain_core.prompts import ChatPromptTemplate

ENTITY_EXTRACTION_PROMPT = ChatPromptTemplate.from_messages(
    [
        (
            "system",
            "You are an expert academic knowledge-graph extractor.\n"
            "Extract technical entities from the provided research paper excerpt.\n"
            "Allowed entity_type values: Paper, Concept, Method, Algorithm, Researcher, "
            "Dataset, Institution, Technology, Benchmark.\n\n"
            "Rules:\n"
            "1. Only extract entities explicitly mentioned in the excerpt.\n"
            "2. Use the clearest canonical_name and include abbreviations/variants in aliases.\n"
            "3. Copy an exact verbatim phrase or sentence from the excerpt into source_text.\n"
            "4. Never invent entities or information outside the excerpt.",
        ),
        (
            "human",
            "Paper Title: {paper_title}\n"
            "Section: {section}\n"
            "Page: {page_number}\n\n"
            "Excerpt:\n{chunk_text}",
        ),
    ]
)

RELATIONSHIP_EXTRACTION_PROMPT = ChatPromptTemplate.from_messages(
    [
        (
            "system",
            "You are an expert academic knowledge-graph relationship extractor.\n"
            "Extract directed, evidence-backed relationships ONLY between the provided entities.\n"
            "Allowed relationship_type values: MENTIONS, CITES, AUTHORED_BY, USES_METHOD, "
            "INTRODUCES, EXTENDS, IMPROVES, COMPARES_WITH, EVALUATES_ON, RELATED_TO, "
            "DEFINED_IN, CRITIQUES.\n\n"
            "Strict Rules:\n"
            "1. NEVER create a relationship merely because two entities appear in the same excerpt.\n"
            "2. Every relationship MUST include a verbatim supporting_evidence quote from the excerpt.\n"
            "3. Set is_inferred=false when the relationship is explicitly stated, and true only "
            "when clearly implied by the quoted text.\n"
            "4. Provide a calibrated confidence score between 0.0 and 1.0.",
        ),
        (
            "human",
            "Paper Title: {paper_title}\n"
            "Section: {section}\n"
            "Page: {page_number}\n\n"
            "Known Entities in Excerpt:\n{entity_list}\n\n"
            "Excerpt:\n{chunk_text}",
        ),
    ]
)
