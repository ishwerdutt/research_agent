pub mod commands;
pub mod engine;
pub mod protocol;

use std::sync::Arc;

use tauri::{Emitter, Manager};

use crate::commands::AppState;
use crate::engine::{EngineClient, EngineLaunchConfig};

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .setup(|app| {
            let handle = app.handle().clone();
            let event_cb = Arc::new(move |event| {
                let _ = handle.emit("athena://event", event);
            });

            let config = EngineLaunchConfig::discover();
            let engine = tauri::async_runtime::block_on(EngineClient::spawn(config, Some(event_cb)))
                .map_err(|e| std::io::Error::new(std::io::ErrorKind::Other, e.to_string()))?;

            app.manage(AppState {
                engine: Arc::new(engine),
            });
            Ok(())
        })
        .on_window_event(|window, event| {
            if let tauri::WindowEvent::CloseRequested { .. } = event {
                if let Some(state) = window.try_state::<AppState>() {
                    let engine = Arc::clone(&state.engine);
                    tauri::async_runtime::spawn(async move {
                        let _ = engine.shutdown().await;
                    });
                }
            }
        })
        .invoke_handler(tauri::generate_handler![
            commands::get_engine_status,
            commands::list_projects,
            commands::create_project,
            commands::load_project,
            commands::ingest_paper,
            commands::list_papers,
            commands::search_papers,
            commands::list_executions,
            commands::save_uploaded_paper,
            commands::start_task,
            commands::resume_task,
            commands::list_project_files,
            commands::read_project_file,
            commands::write_project_file,
            commands::read_project_file_base64,
            commands::kg_ingest_paper,
            commands::kg_neighborhood,
            commands::kg_expand_node,
            commands::kg_search,
            commands::kg_find_path,
            commands::kg_explain_entity,
            commands::kg_list_merges,
            commands::kg_decide_merge,
            commands::kg_paper_highlights,
            commands::kg_paper_citations,
        ])
        .run(tauri::generate_context!())
        .expect("error while running Athena Tauri application");
}
