export interface WorkbenchStatus {
  connected: boolean;
  version: string;
  workspace_base_dir: string;
  model_name: string;
  api_mode: string;
  backend: string;
  storage?: {
    kg_storage: string;
    kg_nodes: number;
    kg_edges: number;
    kg_documents: number;
    semantic_embeddings: boolean;
    neo4j_connected: boolean;
    postgres_connected: boolean;
    qdrant_connected: boolean;
  };
  services?: {
    grobid_configured: boolean;
    grobid_reachable: boolean;
    s2_api_key_set: boolean;
    crossref_mailto_set: boolean;
    max_chunks: number | null;
  };
}

export interface ProjectInfo {
  project_id: string;
  root: string;
  metadata: {
    project_id: string;
    name: string;
    paper_title: string;
    paper_filename: string;
    created_at: string;
  };
}

export interface PaperSection {
  section_id: string;
  title: string;
  level: number;
  page_start: number;
  page_end: number;
  content: string;
}

export interface ProjectPaper {
  document_id: string;
  title: string;
  authors: string[];
  source_path: string;
  sha256: string;
  page_count: number;
  metadata: Record<string, unknown>;
  sections: PaperSection[];
}

export interface EvidenceRef {
  document_id: string;
  page_number: number;
  section: string;
  excerpt: string;
  score: number;
  chunk_id?: string;
  untrusted_data?: boolean;
}

export interface WorkspaceFileNode {
  name: string;
  rel_path: string;
  is_dir: boolean;
  children: WorkspaceFileNode[];
}

export interface ExecutionSummary {
  execution_id: string;
  project_id: string;
  command: string[];
  exit_code: number | null;
  timed_out: boolean;
  duration_seconds: number;
  created_at: string;
  verification?: {
    success: boolean;
    summary: string;
    passed?: number;
    failed?: number;
    total?: number;
    skipped?: number;
    errors?: number;
    verified_claims?: string[];
    unverified_claims?: string[];
  } | null;
}

export interface ExecutionDetail {
  execution_id: string;
  stdout: string;
  stderr: string;
  execution: Record<string, unknown> | string | null;
}

export interface ProposedFilePatch {
  path: string;
  content: string;
  is_test?: boolean;
}

export interface TurnResult {
  thread_id: string;
  run_id: string;
  status: 'completed' | 'awaiting_approval' | 'awaiting_answer' | 'failed';
  route: string;
  answer: string;
  interrupt_payload: Record<string, unknown> | null;
  verification_report: Record<string, unknown> | null;
  evidence_record: ExecutionSummary | null;
  artifacts: Record<string, unknown>[];
  citations: EvidenceRef[];
  traces: Record<string, unknown>[];
  error: string | null;
}

export interface PatchDiff {
  path: string;
  exists: boolean;
  diff: string;
  additions: number;
  deletions: number;
}

const API_BASE = '/api/v1/workbench';

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, init);
  if (!res.ok) {
    let detail = `API ${res.status}`;
    const raw = await res.text();
    if (raw) {
      try {
        const payload = JSON.parse(raw) as { detail?: string };
        detail = payload.detail || raw;
      } catch {
        detail = `${res.status}: ${raw.slice(0, 200)}`;
      }
    }
    throw new Error(detail);
  }
  return (await res.json()) as T;
}

export const workbenchApi = {
  getStatus: () => req<WorkbenchStatus>('/status'),

  listProjects: () => req<{ projects: ProjectInfo[] }>('/projects').then((r) => r.projects),

  createProject: (body: { project_id: string; name?: string; paper_title?: string }) =>
    req<{ project: ProjectInfo }>('/projects', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body)
    }).then((r) => r.project),

  listPapers: (projectId: string) =>
    req<{ papers: ProjectPaper[] }>(`/projects/${encodeURIComponent(projectId)}/papers`).then(
      (r) => r.papers
    ),

  uploadPaper: async (projectId: string, file: File) => {
    const form = new FormData();
    form.append('file', file);
    return req<{ paper: ProjectPaper }>(
      `/projects/${encodeURIComponent(projectId)}/papers/upload`,
      { method: 'POST', body: form }
    ).then((r) => r.paper);
  },

  getPaperPdfUrl: (projectId: string, documentId: string) =>
    `${API_BASE}/projects/${encodeURIComponent(projectId)}/papers/${encodeURIComponent(documentId)}/pdf`,

  ingestPaperIntoKg: (projectId: string, documentId: string) =>
    req<{ document_id: string; job_id: string; status: string; deduplicated: boolean }>(
      `/projects/${encodeURIComponent(projectId)}/papers/${encodeURIComponent(documentId)}/ingest-kg`,
      { method: 'POST' }
    ),

  searchPapers: (projectId: string, query: string, topK = 6) =>
    req<{ citations: EvidenceRef[] }>(
      `/projects/${encodeURIComponent(projectId)}/papers/search`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ query, top_k: topK })
      }
    ).then((r) => r.citations),

  listFiles: (projectId: string) =>
    req<{ files: WorkspaceFileNode[] }>(`/projects/${encodeURIComponent(projectId)}/files`).then(
      (r) => r.files
    ),

  readFile: (projectId: string, path: string) =>
    req<{ path: string; content: string }>(
      `/projects/${encodeURIComponent(projectId)}/files/content?path=${encodeURIComponent(path)}`
    ),

  writeFile: (projectId: string, path: string, content: string) =>
    req<{ path: string; bytes: number }>(
      `/projects/${encodeURIComponent(projectId)}/files/content`,
      {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path, content })
      }
    ),

  getRawFileUrl: (projectId: string, path: string) =>
    `${API_BASE}/projects/${encodeURIComponent(projectId)}/files/raw?path=${encodeURIComponent(path)}`,

  listExecutions: (projectId: string, limit = 30) =>
    req<{ executions: ExecutionSummary[] }>(
      `/projects/${encodeURIComponent(projectId)}/executions?limit=${limit}`
    ).then((r) => r.executions),

  getExecutionDetail: (projectId: string, executionId: string) =>
    req<ExecutionDetail>(
      `/projects/${encodeURIComponent(projectId)}/executions/${encodeURIComponent(executionId)}`
    ),

  startTask: (
    projectId: string,
    body: {
      user_input: string;
      thread_id?: string | null;
      mode_hint?: string | null;
      active_file?: string | null;
      selected_node_id?: string | null;
    }
  ) =>
    req<{ turn: TurnResult }>(`/projects/${encodeURIComponent(projectId)}/assistant/start`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body)
    }).then((r) => r.turn),

  resumeTask: (projectId: string, body: { thread_id: string; resume_value: unknown }) =>
    req<{ turn: TurnResult }>(`/projects/${encodeURIComponent(projectId)}/assistant/resume`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body)
    }).then((r) => r.turn),

  previewDiff: (projectId: string, path: string, proposedContent: string) =>
    req<PatchDiff>(`/projects/${encodeURIComponent(projectId)}/assistant/diff`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path, proposed_content: proposedContent })
    })
};
