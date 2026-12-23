use std::fs;
use std::path::{Path, PathBuf};
use std::sync::Arc;

use base64::Engine as _;
use serde_json::Value;
use tauri::State;

use crate::engine::EngineClient;
use crate::protocol::{
    EngineStatus, EvidenceReference, ProjectWorkspaceInfo, ResearchPaperInfo, ServiceTurnResult,
    WorkspaceFileEntry,
};

pub struct AppState {
    pub engine: Arc<EngineClient>,
}

const WORKSPACE_ROOT_DIRS: &[&str] = &[
    "paper",
    "source",
    "tests",
    "experiments",
    "outputs",
    "artifacts",
];

fn resolve_contained_path(project_root: &str, rel_path: &str) -> Result<PathBuf, String> {
    let trimmed = rel_path.trim();
    if trimmed.is_empty() || trimmed.contains('\0') {
        return Err("Path must be non-empty".to_string());
    }
    let root = fs::canonicalize(project_root)
        .map_err(|e| format!("Invalid project root '{project_root}': {e}"))?;

    let target_raw = root.join(trimmed);
    let candidate = if target_raw.exists() {
        fs::canonicalize(&target_raw)
            .map_err(|e| format!("Failed to resolve '{trimmed}': {e}"))?
    } else {
        // For new files being saved, canonicalize the deepest existing ancestor.
        let parent = target_raw
            .parent()
            .ok_or_else(|| "Invalid target path".to_string())?;
        let canon_parent = fs::canonicalize(parent)
            .map_err(|e| format!("Parent directory missing for '{trimmed}': {e}"))?;
        let file_name = target_raw
            .file_name()
            .ok_or_else(|| "Missing file name".to_string())?;
        canon_parent.join(file_name)
    };

    if !candidate.starts_with(&root) {
        return Err(format!("Path '{rel_path}' escapes project root"));
    }
    Ok(candidate)
}

const MAX_PDF_UPLOAD_BYTES: usize = 50 * 1024 * 1024;
const MAX_TEXT_WRITE_BYTES: usize = 2 * 1024 * 1024;
const EDITABLE_ROOT_DIRS: &[&str] = &["source", "tests", "experiments"];

fn ensure_writable_path(project_root: &str, rel_path: &str) -> Result<PathBuf, String> {
    let root = fs::canonicalize(project_root)
        .map_err(|e| format!("Invalid project root '{project_root}': {e}"))?;
    let target = resolve_contained_path(project_root, rel_path)?;
    let rel = target
        .strip_prefix(&root)
        .map_err(|_| format!("Path '{rel_path}' escapes project root"))?;
    let first = rel
        .components()
        .next()
        .and_then(|c| c.as_os_str().to_str())
        .unwrap_or("");
    if !EDITABLE_ROOT_DIRS.contains(&first) {
        return Err(format!(
            "Writes are only permitted under {:?}",
            EDITABLE_ROOT_DIRS
        ));
    }
    let lower_name = target
        .file_name()
        .and_then(|n| n.to_str())
        .unwrap_or("")
        .to_ascii_lowercase();
    if lower_name.ends_with(".sqlite")
        || lower_name.ends_with(".sqlite3")
        || lower_name.ends_with(".sqlite-wal")
        || lower_name.ends_with(".sqlite-shm")
    {
        return Err("SQLite database files cannot be overwritten".to_string());
    }
    Ok(target)
}

fn collect_tree(root: &Path, dir: &Path) -> Vec<WorkspaceFileEntry> {
    let Ok(read_dir) = fs::read_dir(dir) else {
        return Vec::new();
    };
    let mut entries: Vec<_> = read_dir.filter_map(Result::ok).collect();
    entries.sort_by(|a, b| {
        let a_dir = a.file_type().map(|t| t.is_dir()).unwrap_or(false);
        let b_dir = b.file_type().map(|t| t.is_dir()).unwrap_or(false);
        b_dir
            .cmp(&a_dir)
            .then_with(|| a.file_name().cmp(&b.file_name()))
    });

    let mut result = Vec::new();
    for entry in entries {
        let Ok(ft) = entry.file_type() else {
            continue;
        };
        // Skip symlinks to prevent traversal loops or host directory leaks.
        if ft.is_symlink() {
            continue;
        }
        let path = entry.path();
        let name = entry.file_name().to_string_lossy().to_string();
        if name.starts_with('.') || name == "__pycache__" {
            continue;
        }
        let Ok(rel) = path.strip_prefix(root) else {
            continue;
        };
        let rel_path = rel.to_string_lossy().replace('\\', "/");
        let is_dir = ft.is_dir();
        let children = if is_dir {
            collect_tree(root, &path)
        } else {
            Vec::new()
        };
        result.push(WorkspaceFileEntry {
            name,
            rel_path,
            is_dir,
            children,
        });
    }
    result
}

#[tauri::command]
pub async fn get_engine_status(state: State<'_, AppState>) -> Result<EngineStatus, String> {
    Ok(state.engine.status())
}

#[tauri::command]
pub async fn list_projects(
    state: State<'_, AppState>,
) -> Result<Vec<ProjectWorkspaceInfo>, String> {
    state
        .engine
        .list_projects()
        .await
        .map_err(|e| e.to_string())
}

#[tauri::command]
pub async fn create_project(
    state: State<'_, AppState>,
    project_id: String,
    name: Option<String>,
    paper_title: Option<String>,
) -> Result<ProjectWorkspaceInfo, String> {
    state
        .engine
        .create_project(&project_id, name.as_deref(), paper_title.as_deref())
        .await
        .map_err(|e| e.to_string())
}

#[tauri::command]
pub async fn load_project(
    state: State<'_, AppState>,
    project_id: String,
) -> Result<ProjectWorkspaceInfo, String> {
    state
        .engine
        .load_project(&project_id)
        .await
        .map_err(|e| e.to_string())
}

#[tauri::command]
pub async fn ingest_paper(
    state: State<'_, AppState>,
    project_id: String,
    pdf_path: String,
) -> Result<ResearchPaperInfo, String> {
    state
        .engine
        .ingest_paper(&project_id, &pdf_path)
        .await
        .map_err(|e| e.to_string())
}

#[tauri::command]
pub async fn list_papers(
    state: State<'_, AppState>,
    project_id: String,
) -> Result<Vec<ResearchPaperInfo>, String> {
    state
        .engine
        .list_papers(&project_id)
        .await
        .map_err(|e| e.to_string())
}

#[tauri::command]
pub async fn search_papers(
    state: State<'_, AppState>,
    project_id: String,
    query: String,
    top_k: Option<usize>,
) -> Result<Vec<EvidenceReference>, String> {
    state
        .engine
        .search_papers(&project_id, &query, top_k.unwrap_or(6))
        .await
        .map_err(|e| e.to_string())
}

#[tauri::command]
pub async fn list_executions(
    state: State<'_, AppState>,
    project_id: String,
    limit: Option<usize>,
) -> Result<Vec<Value>, String> {
    state
        .engine
        .list_executions(&project_id, limit.unwrap_or(30))
        .await
        .map_err(|e| e.to_string())
}

#[tauri::command]
pub async fn save_uploaded_paper(
    project_root: String,
    filename: String,
    content_base64: String,
) -> Result<String, String> {
    let base_name = Path::new(filename.trim())
        .file_name()
        .and_then(|n| n.to_str())
        .ok_or_else(|| "Invalid PDF filename".to_string())?;
    if !base_name.to_ascii_lowercase().ends_with(".pdf") {
        return Err("Only .pdf files can be imported".to_string());
    }
    let rel_path = format!("paper/{base_name}");
    let dest = resolve_contained_path(&project_root, &rel_path)?;
    if let Some(parent) = dest.parent() {
        fs::create_dir_all(parent).map_err(|e| format!("Failed to create paper dir: {e}"))?;
    }
    let bytes = base64::engine::general_purpose::STANDARD
        .decode(content_base64.trim())
        .map_err(|e| format!("Invalid base64 payload: {e}"))?;
    if bytes.len() > MAX_PDF_UPLOAD_BYTES {
        return Err("Uploaded PDF exceeds maximum allowed size (50 MiB)".to_string());
    }
    if !bytes.starts_with(b"%PDF-") {
        return Err("Uploaded file is not a valid PDF document".to_string());
    }
    if let Ok(meta) = fs::symlink_metadata(&dest) {
        if meta.file_type().is_symlink() {
            return Err("Refusing to overwrite symlink in paper/".to_string());
        }
    }
    fs::write(&dest, bytes).map_err(|e| format!("Failed to save '{base_name}': {e}"))?;
    Ok(dest.to_string_lossy().to_string())
}

#[tauri::command]
pub async fn start_task(
    state: State<'_, AppState>,
    project_id: String,
    user_input: String,
    thread_id: Option<String>,
) -> Result<ServiceTurnResult, String> {
    state
        .engine
        .start_task(&project_id, &user_input, thread_id.as_deref())
        .await
        .map_err(|e| e.to_string())
}

#[tauri::command]
pub async fn resume_task(
    state: State<'_, AppState>,
    project_id: String,
    thread_id: String,
    resume_value: Value,
) -> Result<ServiceTurnResult, String> {
    state
        .engine
        .resume_task(&project_id, &thread_id, resume_value)
        .await
        .map_err(|e| e.to_string())
}

#[tauri::command]
pub async fn list_project_files(project_root: String) -> Result<Vec<WorkspaceFileEntry>, String> {
    let root = fs::canonicalize(&project_root)
        .map_err(|e| format!("Invalid project root '{project_root}': {e}"))?;
    let mut tree = Vec::new();
    for dir_name in WORKSPACE_ROOT_DIRS {
        let subdir = root.join(dir_name);
        if subdir.is_dir() {
            tree.push(WorkspaceFileEntry {
                name: (*dir_name).to_string(),
                rel_path: (*dir_name).to_string(),
                is_dir: true,
                children: collect_tree(&root, &subdir),
            });
        }
    }
    Ok(tree)
}

#[tauri::command]
pub async fn read_project_file(project_root: String, rel_path: String) -> Result<String, String> {
    let path = resolve_contained_path(&project_root, &rel_path)?;
    fs::read_to_string(&path).map_err(|e| format!("Failed to read '{rel_path}': {e}"))
}

#[tauri::command]
pub async fn write_project_file(
    project_root: String,
    rel_path: String,
    content: String,
) -> Result<(), String> {
    if content.len() > MAX_TEXT_WRITE_BYTES {
        return Err("File content exceeds maximum allowed size (2 MiB)".to_string());
    }
    let path = ensure_writable_path(&project_root, &rel_path)?;
    fs::write(&path, content).map_err(|e| format!("Failed to write '{rel_path}': {e}"))
}

#[tauri::command]
pub async fn read_project_file_base64(
    project_root: String,
    rel_path: String,
) -> Result<String, String> {
    let path = resolve_contained_path(&project_root, &rel_path)?;
    let bytes = fs::read(&path).map_err(|e| format!("Failed to read '{rel_path}': {e}"))?;
    Ok(base64::engine::general_purpose::STANDARD.encode(bytes))
}

#[tauri::command]
pub async fn kg_ingest_paper(
    state: State<'_, AppState>,
    project_id: String,
    pdf_path: String,
    document_id: Option<String>,
) -> Result<Value, String> {
    state
        .engine
        .call(
            "kg_ingest_paper",
            serde_json::json!({
                "project_id": project_id,
                "pdf_path": pdf_path,
                "document_id": document_id,
            }),
        )
        .await
        .map_err(|e| e.to_string())
}

#[tauri::command]
pub async fn kg_neighborhood(
    state: State<'_, AppState>,
    params: Value,
) -> Result<Value, String> {
    state
        .engine
        .call("kg_neighborhood", params)
        .await
        .map_err(|e| e.to_string())
}

#[tauri::command]
pub async fn kg_expand_node(
    state: State<'_, AppState>,
    params: Value,
) -> Result<Value, String> {
    state
        .engine
        .call("kg_expand_node", params)
        .await
        .map_err(|e| e.to_string())
}

#[tauri::command]
pub async fn kg_search(
    state: State<'_, AppState>,
    query: String,
    entity_types: Option<Vec<String>>,
    limit: Option<usize>,
) -> Result<Value, String> {
    state
        .engine
        .call(
            "kg_search",
            serde_json::json!({
                "query": query,
                "entity_types": entity_types.unwrap_or_default(),
                "limit": limit.unwrap_or(20),
            }),
        )
        .await
        .map_err(|e| e.to_string())
}

#[tauri::command]
pub async fn kg_find_path(
    state: State<'_, AppState>,
    source_id: String,
    target_id: String,
    max_hops: Option<usize>,
) -> Result<Value, String> {
    state
        .engine
        .call(
            "kg_find_path",
            serde_json::json!({
                "source_id": source_id,
                "target_id": target_id,
                "max_hops": max_hops.unwrap_or(4),
            }),
        )
        .await
        .map_err(|e| e.to_string())
}

#[tauri::command]
pub async fn kg_explain_entity(
    state: State<'_, AppState>,
    entity_id: String,
    question: Option<String>,
    paper_id: Option<String>,
    synthesize: Option<bool>,
) -> Result<Value, String> {
    state
        .engine
        .call(
            "kg_explain_entity",
            serde_json::json!({
                "entity_id": entity_id,
                "question": question,
                "paper_id": paper_id,
                "synthesize": synthesize.unwrap_or(true),
            }),
        )
        .await
        .map_err(|e| e.to_string())
}

#[tauri::command]
pub async fn kg_list_merges(state: State<'_, AppState>) -> Result<Value, String> {
    state
        .engine
        .call("kg_list_merges", serde_json::json!({}))
        .await
        .map_err(|e| e.to_string())
}

#[tauri::command]
pub async fn kg_decide_merge(
    state: State<'_, AppState>,
    merge_id: String,
    decision: String,
) -> Result<Value, String> {
    state
        .engine
        .call(
            "kg_decide_merge",
            serde_json::json!({
                "merge_id": merge_id,
                "decision": decision,
            }),
        )
        .await
        .map_err(|e| e.to_string())
}

#[tauri::command]
pub async fn kg_paper_highlights(
    state: State<'_, AppState>,
    document_id: String,
) -> Result<Value, String> {
    state
        .engine
        .call(
            "kg_paper_highlights",
            serde_json::json!({ "document_id": document_id }),
        )
        .await
        .map_err(|e| e.to_string())
}

#[tauri::command]
pub async fn kg_paper_citations(
    state: State<'_, AppState>,
    document_id: String,
) -> Result<Value, String> {
    state
        .engine
        .call(
            "kg_paper_citations",
            serde_json::json!({ "document_id": document_id }),
        )
        .await
        .map_err(|e| e.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn resolve_contained_path_blocks_traversal_and_allows_workspace_files() {
        let dir = tempfile::tempdir().expect("tempdir");
        let root = dir.path();
        fs::create_dir_all(root.join("source")).expect("mkdir source");
        fs::write(root.join("source/main.py"), "print('hi')\n").expect("write");

        let root_str = root.to_str().expect("utf8 path");
        assert!(resolve_contained_path(root_str, "source/main.py").is_ok());
        assert!(resolve_contained_path(root_str, "source/new_file.py").is_ok());
        assert!(resolve_contained_path(root_str, "../escape.py").is_err());
        assert!(resolve_contained_path(root_str, "/etc/passwd").is_err());
        assert!(resolve_contained_path(root_str, "   ").is_err());
    }
}
