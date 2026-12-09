use serde::{Deserialize, Serialize};
use serde_json::Value;

/// Outbound NDJSON request sent to the Python `athena.engine` sidecar.
#[derive(Debug, Clone, Serialize)]
pub struct EngineRequest {
    pub id: String,
    pub method: String,
    pub params: Value,
}

/// Structured error returned by the Python `athena.engine` sidecar.
#[derive(Debug, Clone, Deserialize, Serialize)]
pub struct EngineErrorPayload {
    pub code: String,
    pub message: String,
}

/// Event emitted over EventBus by the Python harness during task execution.
#[derive(Debug, Clone, Deserialize, Serialize)]
pub struct AthenaEvent {
    pub event_id: String,
    pub event_type: String,
    #[serde(default)]
    pub run_id: String,
    #[serde(default)]
    pub agent_name: String,
    #[serde(default)]
    pub payload: Value,
    pub timestamp: String,
}

/// Inbound NDJSON frame emitted by `athena.engine`.
#[derive(Debug, Clone, Deserialize)]
#[serde(tag = "type", rename_all = "snake_case")]
pub enum EngineFrame {
    Ready {
        version: String,
        workspace_base_dir: String,
        #[serde(default)]
        model_name: String,
        #[serde(default)]
        api_mode: String,
    },
    Event {
        event: AthenaEvent,
    },
    Response {
        id: String,
        method: String,
        ok: bool,
        result: Option<Value>,
        error: Option<EngineErrorPayload>,
    },
}

/// Metadata stored inside a project's `project.toml`.
#[derive(Debug, Clone, Deserialize, Serialize)]
pub struct ProjectMetadata {
    pub project_id: String,
    pub name: String,
    #[serde(default)]
    pub paper_title: String,
    #[serde(default)]
    pub paper_filename: String,
    pub created_at: String,
}

/// Project workspace descriptor returned by `list_projects` / `create_project`.
#[derive(Debug, Clone, Deserialize, Serialize)]
pub struct ProjectWorkspaceInfo {
    pub project_id: String,
    pub root: String,
    pub metadata: ProjectMetadata,
}

/// Logical section extracted from an ingested academic PDF.
#[derive(Debug, Clone, Deserialize, Serialize)]
pub struct PaperSectionInfo {
    pub section_id: String,
    pub title: String,
    pub level: u32,
    pub page_start: u32,
    pub page_end: u32,
    #[serde(default)]
    pub content: String,
}

/// Parsed paper summary returned by `ingest_paper`.
#[derive(Debug, Clone, Deserialize, Serialize)]
pub struct ResearchPaperInfo {
    pub document_id: String,
    pub title: String,
    #[serde(default)]
    pub authors: Vec<String>,
    #[serde(default)]
    pub source_path: String,
    pub sha256: String,
    pub page_count: u32,
    #[serde(default)]
    pub metadata: Value,
    #[serde(default)]
    pub sections: Vec<PaperSectionInfo>,
}

/// Page- and section-cited excerpt returned with a workflow turn.
#[derive(Debug, Clone, Deserialize, Serialize)]
pub struct EvidenceReference {
    pub document_id: String,
    pub page_number: u32,
    pub section: String,
    pub excerpt: String,
    #[serde(default)]
    pub score: f64,
    #[serde(default)]
    pub chunk_id: String,
    #[serde(default = "default_true")]
    pub untrusted_data: bool,
}

fn default_true() -> bool {
    true
}

/// Normalized turn result returned by `start_task` and `resume_task`.
#[derive(Debug, Clone, Deserialize, Serialize)]
pub struct ServiceTurnResult {
    pub thread_id: String,
    pub run_id: String,
    pub status: String,
    #[serde(default)]
    pub route: String,
    #[serde(default)]
    pub answer: String,
    pub interrupt_payload: Option<Value>,
    pub verification_report: Option<Value>,
    pub evidence_record: Option<Value>,
    #[serde(default)]
    pub artifacts: Vec<Value>,
    #[serde(default)]
    pub citations: Vec<EvidenceReference>,
    #[serde(default)]
    pub traces: Vec<Value>,
    pub error: Option<String>,
}

/// File or directory entry inside an active project workspace.
#[derive(Debug, Clone, Serialize)]
pub struct WorkspaceFileEntry {
    pub name: String,
    pub rel_path: String,
    pub is_dir: bool,
    pub children: Vec<WorkspaceFileEntry>,
}

/// Engine runtime health/status snapshot returned to the UI.
#[derive(Debug, Clone, Serialize)]
pub struct EngineStatus {
    pub connected: bool,
    pub protocol_version: String,
    pub workspace_base_dir: String,
    pub python_bin: String,
    pub model_name: String,
    pub api_mode: String,
}
