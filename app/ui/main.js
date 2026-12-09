const { invoke } = window.__TAURI__.core;
const { listen } = window.__TAURI__.event;

const state = {
  projects: [],
  activeProject: null,
  activeFile: null,
  activeThreadId: null,
  busy: false,
  pendingInterrupt: null,
  fileFilter: "",
};

const els = {
  projectLabel: document.getElementById("active-project-label"),
  engineBadge: document.getElementById("engine-status-badge"),
  projectSelect: document.getElementById("project-select"),
  fileFilter: document.getElementById("file-filter"),
  fileTree: document.getElementById("file-tree"),
  paperFilename: document.getElementById("paper-filename"),
  paperViewer: document.getElementById("paper-viewer"),
  editorTitle: document.getElementById("editor-title"),
  codeTextarea: document.getElementById("code-textarea"),
  diffPreview: document.getElementById("diff-preview"),
  btnTabCode: document.getElementById("btn-tab-code"),
  btnTabDiff: document.getElementById("btn-tab-diff"),
  btnSaveFile: document.getElementById("btn-save-file"),
  executionBadge: document.getElementById("execution-badge"),
  executionLogs: document.getElementById("execution-logs"),
  artifactPreview: document.getElementById("artifact-preview"),
  chatMessages: document.getElementById("chat-messages"),
  threadLabel: document.getElementById("thread-label"),
  interruptCard: document.getElementById("interrupt-card"),
  interruptTitle: document.getElementById("interrupt-title"),
  interruptDetails: document.getElementById("interrupt-details"),
  interruptAnswerRow: document.getElementById("interrupt-answer-row"),
  interruptAnswerInput: document.getElementById("interrupt-answer-input"),
  btnApprove: document.getElementById("btn-approve"),
  btnReject: document.getElementById("btn-reject"),
  btnSubmitAnswer: document.getElementById("btn-submit-answer"),
  promptForm: document.getElementById("prompt-form"),
  promptInput: document.getElementById("prompt-input"),
  btnSend: document.getElementById("btn-send"),
  btnNewThread: document.getElementById("btn-new-thread"),
  btnNewProject: document.getElementById("btn-new-project"),
  btnIngestPdf: document.getElementById("btn-ingest-pdf"),
  btnThemeToggle: document.getElementById("btn-theme-toggle"),
};

function appendLog(line) {
  els.executionLogs.textContent += `${line}\n`;
  els.executionLogs.scrollTop = els.executionLogs.scrollHeight;
}

function setBadge(el, text, variant) {
  el.textContent = text;
  el.className = `pill pill-${variant}`;
}

function addMessage(role, text, citations = []) {
  const box = document.createElement("div");
  box.className = `msg ${role === "user" ? "msg-user" : "msg-agent"}`;

  const meta = document.createElement("div");
  meta.className = "msg-meta";
  meta.textContent = role === "user" ? "You" : "Athena";
  box.appendChild(meta);

  const body = document.createElement("div");
  body.textContent = text;
  box.appendChild(body);

  if (citations.length > 0) {
    const row = document.createElement("div");
    row.className = "citations-row";
    for (const c of citations) {
      const chip = document.createElement("span");
      chip.className = "citation-chip";
      chip.textContent = `${c.section} (p.${c.page_number})`;
      row.appendChild(chip);
    }
    box.appendChild(row);
  }

  els.chatMessages.appendChild(box);
  els.chatMessages.scrollTop = els.chatMessages.scrollHeight;
}

function switchEditorTab(mode) {
  const showCode = mode === "code";
  els.codeTextarea.classList.toggle("hidden", !showCode);
  els.diffPreview.classList.toggle("hidden", showCode);
  els.btnTabCode.classList.toggle("active", showCode);
  els.btnTabDiff.classList.toggle("active", !showCode);
}

async function refreshFileTree() {
  if (!state.activeProject) return;
  const tree = await invoke("list_project_files", {
    projectRoot: state.activeProject.root,
  });
  els.fileTree.innerHTML = "";
  const filter = state.fileFilter.trim().toLowerCase();

  function renderNodes(nodes, depth) {
    for (const node of nodes) {
      if (node.is_dir) {
        const folder = document.createElement("div");
        folder.className = "tree-folder";
        folder.style.paddingLeft = `${6 + depth * 10}px`;
        folder.textContent = node.name;
        els.fileTree.appendChild(folder);
        renderNodes(node.children || [], depth + 1);
      } else if (!filter || node.rel_path.toLowerCase().includes(filter)) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = `tree-file ${state.activeFile === node.rel_path ? "active" : ""}`;
        btn.style.paddingLeft = `${10 + depth * 10}px`;
        btn.textContent = node.name;
        btn.title = node.rel_path;
        btn.addEventListener("click", () => openProjectFile(node.rel_path));
        els.fileTree.appendChild(btn);
      }
    }
  }

  renderNodes(tree, 0);

  // Auto-open the first PDF found if Paper Reader is empty.
  const firstPdf = findFirstFile(tree, (p) => p.toLowerCase().endsWith(".pdf"));
  if (firstPdf) {
    await openPdf(firstPdf);
  } else {
    els.paperFilename.textContent = "No PDF loaded";
    els.paperViewer.innerHTML =
      '<div class="empty-state">Select a PDF from <code>paper/</code> or click <strong>Ingest PDF</strong>.</div>';
  }
}

function findFirstFile(nodes, predicate) {
  for (const node of nodes) {
    if (!node.is_dir && predicate(node.rel_path)) return node.rel_path;
    if (node.children) {
      const hit = findFirstFile(node.children, predicate);
      if (hit) return hit;
    }
  }
  return null;
}

async function openPdf(relPath) {
  if (!state.activeProject) return;
  const b64 = await invoke("read_project_file_base64", {
    projectRoot: state.activeProject.root,
    relPath,
  });
  els.paperFilename.textContent = relPath;
  els.paperViewer.innerHTML = `<iframe src="data:application/pdf;base64,${b64}"></iframe>`;
}

async function openImageArtifact(relPath) {
  if (!state.activeProject) return;
  const b64 = await invoke("read_project_file_base64", {
    projectRoot: state.activeProject.root,
    relPath,
  });
  const ext = relPath.toLowerCase().endsWith(".svg") ? "svg+xml" : "png";
  const img = document.createElement("img");
  img.src = `data:image/${ext};base64,${b64}`;
  img.alt = relPath;
  els.artifactPreview.innerHTML = "";
  els.artifactPreview.appendChild(img);
}

async function openProjectFile(relPath) {
  if (!state.activeProject) return;
  const lower = relPath.toLowerCase();
  if (lower.endsWith(".pdf")) {
    await openPdf(relPath);
    return;
  }
  if (lower.endsWith(".png") || lower.endsWith(".svg")) {
    await openImageArtifact(relPath);
    return;
  }
  const text = await invoke("read_project_file", {
    projectRoot: state.activeProject.root,
    relPath,
  });
  state.activeFile = relPath;
  els.editorTitle.textContent = relPath;
  els.codeTextarea.value = text;
  els.btnSaveFile.disabled = false;
  switchEditorTab("code");
  await refreshFileTree();
}

async function activateProject(project) {
  state.activeProject = project;
  state.activeFile = null;
  state.activeThreadId = null;
  els.projectLabel.textContent = project.project_id;
  els.threadLabel.textContent = "new thread";
  els.editorTitle.textContent = "Code Editor";
  els.codeTextarea.value = "";
  els.btnSaveFile.disabled = true;
  els.chatMessages.innerHTML = "";
  els.interruptCard.classList.add("hidden");
  await refreshFileTree();
}

async function loadProjects(preferredId = null) {
  let projects = await invoke("list_projects");
  if (projects.length === 0) {
    const created = await invoke("create_project", {
      projectId: "default-paper",
      name: "Default Paper",
      paperTitle: null,
    });
    projects = [created];
  }
  state.projects = projects;
  els.projectSelect.innerHTML = "";
  for (const p of projects) {
    const opt = document.createElement("option");
    opt.value = p.project_id;
    opt.textContent = p.project_id;
    els.projectSelect.appendChild(opt);
  }
  const selected =
    projects.find((p) => p.project_id === preferredId) || projects[0];
  els.projectSelect.value = selected.project_id;
  await activateProject(selected);
}

function handleTurnResult(turn) {
  state.activeThreadId = turn.thread_id;
  els.threadLabel.textContent = turn.thread_id.slice(0, 8);

  if (turn.answer) {
    addMessage("assistant", turn.answer, turn.citations || []);
  }

  if (turn.status === "awaiting_approval" || turn.status === "awaiting_answer") {
    state.pendingInterrupt = turn;
    const isApproval = turn.status === "awaiting_approval";
    els.interruptCard.classList.remove("hidden");
    els.interruptTitle.textContent = isApproval
      ? "Execution Approval Required"
      : "Clarification Question";
    els.interruptDetails.textContent = JSON.stringify(
      turn.interrupt_payload || {},
      null,
      2
    );

    if (isApproval && turn.interrupt_payload && turn.interrupt_payload.proposed_files) {
      const patches = turn.interrupt_payload.proposed_files
        .map((f) => `--- ${f.path} ---\n${f.content || ""}`)
        .join("\n\n");
      els.diffPreview.textContent = patches || "No file patches listed.";
      switchEditorTab("diff");
    }

    els.btnApprove.classList.toggle("hidden", !isApproval);
    els.btnReject.classList.toggle("hidden", !isApproval);
    els.interruptAnswerRow.classList.toggle("hidden", isApproval);
    els.btnSubmitAnswer.classList.toggle("hidden", isApproval);
    setBadge(els.executionBadge, "AWAITING", "warn");
  } else {
    state.pendingInterrupt = null;
    els.interruptCard.classList.add("hidden");
    if (turn.verification_report) {
      const vr = turn.verification_report;
      setBadge(
        els.executionBadge,
        vr.passed ? `PASSED (${vr.passed_count}/${vr.total})` : "FAILED",
        vr.passed ? "ok" : "err"
      );
      if (vr.output) appendLog(vr.output);
    } else if (turn.error) {
      setBadge(els.executionBadge, "FAILED", "err");
      appendLog(`Error: ${turn.error}`);
    } else {
      setBadge(els.executionBadge, "COMPLETED", "ok");
    }
    refreshFileTree();
  }
}

async function submitPrompt(text) {
  if (!state.activeProject || !text.trim() || state.busy) return;
  state.busy = true;
  els.btnSend.disabled = true;
  setBadge(els.executionBadge, "RUNNING", "warn");
  addMessage("user", text);

  try {
    const turn = await invoke("start_task", {
      projectId: state.activeProject.project_id,
      userInput: text,
      threadId: state.activeThreadId,
    });
    handleTurnResult(turn);
  } catch (err) {
    setBadge(els.executionBadge, "ERROR", "err");
    addMessage("assistant", `Engine error: ${err}`);
    appendLog(`Error: ${err}`);
  } finally {
    state.busy = false;
    els.btnSend.disabled = false;
  }
}

async function resumeInterrupt(resumeValue) {
  if (!state.activeProject || !state.activeThreadId || state.busy) return;
  state.busy = true;
  els.btnApprove.disabled = true;
  els.btnReject.disabled = true;
  setBadge(els.executionBadge, "RUNNING", "warn");

  try {
    const turn = await invoke("resume_task", {
      projectId: state.activeProject.project_id,
      threadId: state.activeThreadId,
      resumeValue,
    });
    handleTurnResult(turn);
  } catch (err) {
    setBadge(els.executionBadge, "ERROR", "err");
    addMessage("assistant", `Resume error: ${err}`);
    appendLog(`Error: ${err}`);
  } finally {
    state.busy = false;
    els.btnApprove.disabled = false;
    els.btnReject.disabled = false;
  }
}

async function bootstrap() {
  await listen("athena://event", (msg) => {
    const ev = msg.payload;
    appendLog(`[${ev.agent_name}] ${ev.event_type}`);
    if (
      ev.event_type === "artifact_created" &&
      ev.payload &&
      typeof ev.payload.path === "string"
    ) {
      const p = ev.payload.path;
      if (p.endsWith(".png") || p.endsWith(".svg")) {
        openImageArtifact(p).catch(() => {});
      }
    }
  });

  const status = await invoke("get_engine_status");
  setBadge(
    els.engineBadge,
    `engine v${status.protocol_version}`,
    status.connected ? "ok" : "err"
  );
  appendLog(`Connected to python engine (${status.python_bin})`);

  await loadProjects();
}

els.projectSelect.addEventListener("change", async (e) => {
  const chosen = state.projects.find((p) => p.project_id === e.target.value);
  if (chosen) await activateProject(chosen);
});

els.fileFilter.addEventListener("input", (e) => {
  state.fileFilter = e.target.value;
  refreshFileTree();
});

els.btnTabCode.addEventListener("click", () => switchEditorTab("code"));
els.btnTabDiff.addEventListener("click", () => switchEditorTab("diff"));

els.btnSaveFile.addEventListener("click", async () => {
  if (!state.activeProject || !state.activeFile) return;
  await invoke("write_project_file", {
    projectRoot: state.activeProject.root,
    relPath: state.activeFile,
    content: els.codeTextarea.value,
  });
  appendLog(`Saved ${state.activeFile}`);
});

els.promptForm.addEventListener("submit", (e) => {
  e.preventDefault();
  const text = els.promptInput.value.trim();
  if (!text) return;
  els.promptInput.value = "";
  submitPrompt(text);
});

els.btnNewThread.addEventListener("click", () => {
  state.activeThreadId = null;
  els.threadLabel.textContent = "new thread";
  els.chatMessages.innerHTML = "";
  els.interruptCard.classList.add("hidden");
});

els.btnApprove.addEventListener("click", () => resumeInterrupt({ approved: true }));
els.btnReject.addEventListener("click", () => resumeInterrupt({ approved: false }));
els.btnSubmitAnswer.addEventListener("click", () => {
  const answer = els.interruptAnswerInput.value.trim();
  if (!answer) return;
  els.interruptAnswerInput.value = "";
  resumeInterrupt({ answer });
});

els.btnNewProject.addEventListener("click", async () => {
  const id = window.prompt("New project slug (letters, digits, - or _):");
  if (!id || !id.trim()) return;
  const created = await invoke("create_project", {
    projectId: id.trim(),
    name: id.trim(),
    paperTitle: null,
  });
  await loadProjects(created.project_id);
});

els.btnIngestPdf.addEventListener("click", async () => {
  if (!state.activeProject) return;
  const pdfPath = window.prompt("Absolute path to paper PDF:");
  if (!pdfPath || !pdfPath.trim()) return;
  const paper = await invoke("ingest_paper", {
    projectId: state.activeProject.project_id,
    pdfPath: pdfPath.trim(),
  });
  appendLog(`Ingested ${paper.title} (${paper.page_count} pages)`);
  await refreshFileTree();
});

els.btnThemeToggle.addEventListener("click", () => {
  const root = document.documentElement;
  const next = root.getAttribute("data-theme") === "dark" ? "light" : "dark";
  root.setAttribute("data-theme", next);
  els.btnThemeToggle.textContent = next === "dark" ? "Light Theme" : "Dark Theme";
});

window.addEventListener("keydown", (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
    e.preventDefault();
    els.fileFilter.focus();
  }
});

bootstrap().catch((err) => {
  setBadge(els.engineBadge, "disconnected", "err");
  appendLog(`Bootstrap failed: ${err}`);
});
