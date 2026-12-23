export type EntityType =
  | 'Paper'
  | 'Concept'
  | 'Method'
  | 'Algorithm'
  | 'Researcher'
  | 'Dataset'
  | 'Institution'
  | 'Technology'
  | 'Benchmark';

export interface KGNodeDTO {
  id: string;
  entity_type: EntityType;
  canonical_name: string;
  description: string;
  aliases: string[];
  metadata?: Record<string, unknown>;
  title?: string;
  abstract?: string;
  doi?: string | null;
  publication_year?: number | null;
  venue?: string | null;
  ingested?: boolean;
  document_id?: string | null;
}

export interface KGEdgeDTO {
  id: string;
  source_id: string;
  target_id: string;
  relationship_type: string;
  source_document_id: string;
  supporting_evidence: string;
  page_number: number | null;
  section: string;
  confidence: number;
  is_inferred: boolean;
  citation_purpose?: string | null;
  citation_marker?: string | null;
}

export interface GraphSubgraphResponse {
  nodes: KGNodeDTO[];
  edges: KGEdgeDTO[];
  has_more: boolean;
  next_cursor: string | null;
}

export interface PaperSummary {
  id: string;
  filename: string;
  title: string;
  doi: string | null;
  publication_year: number | null;
  ingest_status: string;
  neo4j_paper_id: string | null;
  error_message?: string | null;
  parser_warnings?: string[];
  created_at?: string;
}

export interface StreamJobEvent {
  event: 'snapshot' | 'progress' | 'awaiting_review' | 'completed' | 'failed';
  status?: string;
  stage?: string;
  progress_pct?: number;
  completed_chunks?: number;
  total_chunks?: number;
  pending_merge_ids?: string[];
  warnings?: string[];
  error?: string;
}

export interface PaperHighlight {
  edge_id: string;
  relationship_type: string;
  entity_id: string;
  entity_name: string;
  entity_type: EntityType | null;
  page_number: number;
  section: string;
  supporting_evidence: string;
  citation_marker: string | null;
}

export interface ContextualExplanation {
  entity_id: string;
  canonical_name: string;
  entity_type: EntityType;
  extracted_facts: Array<{
    edge_id: string;
    source_id: string;
    source_name: string;
    target_id: string;
    target_name: string;
    relationship_type: string;
    supporting_evidence: string;
    page_number: number | null;
    section: string;
    confidence: number;
    is_inferred: boolean;
    source_document_id: string;
    citation_purpose?: string | null;
  }>;
  passages: Array<{
    document_id: string;
    paper_title: string;
    page_number: number;
    section: string;
    excerpt: string;
    score: number;
  }>;
  generated_explanation: string | null;
  uncertainty_notes: string[];
}

export interface PendingMerge {
  id: string;
  job_id: string;
  candidate_name: string;
  candidate_type: EntityType;
  candidate_context: string;
  target_neo4j_id: string;
  target_canonical_name: string;
  similarity_score: number;
  llm_rationale: string;
  decision: string;
}

const API_BASE = '/api/v1';

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${url}`, init);
  if (!res.ok) {
    let detail = `API ${res.status}`;
    const raw = await res.text();
    if (raw) {
      try {
        const parsed = JSON.parse(raw) as { detail?: string };
        detail = parsed.detail || raw;
      } catch {
        detail = `${res.status}: ${raw.slice(0, 200)}`;
      }
    }
    throw new Error(detail);
  }
  return (await res.json()) as T;
}

export const kgApi = {
  listPapers: () => requestJson<PaperSummary[]>('/papers'),

  getPaperHighlights: (docId: string) =>
    requestJson<{ document_id: string; highlights: PaperHighlight[] }>(
      `/papers/${encodeURIComponent(docId)}/highlights`
    ),

  getPaperPdfUrl: (docId: string) => `${API_BASE}/papers/${encodeURIComponent(docId)}/pdf`,

  uploadPaper: async (file: File) => {
    const form = new FormData();
    form.append('file', file);
    return requestJson<{ document_id: string; job_id: string; status: string; deduplicated: boolean }>(
      '/papers/upload',
      { method: 'POST', body: form }
    );
  },

  streamJob: (
    jobId: string,
    onEvent: (ev: StreamJobEvent) => void,
    onError?: () => void
  ): EventSource => {
    const es = new EventSource(`${API_BASE}/jobs/${encodeURIComponent(jobId)}/stream`);
    es.onmessage = (msg) => {
      try {
        onEvent(JSON.parse(msg.data) as StreamJobEvent);
      } catch {
        // ignore malformed heartbeat
      }
    };
    es.onerror = () => {
      es.close();
      onError?.();
    };
    return es;
  },

  getNeighborhood: (params: {
    seedId?: string | null;
    paperId?: string | null;
    limit?: number;
    cursor?: string | null;
    entityTypes?: string[];
    relationshipTypes?: string[];
  }) => {
    const qs = new URLSearchParams();
    if (params.seedId) qs.set('seed_id', params.seedId);
    if (params.paperId) qs.set('paper_id', params.paperId);
    if (params.limit) qs.set('limit', String(params.limit));
    if (params.cursor) qs.set('cursor', params.cursor);
    for (const t of params.entityTypes ?? []) qs.append('entity_types', t);
    for (const r of params.relationshipTypes ?? []) qs.append('relationship_types', r);
    return requestJson<GraphSubgraphResponse>(`/graph/neighborhood?${qs.toString()}`);
  },

  expandNode: (body: {
    node_id: string;
    exclude_ids: string[];
    paper_id?: string | null;
    entity_types?: string[];
    relationship_types?: string[];
    limit?: number;
  }) =>
    requestJson<GraphSubgraphResponse>('/graph/expand', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body)
    }),

  searchEntities: (q: string, entityTypes: string[] = []) => {
    const qs = new URLSearchParams({ q });
    for (const t of entityTypes) qs.append('entity_types', t);
    return requestJson<KGNodeDTO[]>(`/graph/search?${qs.toString()}`);
  },

  findPath: (sourceId: string, targetId: string) =>
    requestJson<GraphSubgraphResponse>(
      `/graph/path?source_id=${encodeURIComponent(sourceId)}&target_id=${encodeURIComponent(targetId)}`
    ),

  getEntityDetail: (entityId: string, paperId?: string | null) => {
    const qs = paperId ? `?paper_id=${encodeURIComponent(paperId)}` : '';
    return requestJson<{ entity: KGNodeDTO; relationships: ContextualExplanation['extracted_facts'] }>(
      `/entities/${encodeURIComponent(entityId)}${qs}`
    );
  },

  explainEntity: (entityId: string, body: { question?: string; paper_id?: string | null; synthesize?: boolean }) =>
    requestJson<ContextualExplanation>(`/entities/${encodeURIComponent(entityId)}/explain`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body)
    }),

  triggerCitationIngest: (targetPaperId: string) =>
    requestJson<{ target_paper_id: string; status: string; title?: string; doi?: string }>(
      `/citations/${encodeURIComponent(targetPaperId)}/ingest`,
      { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({}) }
    ),

  listPendingMerges: () => requestJson<PendingMerge[]>('/reviews/merges'),

  decideMerge: (mergeId: string, decision: 'approved_merge' | 'rejected_new_entity') =>
    requestJson<{ merge_id: string; decision: string; job_resumed: boolean }>(
      `/reviews/merges/${encodeURIComponent(mergeId)}/decide`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ decision })
      }
    )
};
