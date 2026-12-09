use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::process::Stdio;
use std::sync::Arc;
use std::time::Duration;

use serde::Deserialize;
use serde_json::{json, Value};
use thiserror::Error;
use tokio::io::{AsyncBufReadExt, AsyncWriteExt, BufReader};
use tokio::process::{Child, ChildStdin, Command};
use tokio::sync::{oneshot, Mutex};
use uuid::Uuid;

use crate::protocol::{
    AthenaEvent, EngineFrame, EngineRequest, EngineStatus, EvidenceReference,
    ProjectWorkspaceInfo, ResearchPaperInfo, ServiceTurnResult,
};

#[derive(Debug, Error)]
pub enum EngineClientError {
    #[error("Failed to spawn Python engine ({python_bin}): {source}")]
    Spawn {
        python_bin: String,
        #[source]
        source: std::io::Error,
    },
    #[error("Engine process I/O error: {0}")]
    Io(#[from] std::io::Error),
    #[error("Invalid JSON frame from engine: {0}")]
    Json(#[from] serde_json::Error),
    #[error("Engine did not emit ready handshake within timeout")]
    HandshakeTimeout,
    #[error("Engine closed unexpectedly before responding")]
    ChannelClosed,
    #[error("Engine error ({code}): {message}")]
    Remote { code: String, message: String },
}

pub type EventCallback = Arc<dyn Fn(AthenaEvent) + Send + Sync>;

#[derive(Debug, Clone)]
pub struct EngineLaunchConfig {
    pub python_bin: PathBuf,
    pub workspace_dir: PathBuf,
    pub pythonpath: Option<PathBuf>,
    pub working_dir: Option<PathBuf>,
}

impl EngineLaunchConfig {
    /// Discover `.venv/bin/python`, `src/`, and `athena_workspace/` from env vars or repo layout.
    pub fn discover() -> Self {
        let repo_root = find_repo_root();

        let python_bin = std::env::var_os("ATHENA_PYTHON")
            .map(PathBuf::from)
            .or_else(|| {
                repo_root.as_ref().and_then(|root| {
                    let candidate = root.join(".venv/bin/python");
                    candidate.is_file().then_some(candidate)
                })
            })
            .unwrap_or_else(|| PathBuf::from("python3"));

        let workspace_dir = std::env::var_os("ATHENA_WORKSPACE")
            .map(PathBuf::from)
            .or_else(|| repo_root.as_ref().map(|root| root.join("athena_workspace")))
            .unwrap_or_else(|| PathBuf::from("athena_workspace"));

        let pythonpath = repo_root
            .as_ref()
            .map(|root| root.join("src"))
            .filter(|p| p.is_dir());

        Self {
            python_bin,
            workspace_dir,
            pythonpath,
            working_dir: repo_root,
        }
    }
}

fn find_repo_root() -> Option<PathBuf> {
    let mut candidates = Vec::new();
    if let Ok(cwd) = std::env::current_dir() {
        candidates.push(cwd);
    }
    if let Ok(exe) = std::env::current_exe() {
        if let Some(parent) = exe.parent() {
            candidates.push(parent.to_path_buf());
        }
    }
    if let Some(manifest_dir) = option_env!("CARGO_MANIFEST_DIR") {
        candidates.push(PathBuf::from(manifest_dir));
    }

    for start in candidates {
        let mut cur: Option<&Path> = Some(start.as_path());
        while let Some(dir) = cur {
            if dir.join("pyproject.toml").is_file() && dir.join("src/athena/engine").is_dir() {
                return Some(dir.to_path_buf());
            }
            cur = dir.parent();
        }
    }
    None
}

type PendingMap = Arc<Mutex<HashMap<String, oneshot::Sender<Result<Value, EngineClientError>>>>>;

/// Async client managing the `python -m athena.engine` sidecar over NDJSON stdio.
pub struct EngineClient {
    config: EngineLaunchConfig,
    protocol_version: String,
    workspace_base_dir: String,
    model_name: String,
    api_mode: String,
    stdin: Arc<Mutex<ChildStdin>>,
    pending: PendingMap,
    child: Arc<Mutex<Child>>,
}

impl EngineClient {
    /// Spawn `python -m athena.engine` and wait for its initial `ready` frame.
    pub async fn spawn(
        config: EngineLaunchConfig,
        on_event: Option<EventCallback>,
    ) -> Result<Self, EngineClientError> {
        let mut cmd = Command::new(&config.python_bin);
        cmd.arg("-m")
            .arg("athena.engine")
            .arg("--workspace")
            .arg(&config.workspace_dir)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .kill_on_drop(true);

        if let Some(ref cwd) = config.working_dir {
            cmd.current_dir(cwd);
        }
        if let Some(ref src_dir) = config.pythonpath {
            cmd.env("PYTHONPATH", src_dir);
        }

        let mut child = cmd.spawn().map_err(|source| EngineClientError::Spawn {
            python_bin: config.python_bin.display().to_string(),
            source,
        })?;

        let stdin = child
            .stdin
            .take()
            .ok_or(EngineClientError::ChannelClosed)?;
        let stdout = child
            .stdout
            .take()
            .ok_or(EngineClientError::ChannelClosed)?;
        let stderr = child.stderr.take();

        if let Some(stderr_pipe) = stderr {
            tokio::spawn(async move {
                let mut reader = BufReader::new(stderr_pipe).lines();
                while let Ok(Some(line)) = reader.next_line().await {
                    eprintln!("[athena-engine] {line}");
                }
            });
        }

        let pending: PendingMap = Arc::new(Mutex::new(HashMap::new()));
        let (ready_tx, ready_rx) = oneshot::channel::<(String, String, String, String)>();

        let pending_reader = Arc::clone(&pending);
        tokio::spawn(async move {
            let mut lines = BufReader::new(stdout).lines();
            let mut ready_sender = Some(ready_tx);

            while let Ok(Some(line)) = lines.next_line().await {
                let trimmed = line.trim();
                if trimmed.is_empty() {
                    continue;
                }
                match serde_json::from_str::<EngineFrame>(trimmed) {
                    Ok(EngineFrame::Ready {
                        version,
                        workspace_base_dir,
                        model_name,
                        api_mode,
                    }) => {
                        if let Some(tx) = ready_sender.take() {
                            let _ = tx.send((version, workspace_base_dir, model_name, api_mode));
                        }
                    }
                    Ok(EngineFrame::Event { event }) => {
                        if let Some(ref cb) = on_event {
                            cb(event);
                        }
                    }
                    Ok(EngineFrame::Response {
                        id,
                        ok,
                        result,
                        error,
                        ..
                    }) => {
                        if let Some(tx) = pending_reader.lock().await.remove(&id) {
                            if ok {
                                let _ = tx.send(Ok(result.unwrap_or(Value::Null)));
                            } else {
                                let err = error.unwrap_or(crate::protocol::EngineErrorPayload {
                                    code: "unknown_error".to_string(),
                                    message: "Unknown engine error".to_string(),
                                });
                                let _ = tx.send(Err(EngineClientError::Remote {
                                    code: err.code,
                                    message: err.message,
                                }));
                            }
                        }
                    }
                    Err(err) => {
                        eprintln!("[athena-engine] Failed to parse frame: {err}; raw={trimmed}");
                    }
                }
            }

            // Fail any in-flight requests if the sidecar exits.
            let mut map = pending_reader.lock().await;
            for (_, tx) in map.drain() {
                let _ = tx.send(Err(EngineClientError::ChannelClosed));
            }
        });

        let (protocol_version, workspace_base_dir, model_name, api_mode) =
            tokio::time::timeout(Duration::from_secs(15), ready_rx)
                .await
                .map_err(|_| EngineClientError::HandshakeTimeout)?
                .map_err(|_| EngineClientError::ChannelClosed)?;

        Ok(Self {
            config,
            protocol_version,
            workspace_base_dir,
            model_name,
            api_mode,
            stdin: Arc::new(Mutex::new(stdin)),
            pending,
            child: Arc::new(Mutex::new(child)),
        })
    }

    pub fn status(&self) -> EngineStatus {
        EngineStatus {
            connected: true,
            protocol_version: self.protocol_version.clone(),
            workspace_base_dir: self.workspace_base_dir.clone(),
            python_bin: self.config.python_bin.display().to_string(),
            model_name: self.model_name.clone(),
            api_mode: self.api_mode.clone(),
        }
    }

    /// Send a typed request frame and await the matching response frame.
    pub async fn call(&self, method: &str, params: Value) -> Result<Value, EngineClientError> {
        let id = Uuid::new_v4().simple().to_string();
        let req = EngineRequest {
            id: id.clone(),
            method: method.to_string(),
            params,
        };
        let mut encoded = serde_json::to_string(&req)?;
        encoded.push('\n');

        let (tx, rx) = oneshot::channel();
        self.pending.lock().await.insert(id.clone(), tx);

        {
            let mut stdin = self.stdin.lock().await;
            if let Err(err) = stdin.write_all(encoded.as_bytes()).await {
                self.pending.lock().await.remove(&id);
                return Err(EngineClientError::Io(err));
            }
            if let Err(err) = stdin.flush().await {
                self.pending.lock().await.remove(&id);
                return Err(EngineClientError::Io(err));
            }
        }

        rx.await.map_err(|_| EngineClientError::ChannelClosed)?
    }

    pub async fn ping(&self) -> Result<String, EngineClientError> {
        #[derive(Deserialize)]
        struct PingOut {
            version: String,
        }
        let val = self.call("ping", json!({})).await?;
        let parsed: PingOut = serde_json::from_value(val)?;
        Ok(parsed.version)
    }

    pub async fn list_projects(&self) -> Result<Vec<ProjectWorkspaceInfo>, EngineClientError> {
        #[derive(Deserialize)]
        struct ProjectsOut {
            projects: Vec<ProjectWorkspaceInfo>,
        }
        let val = self.call("list_projects", json!({})).await?;
        let parsed: ProjectsOut = serde_json::from_value(val)?;
        Ok(parsed.projects)
    }

    pub async fn create_project(
        &self,
        project_id: &str,
        name: Option<&str>,
        paper_title: Option<&str>,
    ) -> Result<ProjectWorkspaceInfo, EngineClientError> {
        #[derive(Deserialize)]
        struct ProjectOut {
            project: ProjectWorkspaceInfo,
        }
        let val = self
            .call(
                "create_project",
                json!({
                    "project_id": project_id,
                    "name": name,
                    "paper_title": paper_title.unwrap_or(""),
                    "exist_ok": true,
                }),
            )
            .await?;
        let parsed: ProjectOut = serde_json::from_value(val)?;
        Ok(parsed.project)
    }

    pub async fn load_project(
        &self,
        project_id: &str,
    ) -> Result<ProjectWorkspaceInfo, EngineClientError> {
        #[derive(Deserialize)]
        struct ProjectOut {
            project: ProjectWorkspaceInfo,
        }
        let val = self
            .call("load_project", json!({ "project_id": project_id }))
            .await?;
        let parsed: ProjectOut = serde_json::from_value(val)?;
        Ok(parsed.project)
    }

    pub async fn ingest_paper(
        &self,
        project_id: &str,
        pdf_path: &str,
    ) -> Result<ResearchPaperInfo, EngineClientError> {
        #[derive(Deserialize)]
        struct PaperOut {
            paper: ResearchPaperInfo,
        }
        let val = self
            .call(
                "ingest_paper",
                json!({
                    "project_id": project_id,
                    "pdf_path": pdf_path,
                }),
            )
            .await?;
        let parsed: PaperOut = serde_json::from_value(val)?;
        Ok(parsed.paper)
    }

    pub async fn list_papers(
        &self,
        project_id: &str,
    ) -> Result<Vec<ResearchPaperInfo>, EngineClientError> {
        #[derive(Deserialize)]
        struct PapersOut {
            papers: Vec<ResearchPaperInfo>,
        }
        let val = self
            .call("list_papers", json!({ "project_id": project_id }))
            .await?;
        let parsed: PapersOut = serde_json::from_value(val)?;
        Ok(parsed.papers)
    }

    pub async fn search_papers(
        &self,
        project_id: &str,
        query: &str,
        top_k: usize,
    ) -> Result<Vec<EvidenceReference>, EngineClientError> {
        #[derive(Deserialize)]
        struct SearchOut {
            citations: Vec<EvidenceReference>,
        }
        let val = self
            .call(
                "search_papers",
                json!({
                    "project_id": project_id,
                    "query": query,
                    "top_k": top_k,
                }),
            )
            .await?;
        let parsed: SearchOut = serde_json::from_value(val)?;
        Ok(parsed.citations)
    }

    pub async fn list_executions(
        &self,
        project_id: &str,
        limit: usize,
    ) -> Result<Vec<Value>, EngineClientError> {
        #[derive(Deserialize)]
        struct ExecsOut {
            executions: Vec<Value>,
        }
        let val = self
            .call(
                "list_executions",
                json!({
                    "project_id": project_id,
                    "limit": limit,
                }),
            )
            .await?;
        let parsed: ExecsOut = serde_json::from_value(val)?;
        Ok(parsed.executions)
    }

    pub async fn start_task(
        &self,
        project_id: &str,
        user_input: &str,
        thread_id: Option<&str>,
    ) -> Result<ServiceTurnResult, EngineClientError> {
        #[derive(Deserialize)]
        struct TurnOut {
            turn: ServiceTurnResult,
        }
        let val = self
            .call(
                "start_task",
                json!({
                    "project_id": project_id,
                    "user_input": user_input,
                    "thread_id": thread_id,
                }),
            )
            .await?;
        let parsed: TurnOut = serde_json::from_value(val)?;
        Ok(parsed.turn)
    }

    pub async fn resume_task(
        &self,
        project_id: &str,
        thread_id: &str,
        resume_value: Value,
    ) -> Result<ServiceTurnResult, EngineClientError> {
        #[derive(Deserialize)]
        struct TurnOut {
            turn: ServiceTurnResult,
        }
        let val = self
            .call(
                "resume_task",
                json!({
                    "project_id": project_id,
                    "thread_id": thread_id,
                    "resume_value": resume_value,
                }),
            )
            .await?;
        let parsed: TurnOut = serde_json::from_value(val)?;
        Ok(parsed.turn)
    }

    pub async fn shutdown(&self) -> Result<(), EngineClientError> {
        let _ = self.call("shutdown", json!({})).await;
        let mut child = self.child.lock().await;
        let _ = tokio::time::timeout(Duration::from_secs(3), child.wait()).await;
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_ready_event_and_response_frames() {
        let ready_json =
            r#"{"type":"ready","version":"0.1.0","workspace_base_dir":"/tmp/athena"}"#;
        let ready: EngineFrame = serde_json::from_str(ready_json).expect("ready frame");
        assert!(matches!(ready, EngineFrame::Ready { .. }));

        let event_json = r#"{"type":"event","event":{"event_id":"e1","event_type":"agent_started","run_id":"r1","agent_name":"supervisor","payload":{},"timestamp":"2026-12-09T00:00:00Z"}}"#;
        let event: EngineFrame = serde_json::from_str(event_json).expect("event frame");
        assert!(matches!(event, EngineFrame::Event { .. }));

        let resp_json = r#"{"type":"response","id":"1","method":"ping","ok":true,"result":{"version":"0.1.0"},"error":null}"#;
        let resp: EngineFrame = serde_json::from_str(resp_json).expect("response frame");
        assert!(matches!(resp, EngineFrame::Response { ok: true, .. }));
    }

    #[tokio::test]
    async fn python_engine_sidecar_roundtrip() {
        let mut cfg = EngineLaunchConfig::discover();
        let temp_ws = tempfile::tempdir().expect("tempdir");
        cfg.workspace_dir = temp_ws.path().to_path_buf();

        let client = EngineClient::spawn(cfg, None)
            .await
            .expect("spawn python athena.engine");

        let version = client.ping().await.expect("ping");
        assert_eq!(version, "0.1.0");

        let created = client
            .create_project("rust-e2e", Some("Rust E2E"), None)
            .await
            .expect("create_project");
        assert_eq!(created.project_id, "rust-e2e");

        let listed = client.list_projects().await.expect("list_projects");
        assert_eq!(listed.len(), 1);
        assert_eq!(listed[0].project_id, "rust-e2e");

        let loaded = client.load_project("rust-e2e").await.expect("load_project");
        assert_eq!(loaded.project_id, "rust-e2e");

        let err = client
            .load_project("does-not-exist")
            .await
            .expect_err("missing project must return error");
        assert!(matches!(err, EngineClientError::Remote { .. }));

        client.shutdown().await.expect("shutdown");
    }
}
