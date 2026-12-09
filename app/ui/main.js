const { invoke } = window.__TAURI__.core;
const { listen } = window.__TAURI__.event;

const state = {
  engineStatus: null,
  projects: [],
  activeProject: null,
  papers: [],
  activePaperIndex: 0,
  executions: [],
  fileTree: [],
  activeFile: null,
  activeThreadId: null,
  pendingInterrupt: null,
  pendingPatches: [],
  busy: false,
  activeScreen: "home",
  activeBottomTab: "tests",
  readerMode: "pdf",
  eventLogs: [],
  terminalLogs: [],
  activityLogs: [],
  lastTurnReport: null,
  searchResults: [],
  selectedConceptIdx: 0,
  selectedVizPath: null,
};

const $ = (id) => document.getElementById(id);

function appendActivity(line) {
  state.activityLogs.push(line);
  $("assistant-activity-text").textContent = line;
  if (state.activeBottomTab === "activity" || state.activeBottomTab === "logs") {
    renderBottomPanel();
  }
}

function setAgentStatus(label, tone = "success") {
  const statusEl = $("status-agent");
  const dotEl = $("status-agent-dot");
  const textEl = $("status-agent-text");
  textEl.textContent = `Agent: ${label}`;

  const tones = {
    success: ["text-light-success dark:text-dark-success", "bg-light-success dark:bg-dark-success"],
    warn: ["text-light-warning dark:text-dark-warning", "bg-light-warning dark:bg-dark-warning"],
    error: ["text-light-error dark:text-dark-error", "bg-light-error dark:bg-dark-error"],
  };
  const [textCls, dotCls] = tones[tone] || tones.success;
  statusEl.className = `inline-flex items-center gap-gutter-xs font-mono text-mono-sm ${textCls}`;
  dotEl.className = `w-1.5 h-1.5 rounded-full ${dotCls}`;
}

function switchScreen(screen) {
  state.activeScreen = screen;
  document.querySelectorAll(".workspace-view").forEach((el) => {
    el.classList.toggle("hidden", el.id !== `view-${screen}`);
  });

  document.querySelectorAll(".ws-tab").forEach((tab) => {
    const active = tab.getAttribute("data-screen") === screen;
    tab.setAttribute("aria-selected", String(active));
    tab.className = active
      ? "ws-tab px-gutter-md h-full flex items-center gap-gutter-xs border-b-2 border-accent text-light-on-surface dark:text-dark-on-surface bg-light-surface dark:bg-dark-surface shrink-0 transition-colors"
      : "ws-tab px-gutter-md h-full flex items-center gap-gutter-xs border-b-2 border-transparent text-light-on-surface-variant dark:text-dark-on-surface-variant hover:text-light-on-surface dark:hover:text-dark-on-surface shrink-0 transition-colors";
  });

  document.querySelectorAll(".sidebar-nav-btn").forEach((btn) => {
    const active = btn.getAttribute("data-screen") === screen;
    btn.className = active
      ? "sidebar-nav-btn w-full flex items-center justify-between px-gutter-sm py-1.5 rounded bg-light-surface-container-high dark:bg-dark-surface-container-high text-light-on-surface dark:text-dark-on-surface text-left transition-colors"
      : "sidebar-nav-btn w-full flex items-center justify-between px-gutter-sm py-1.5 rounded text-light-on-surface-variant dark:text-dark-on-surface-variant hover:bg-light-surface-container dark:hover:bg-dark-surface-container hover:text-light-on-surface dark:hover:text-dark-on-surface text-left transition-colors";
  });
}

function switchBottomTab(tabName) {
  state.activeBottomTab = tabName;
  document.querySelectorAll(".bottom-tab").forEach((tab) => {
    const active = tab.getAttribute("data-bottom-tab") === tabName;
    tab.setAttribute("aria-selected", String(active));
    tab.className = active
      ? "bottom-tab shrink-0 h-full font-label text-label-md text-light-on-surface dark:text-dark-on-surface border-b-2 border-accent"
      : "bottom-tab shrink-0 h-full font-label text-label-md text-light-on-surface-variant dark:text-dark-on-surface-variant hover:text-light-on-surface dark:hover:text-dark-on-surface border-b-2 border-transparent";
  });
  renderBottomPanel();
}

function flattenFiles(nodes, out = []) {
  for (const node of nodes) {
    if (node.is_dir) {
      flattenFiles(node.children || [], out);
    } else {
      out.push(node);
    }
  }
  return out;
}

function renderStatusBar() {
  const projId = state.activeProject ? state.activeProject.project_id : "-";
  const paper = state.papers[state.activePaperIndex];
  $("title-project-id").textContent = projId;
  $("status-project").textContent = `Project: ${projId}`;
  $("status-paper").textContent = paper ? `Paper: ${paper.title} (${paper.page_count} pp)` : "Paper: none";
  $("status-file").textContent = state.activeFile ? `File: ${state.activeFile}` : "File: none";
  $("assistant-context-label").textContent = paper
    ? `Context: ${paper.title}`
    : state.activeFile
    ? `Context: ${state.activeFile}`
    : "Context: Workspace";

  if (state.activeFile) {
    $("composer-chip-row").classList.remove("hidden");
    $("composer-file-chip").textContent = state.activeFile;
  } else {
    $("composer-chip-row").classList.add("hidden");
  }
}

function renderSidebarProjects() {
  const filter = ($("sidebar-filter").value || "").trim().toLowerCase();
  const list = $("recent-projects-list");
  list.innerHTML = "";
  for (const proj of state.projects) {
    if (filter && !proj.project_id.toLowerCase().includes(filter)) continue;
    const isActive = state.activeProject && state.activeProject.project_id === proj.project_id;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = isActive
      ? "w-full flex items-center gap-gutter-sm px-gutter-sm py-1.5 rounded bg-light-surface-container dark:bg-dark-surface-container text-light-on-surface dark:text-dark-on-surface text-left"
      : "w-full flex items-center gap-gutter-sm px-gutter-sm py-1.5 rounded text-light-on-surface-variant dark:text-dark-on-surface-variant hover:bg-light-surface-container dark:hover:bg-dark-surface-container text-left transition-colors";
    btn.innerHTML = `
      <span class="w-2 h-2 rounded-full ${isActive ? "bg-accent" : "bg-light-outline dark:bg-dark-outline"} shrink-0"></span>
      <span class="font-mono text-mono-sm truncate">${escapeHtml(proj.project_id)}</span>
    `;
    btn.addEventListener("click", () => activateProject(proj));
    list.appendChild(btn);
  }
}

function renderHomeView() {
  const allFiles = flattenFiles(state.fileTree);
  const codeFiles = allFiles.filter(
    (f) => f.rel_path.startsWith("source/") || f.rel_path.startsWith("tests/") || f.rel_path.startsWith("experiments/")
  );
  const vizFiles = allFiles.filter((f) => f.rel_path.endsWith(".png") || f.rel_path.endsWith(".svg"));

  $("nav-paper-count").textContent = String(state.papers.length);
  $("nav-code-count").textContent = String(codeFiles.length);
  $("nav-exp-count").textContent = String(state.executions.length);
  $("nav-viz-count").textContent = String(vizFiles.length);
  $("home-paper-count-label").textContent = `${state.papers.length} open paper${state.papers.length === 1 ? "" : "s"}`;

  // Continue Reading grid
  const papersGrid = $("home-papers-grid");
  papersGrid.innerHTML = "";
  if (state.papers.length === 0) {
    papersGrid.innerHTML = `
      <div class="col-span-2 p-gutter-lg rounded-md border border-light-outline-variant dark:border-dark-outline-variant bg-light-surface-container dark:bg-dark-surface-container text-light-on-surface-variant dark:text-dark-on-surface-variant">
        No PDFs imported in this project yet. Click <strong>Import Paper</strong> to add one.
      </div>
    `;
  } else {
    state.papers.forEach((paper, idx) => {
      const card = document.createElement("button");
      card.type = "button";
      card.className =
        "text-left h-full bg-light-surface-container dark:bg-dark-surface-container border border-light-outline-variant dark:border-dark-outline-variant rounded-md p-gutter-lg flex flex-col justify-between gap-gutter-md hover:border-accent transition-colors";
      const firstSec = paper.sections && paper.sections[0] ? paper.sections[0].title : "Indexed document";
      card.innerHTML = `
        <div class="flex flex-col gap-gutter-xs w-full">
          <div class="flex items-center justify-between gap-gutter-sm">
            <span class="font-mono text-mono-sm text-light-primary dark:text-dark-primary truncate">${escapeHtml(paper.document_id)}</span>
            <span class="font-mono text-mono-sm text-light-on-surface-variant dark:text-dark-on-surface-variant tabular-nums">${paper.page_count} pp</span>
          </div>
          <h3 class="font-title text-title-md text-light-on-surface dark:text-dark-on-surface truncate">${escapeHtml(paper.title)}</h3>
          <p class="font-body text-body-sm text-light-on-surface-variant dark:text-dark-on-surface-variant truncate">${escapeHtml(firstSec)}</p>
        </div>
        <div class="w-full h-1 rounded-full bg-light-surface-container-high dark:bg-dark-surface-container-high overflow-hidden">
          <div class="w-1/3 h-full bg-accent"></div>
        </div>
      `;
      card.addEventListener("click", async () => {
        state.activePaperIndex = idx;
        await renderReaderView();
        switchScreen("reader");
      });
      papersGrid.appendChild(card);
    });
  }

  // Recent projects list
  const homeProjects = $("home-projects-list");
  homeProjects.innerHTML = "";
  for (const proj of state.projects.slice(0, 5)) {
    const row = document.createElement("button");
    row.type = "button";
    row.className = "w-full p-gutter-md flex items-center justify-between gap-gutter-sm text-left hover:bg-light-surface-container-high dark:hover:bg-dark-surface-container-high transition-colors";
    row.innerHTML = `
      <div class="flex flex-col gap-gutter-xs min-w-0">
        <span class="font-mono text-mono-sm text-light-on-surface dark:text-dark-on-surface truncate">${escapeHtml(proj.project_id)}</span>
        <span class="font-body text-body-sm text-light-on-surface-variant dark:text-dark-on-surface-variant truncate">${escapeHtml(proj.metadata.paper_title || proj.metadata.name)}</span>
      </div>
      <span class="font-mono text-mono-sm text-light-on-surface-variant dark:text-dark-on-surface-variant shrink-0">${escapeHtml(proj.metadata.created_at.slice(0, 10))}</span>
    `;
    row.addEventListener("click", () => activateProject(proj));
    homeProjects.appendChild(row);
  }

  // Recently active experiments
  const homeExecs = $("home-executions-list");
  homeExecs.innerHTML = "";
  if (state.executions.length === 0) {
    homeExecs.innerHTML = `<div class="p-gutter-md text-body-sm text-light-on-surface-variant dark:text-dark-on-surface-variant">No recorded sandbox runs yet.</div>`;
  } else {
    for (const ex of state.executions.slice(0, 4)) {
      const passed = ex.verification ? ex.verification.success : ex.exit_code === 0;
      const dot = passed ? "bg-light-success dark:bg-dark-success" : "bg-light-error dark:bg-dark-error";
      const txt = passed ? "text-light-success dark:text-dark-success" : "text-light-error dark:text-dark-error";
      const row = document.createElement("button");
      row.type = "button";
      row.className = "w-full p-gutter-md flex items-center justify-between gap-gutter-sm text-left hover:bg-light-surface-container-high dark:hover:bg-dark-surface-container-high transition-colors";
      row.innerHTML = `
        <div class="flex items-center gap-gutter-sm min-w-0">
          <span class="w-2 h-2 rounded-full ${dot} shrink-0"></span>
          <span class="font-mono text-mono-sm truncate">${escapeHtml(ex.execution_id)}</span>
        </div>
        <span class="font-mono text-mono-sm ${txt} tabular-nums shrink-0">${passed ? "Passed" : "Failed"} · ${Number(ex.duration_seconds || 0).toFixed(2)}s</span>
      `;
      row.addEventListener("click", () => switchScreen("experiments"));
      homeExecs.appendChild(row);
    }
  }

  // Workspace files summary
  const homeFiles = $("home-files-summary");
  homeFiles.innerHTML = "";
  if (codeFiles.length === 0) {
    homeFiles.innerHTML = `<div class="p-gutter-md text-body-sm text-light-on-surface-variant dark:text-dark-on-surface-variant">No source/test files yet.</div>`;
  } else {
    for (const f of codeFiles.slice(0, 5)) {
      const row = document.createElement("button");
      row.type = "button";
      row.className = "w-full p-gutter-md flex items-center justify-between gap-gutter-sm text-left hover:bg-light-surface-container-high dark:hover:bg-dark-surface-container-high transition-colors";
      row.innerHTML = `<span class="font-mono text-mono-sm truncate">${escapeHtml(f.rel_path)}</span><span class="font-mono text-mono-sm text-light-primary dark:text-dark-primary">Open →</span>`;
      row.addEventListener("click", async () => {
        await openCodeFile(f.rel_path);
        switchScreen("coding");
      });
      homeFiles.appendChild(row);
    }
  }
}

async function renderReaderView(highlightQuery = "") {
  const paper = state.papers[state.activePaperIndex];
  const outlineSections = $("outline-sections");
  outlineSections.innerHTML = "";

  if (!paper) {
    $("reader-paper-title").textContent = "No PDF loaded";
    $("reader-page-badge").textContent = "0 pp";
    $("outline-page-count").textContent = "0 pp";
    $("pdf-viewer-container").innerHTML = `<span class="text-body-md text-light-on-surface-variant dark:text-dark-on-surface-variant">Import a PDF to inspect it here.</span>`;
    $("reader-sections-wrap").innerHTML = "";
    return;
  }

  $("reader-paper-title").textContent = paper.title;
  $("reader-page-badge").textContent = `${paper.page_count} pp`;
  $("outline-page-count").textContent = `${paper.page_count} pp`;
  $("meta-paper-title").textContent = paper.title;
  $("meta-paper-authors").textContent = (paper.authors || []).join(", ") || "Authors not specified in PDF metadata";
  $("meta-paper-sha").textContent = paper.sha256 ? `sha256:${paper.sha256.slice(0, 12)}` : "";

  const needle = (highlightQuery || $("reader-search-input").value || "").trim().toLowerCase();
  const sectionsWrap = $("reader-sections-wrap");
  sectionsWrap.innerHTML = "";

  for (const sec of paper.sections || []) {
    const link = document.createElement("button");
    link.type = "button";
    link.className =
      "w-full text-left px-gutter-sm py-1 rounded font-body text-body-sm text-light-on-surface-variant dark:text-dark-on-surface-variant hover:bg-light-surface-container dark:hover:bg-dark-surface-container truncate";
    link.textContent = `${sec.title} (p.${sec.page_start})`;
    link.addEventListener("click", () => {
      setReaderMode("sections");
      const target = document.getElementById(`sec-card-${sec.section_id}`);
      if (target) target.scrollIntoView({ behavior: "smooth", block: "center" });
    });
    outlineSections.appendChild(link);

    const card = document.createElement("article");
    card.id = `sec-card-${sec.section_id}`;
    const matched = needle && (`${sec.title} ${sec.content}`).toLowerCase().includes(needle);
    card.className = `w-full max-w-2xl bg-light-surface-container-lowest dark:bg-dark-surface-container-lowest border ${
      matched ? "border-accent" : "border-light-outline-variant dark:border-dark-outline-variant"
    } rounded-sm p-gutter-xl flex flex-col gap-gutter-md`;
    card.innerHTML = `
      <div class="flex items-center justify-between border-b border-light-outline-variant dark:border-dark-outline-variant pb-gutter-sm">
        <span class="font-title text-title-md text-light-on-surface dark:text-dark-on-surface">${escapeHtml(sec.title)}</span>
        <span class="font-mono text-mono-sm text-light-on-surface-variant dark:text-dark-on-surface-variant">pp. ${sec.page_start}–${sec.page_end}</span>
      </div>
      <p class="font-body text-body-md text-light-on-surface dark:text-dark-on-surface whitespace-pre-wrap leading-relaxed">${escapeHtml(sec.content || "(No extracted text for this section)")}</p>
    `;
    sectionsWrap.appendChild(card);
  }

  // Load real PDF binary into iframe
  const allFiles = flattenFiles(state.fileTree);
  const pdfFile = allFiles.find((f) => f.rel_path.toLowerCase().endsWith(".pdf"));
  if (pdfFile && state.activeProject) {
    const b64 = await invoke("read_project_file_base64", {
      projectRoot: state.activeProject.root,
      relPath: pdfFile.rel_path,
    });
    $("pdf-viewer-container").innerHTML = `<iframe class="w-full h-full border-0" src="data:application/pdf;base64,${b64}"></iframe>`;
  }
}

function setReaderMode(mode) {
  state.readerMode = mode;
  const isPdf = mode === "pdf";
  $("pdf-iframe-wrap").classList.toggle("hidden", !isPdf);
  $("reader-sections-wrap").classList.toggle("hidden", isPdf);
  $("btn-reader-mode-pdf").className = isPdf
    ? "px-gutter-sm h-7 rounded text-label-sm border border-accent text-accent bg-light-surface-container-low dark:bg-dark-surface-container-low"
    : "px-gutter-sm h-7 rounded text-label-sm border border-light-outline-variant dark:border-dark-outline-variant text-light-on-surface-variant dark:text-dark-on-surface-variant";
  $("btn-reader-mode-sections").className = !isPdf
    ? "px-gutter-sm h-7 rounded text-label-sm border border-accent text-accent bg-light-surface-container-low dark:bg-dark-surface-container-low"
    : "px-gutter-sm h-7 rounded text-label-sm border border-light-outline-variant dark:border-dark-outline-variant text-light-on-surface-variant dark:text-dark-on-surface-variant";
}

function renderResearchView() {
  $("research-source-summary").textContent = `${state.papers.length} paper${state.papers.length === 1 ? "" : "s"} indexed`;
  const wrap = $("research-matrix-wrap");
  if (state.papers.length === 0) {
    wrap.innerHTML = `<div class="p-gutter-lg text-body-sm text-light-on-surface-variant dark:text-dark-on-surface-variant">Import at least one PDF to build the paper comparison matrix.</div>`;
  } else {
    const headers = state.papers
      .map((p) => `<th class="p-gutter-md font-title text-title-md text-light-on-surface dark:text-dark-on-surface">${escapeHtml(p.title)}</th>`)
      .join("");
    const pagesRow = state.papers
      .map((p) => `<td class="p-gutter-md font-mono text-mono-sm">${p.page_count} pages · ${(p.sections || []).length} sections</td>`)
      .join("");
    const sectionsRow = state.papers
      .map((p) => {
        const names = (p.sections || []).slice(0, 5).map((s) => s.title).join(", ") || "—";
        return `<td class="p-gutter-md">${escapeHtml(names)}</td>`;
      })
      .join("");
    wrap.innerHTML = `
      <table class="w-full text-left border-collapse">
        <thead>
          <tr class="bg-light-surface-container-low dark:bg-dark-surface-container-low border-b border-light-outline-variant dark:border-dark-outline-variant">
            <th class="p-gutter-md font-label text-label-md text-light-on-surface-variant dark:text-dark-on-surface-variant w-36">Dimension</th>
            ${headers}
          </tr>
        </thead>
        <tbody class="divide-y divide-light-outline-variant dark:divide-dark-outline-variant font-body text-body-sm">
          <tr>
            <td class="p-gutter-md font-label text-label-md text-light-on-surface-variant dark:text-dark-on-surface-variant">Scope</td>
            ${pagesRow}
          </tr>
          <tr>
            <td class="p-gutter-md font-label text-label-md text-light-on-surface-variant dark:text-dark-on-surface-variant">Key Sections</td>
            ${sectionsRow}
          </tr>
        </tbody>
      </table>
    `;
  }

  const resultsList = $("research-results-list");
  resultsList.innerHTML = "";
  if (state.searchResults.length === 0) {
    resultsList.innerHTML = `<div class="p-gutter-md rounded border border-light-outline-variant dark:border-dark-outline-variant text-body-sm text-light-on-surface-variant dark:text-dark-on-surface-variant">Run a query above to search indexed PDFs with BM25 section retrieval.</div>`;
  } else {
    for (const ref of state.searchResults) {
      const card = document.createElement("div");
      card.className = "bg-light-surface-container-lowest dark:bg-dark-surface-container-lowest border border-light-outline-variant dark:border-dark-outline-variant rounded-md p-gutter-md flex flex-col gap-gutter-xs";
      card.innerHTML = `
        <div class="flex items-center justify-between gap-gutter-sm">
          <span class="font-mono text-mono-sm text-light-primary dark:text-dark-primary">[${escapeHtml(ref.section)}, p.${ref.page_number}]</span>
          <span class="font-mono text-mono-sm text-light-on-surface-variant dark:text-dark-on-surface-variant">score ${Number(ref.score || 0).toFixed(2)}</span>
        </div>
        <p class="font-body text-body-sm text-light-on-surface dark:text-dark-on-surface">${escapeHtml(ref.excerpt)}</p>
      `;
      resultsList.appendChild(card);
    }
  }
}

function renderCodingTree() {
  const treeEl = $("coding-file-tree");
  treeEl.innerHTML = "";
  const filter = ($("sidebar-filter").value || "").trim().toLowerCase();
  const files = flattenFiles(state.fileTree);
  $("coding-file-count").textContent = String(files.length);

  function walk(nodes, depth) {
    for (const node of nodes) {
      if (node.is_dir) {
        const label = document.createElement("div");
        label.className = "font-mono text-mono-sm text-light-on-surface-variant dark:text-dark-on-surface-variant pt-gutter-xs";
        label.style.paddingLeft = `${depth * 10}px`;
        label.textContent = `${node.name}/`;
        treeEl.appendChild(label);
        walk(node.children || [], depth + 1);
      } else if (!filter || node.rel_path.toLowerCase().includes(filter)) {
        const btn = document.createElement("button");
        btn.type = "button";
        const isActive = state.activeFile === node.rel_path;
        btn.className = isActive
          ? "w-full flex items-center justify-between px-gutter-sm py-1 rounded bg-light-surface-variant dark:bg-dark-surface-variant text-light-primary dark:text-dark-primary text-left"
          : "w-full flex items-center justify-between px-gutter-sm py-1 rounded text-light-on-surface-variant dark:text-dark-on-surface-variant hover:bg-light-surface-container dark:hover:bg-dark-surface-container text-left";
        btn.style.paddingLeft = `${8 + depth * 10}px`;
        btn.innerHTML = `<span class="font-mono text-mono-sm truncate">${escapeHtml(node.name)}</span>`;
        btn.addEventListener("click", () => openCodeFile(node.rel_path));
        treeEl.appendChild(btn);
      }
    }
  }
  walk(state.fileTree, 0);
}

function setEditorMode(mode) {
  const showCode = mode === "code";
  $("code-textarea").classList.toggle("hidden", !showCode);
  $("diff-preview").classList.toggle("hidden", showCode);
  $("btn-editor-code").className = showCode
    ? "h-7 px-gutter-sm rounded text-label-sm border border-accent text-accent bg-light-surface-container-lowest dark:bg-dark-surface-container-lowest"
    : "h-7 px-gutter-sm rounded text-label-sm border border-light-outline-variant dark:border-dark-outline-variant text-light-on-surface-variant dark:text-dark-on-surface-variant";
  $("btn-editor-diff").className = !showCode
    ? "h-7 px-gutter-sm rounded text-label-sm border border-accent text-accent bg-light-surface-container-lowest dark:bg-dark-surface-container-lowest"
    : "h-7 px-gutter-sm rounded text-label-sm border border-light-outline-variant dark:border-dark-outline-variant text-light-on-surface-variant dark:text-dark-on-surface-variant";
}

function renderProposedDiff() {
  const diffEl = $("diff-preview");
  if (!state.pendingPatches || state.pendingPatches.length === 0) {
    diffEl.innerHTML = `<div class="text-light-on-surface-variant dark:text-dark-on-surface-variant">No pending proposed file patches.</div>`;
    return;
  }
  diffEl.innerHTML = state.pendingPatches
    .map((f) => {
      const lines = (f.content || "").split("\n").map((line, i) => {
        return `<div class="flex gap-gutter-md bg-light-surface-variant/50 dark:bg-dark-surface-variant/50 px-gutter-xs"><span class="w-8 text-right text-light-success dark:text-dark-success select-none tabular-nums">${i + 1}</span><span>${escapeHtml(line)}</span></div>`;
      }).join("");
      return `<div class="mb-gutter-lg border border-light-outline-variant dark:border-dark-outline-variant rounded overflow-hidden"><div class="px-gutter-md py-gutter-xs bg-light-surface-container-low dark:bg-dark-surface-container-low font-mono text-mono-sm font-semibold">${escapeHtml(f.path)}</div>${lines}</div>`;
    })
    .join("");
}

async function openCodeFile(relPath) {
  if (!state.activeProject) return;
  const lower = relPath.toLowerCase();
  if (lower.endsWith(".pdf")) {
    switchScreen("reader");
    return;
  }
  if (lower.endsWith(".png") || lower.endsWith(".svg")) {
    state.selectedVizPath = relPath;
    await renderVisualizationView();
    switchScreen("visualization");
    return;
  }
  const content = await invoke("read_project_file", {
    projectRoot: state.activeProject.root,
    relPath,
  });
  state.activeFile = relPath;
  $("coding-active-file").textContent = relPath;
  $("code-textarea").value = content;
  $("btn-save-file").disabled = false;
  setEditorMode("code");
  renderCodingTree();
  renderStatusBar();
}

function renderExperimentsView() {
  const container = $("experiments-list");
  container.innerHTML = "";
  if (state.executions.length === 0) {
    container.innerHTML = `<div class="p-gutter-lg rounded-md border border-light-outline-variant dark:border-dark-outline-variant bg-light-surface-container dark:bg-dark-surface-container text-body-md text-light-on-surface-variant dark:text-dark-on-surface-variant">No execution records found in evidence.sqlite yet.</div>`;
    return;
  }
  for (const ex of state.executions) {
    const passed = ex.verification ? ex.verification.success : ex.exit_code === 0;
    const badgeCls = passed
      ? "text-light-success dark:text-dark-success"
      : "text-light-error dark:text-dark-error";
    const summary = ex.verification ? ex.verification.summary : `exit=${ex.exit_code}`;
    const card = document.createElement("article");
    card.className = "bg-light-surface-container-lowest dark:bg-dark-surface-container-lowest border border-light-outline-variant dark:border-dark-outline-variant rounded-md p-gutter-lg flex flex-col gap-gutter-sm";
    card.innerHTML = `
      <div class="flex items-center justify-between gap-gutter-md">
        <div class="flex items-center gap-gutter-sm min-w-0">
          <span class="font-mono text-mono-sm font-semibold">${escapeHtml(ex.execution_id)}</span>
          <span class="font-mono text-mono-sm text-light-on-surface-variant dark:text-dark-on-surface-variant">${escapeHtml((ex.created_at || "").slice(0, 19))}</span>
        </div>
        <span class="font-mono text-mono-sm ${badgeCls}">${passed ? "PASSED" : "FAILED"} · ${Number(ex.duration_seconds || 0).toFixed(2)}s</span>
      </div>
      <div class="font-mono text-mono-sm text-light-on-surface-variant dark:text-dark-on-surface-variant truncate">$ ${escapeHtml((ex.command || []).join(" "))}</div>
      <div class="font-body text-body-sm text-light-on-surface dark:text-dark-on-surface">${escapeHtml(summary)}</div>
    `;
    container.appendChild(card);
  }
}

async function renderVisualizationView() {
  const allFiles = flattenFiles(state.fileTree);
  const artifacts = allFiles.filter(
    (f) => f.rel_path.endsWith(".png") || f.rel_path.endsWith(".svg")
  );
  const listEl = $("viz-artifacts-list");
  listEl.innerHTML = "";

  if (artifacts.length === 0) {
    $("viz-active-filename").textContent = "No plot or SVG artifacts yet";
    $("viz-canvas").innerHTML = `<span class="text-body-sm text-light-on-surface-variant dark:text-dark-on-surface-variant">Generated Matplotlib PNGs and SVG diagrams under outputs/ appear here.</span>`;
    listEl.innerHTML = `<span class="text-body-sm text-light-on-surface-variant dark:text-dark-on-surface-variant">No image artifacts in workspace.</span>`;
    return;
  }

  if (!state.selectedVizPath || !artifacts.some((a) => a.rel_path === state.selectedVizPath)) {
    state.selectedVizPath = artifacts[0].rel_path;
  }

  for (const item of artifacts) {
    const active = item.rel_path === state.selectedVizPath;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = active
      ? "w-full text-left p-gutter-sm rounded bg-light-surface-variant dark:bg-dark-surface-variant text-light-primary dark:text-dark-primary font-mono text-mono-sm truncate"
      : "w-full text-left p-gutter-sm rounded bg-light-surface-container-lowest dark:bg-dark-surface-container-lowest border border-light-outline-variant dark:border-dark-outline-variant font-mono text-mono-sm truncate";
    btn.textContent = item.rel_path;
    btn.addEventListener("click", () => {
      state.selectedVizPath = item.rel_path;
      renderVisualizationView();
    });
    listEl.appendChild(btn);
  }

  if (state.activeProject && state.selectedVizPath) {
    $("viz-active-filename").textContent = state.selectedVizPath;
    const b64 = await invoke("read_project_file_base64", {
      projectRoot: state.activeProject.root,
      relPath: state.selectedVizPath,
    });
    const mime = state.selectedVizPath.toLowerCase().endsWith(".svg") ? "image/svg+xml" : "image/png";
    $("viz-canvas").innerHTML = `<img src="data:${mime};base64,${b64}" alt="${escapeHtml(state.selectedVizPath)}" class="max-h-[460px] max-w-full rounded" />`;
  }
}

function renderKnowledgeView() {
  const concepts = [];
  for (const paper of state.papers) {
    for (const sec of paper.sections || []) {
      concepts.push({ paper, section: sec });
    }
  }
  $("knowledge-count").textContent = String(concepts.length);

  const listEl = $("knowledge-concepts-list");
  listEl.innerHTML = "";
  if (concepts.length === 0) {
    listEl.innerHTML = `<div class="text-body-sm text-light-on-surface-variant dark:text-dark-on-surface-variant">Import a paper to browse extracted sections and linked code.</div>`;
    $("knowledge-concept-title").textContent = "No indexed sections yet";
    $("knowledge-concept-body").textContent = "";
    $("knowledge-linked-papers").innerHTML = "";
    $("knowledge-linked-code").innerHTML = "";
    return;
  }

  if (state.selectedConceptIdx >= concepts.length) {
    state.selectedConceptIdx = 0;
  }

  concepts.forEach((entry, idx) => {
    const active = idx === state.selectedConceptIdx;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = active
      ? "w-full text-left px-gutter-sm py-1.5 rounded bg-light-surface-variant dark:bg-dark-surface-variant text-light-primary dark:text-dark-primary font-label text-label-md truncate"
      : "w-full text-left px-gutter-sm py-1.5 rounded text-light-on-surface-variant dark:text-dark-on-surface-variant hover:bg-light-surface-container dark:hover:bg-dark-surface-container font-label text-label-md truncate";
    btn.textContent = entry.section.title;
    btn.addEventListener("click", () => {
      state.selectedConceptIdx = idx;
      renderKnowledgeView();
    });
    listEl.appendChild(btn);
  });

  const current = concepts[state.selectedConceptIdx];
  $("knowledge-source-badge").textContent = `${current.paper.title} · pp. ${current.section.page_start}–${current.section.page_end}`;
  $("knowledge-concept-title").textContent = current.section.title;
  $("knowledge-concept-body").textContent = current.section.content || "(Empty section)";

  $("knowledge-linked-papers").innerHTML = state.papers
    .map(
      (p) => `<div class="p-gutter-md flex items-center justify-between gap-gutter-sm"><span class="font-body text-body-md truncate">${escapeHtml(p.title)}</span><span class="font-mono text-mono-sm text-light-primary dark:text-dark-primary shrink-0">${p.page_count} pp</span></div>`
    )
    .join("");

  const codeFiles = flattenFiles(state.fileTree).filter(
    (f) => f.rel_path.startsWith("source/") || f.rel_path.startsWith("tests/")
  );
  $("knowledge-linked-code").innerHTML =
    codeFiles.length === 0
      ? `<div class="p-gutter-md text-body-sm text-light-on-surface-variant dark:text-dark-on-surface-variant">No linked source files yet.</div>`
      : codeFiles
          .slice(0, 6)
          .map(
            (f) => `<div class="p-gutter-md flex items-center justify-between gap-gutter-sm"><span class="font-mono text-mono-sm truncate">${escapeHtml(f.rel_path)}</span><span class="font-mono text-mono-sm text-light-success dark:text-dark-success">Workspace</span></div>`
          )
          .join("");
}

function renderBottomPanel() {
  const contentEl = $("bottom-panel-content");
  const statusEl = $("bottom-status-text");

  if (state.activeBottomTab === "tests") {
    if (state.lastTurnReport) {
      const vr = state.lastTurnReport;
      statusEl.textContent = vr.passed
        ? `PASSED ${vr.passed_count || 0}/${vr.total || 0}`
        : `FAILED`;
      contentEl.textContent = vr.output || vr.error || JSON.stringify(vr, null, 2);
    } else if (state.executions.length > 0) {
      const latest = state.executions[0];
      const passed = latest.verification ? latest.verification.success : latest.exit_code === 0;
      statusEl.textContent = `${passed ? "Exit 0" : `Exit ${latest.exit_code}`} · ${Number(latest.duration_seconds || 0).toFixed(2)}s`;
      contentEl.textContent = latest.verification
        ? `${latest.verification.summary}\n\nCommand: ${(latest.command || []).join(" ")}`
        : JSON.stringify(latest, null, 2);
    } else {
      statusEl.textContent = "IDLE";
      contentEl.textContent = "No pytest verification results recorded yet.";
    }
  } else if (state.activeBottomTab === "logs") {
    contentEl.textContent = state.eventLogs.join("\n") || "No EventBus logs in this session yet.";
  } else if (state.activeBottomTab === "terminal") {
    contentEl.textContent =
      state.terminalLogs.join("\n") ||
      `$ project=${state.activeProject ? state.activeProject.project_id : "-"} (use Run Tests or AI Assistant to execute inside bwrap)`;
  } else if (state.activeBottomTab === "experiments") {
    contentEl.textContent =
      state.executions
        .map(
          (ex) =>
            `${ex.execution_id} | exit=${ex.exit_code} | ${Number(ex.duration_seconds || 0).toFixed(2)}s | ${
              ex.verification ? ex.verification.summary : ""
            }`
        )
        .join("\n") || "No recorded experiments.";
  } else if (state.activeBottomTab === "artifacts") {
    const imgs = flattenFiles(state.fileTree).filter(
      (f) => f.rel_path.endsWith(".png") || f.rel_path.endsWith(".svg") || f.rel_path.endsWith(".csv")
    );
    contentEl.textContent = imgs.map((f) => f.rel_path).join("\n") || "No artifacts found.";
  } else if (state.activeBottomTab === "activity") {
    contentEl.textContent = state.activityLogs.join("\n") || "Agent activity appears here.";
  }
}

function addMessage(role, text, citations = []) {
  const box = document.createElement("div");
  box.className =
    role === "user"
      ? "bg-light-surface-container dark:bg-dark-surface-container border border-light-outline-variant dark:border-dark-outline-variant rounded-md p-gutter-md"
      : "flex flex-col gap-gutter-sm";

  const body = document.createElement("p");
  body.className =
    "font-body text-body-md text-light-on-surface dark:text-dark-on-surface whitespace-pre-wrap leading-relaxed";
  body.textContent = text;
  box.appendChild(body);

  if (citations.length > 0) {
    const row = document.createElement("div");
    row.className = "flex flex-wrap items-center gap-gutter-xs pt-gutter-xs";
    for (const c of citations) {
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className =
        "inline-flex items-center gap-gutter-xs px-gutter-sm py-gutter-xs rounded-sm bg-light-surface-variant dark:bg-dark-surface-variant text-light-primary dark:text-dark-primary border border-light-outline-variant dark:border-dark-outline-variant hover:border-accent transition-colors font-mono text-mono-sm";
      chip.textContent = `[${c.section}, p.${c.page_number}]`;
      chip.addEventListener("click", async () => {
        setReaderMode("sections");
        await renderReaderView(c.section);
        switchScreen("reader");
      });
      row.appendChild(chip);
    }
    box.appendChild(row);
  }

  const chat = $("chat-messages");
  chat.appendChild(box);
  chat.scrollTop = chat.scrollHeight;
}

function handleTurnResult(turn) {
  state.activeThreadId = turn.thread_id;

  if (turn.answer) {
    addMessage("assistant", turn.answer, turn.citations || []);
  }

  if (turn.status === "awaiting_approval" || turn.status === "awaiting_answer") {
    state.pendingInterrupt = turn;
    const isApproval = turn.status === "awaiting_approval";
    const payload = turn.interrupt_payload || {};
    state.pendingPatches = isApproval && Array.isArray(payload.proposed_files) ? payload.proposed_files : [];

    $("interrupt-card").classList.remove("hidden");
    $("interrupt-title").textContent = isApproval ? "Approval Required" : "Comprehension Check";
    $("interrupt-details").textContent = isApproval
      ? (payload.proposed_files || []).map((f) => f.path).join(", ") || JSON.stringify(payload, null, 2)
      : payload.question || JSON.stringify(payload, null, 2);

    $("btn-approve").classList.toggle("hidden", !isApproval);
    $("btn-reject").classList.toggle("hidden", !isApproval);
    $("interrupt-answer-input").classList.toggle("hidden", isApproval);
    $("btn-submit-answer").classList.toggle("hidden", isApproval);

    if (isApproval) {
      $("coding-approval-banner").classList.remove("hidden");
      $("coding-approval-summary").textContent = `Proposed patches for ${state.pendingPatches.map((f) => f.path).join(", ")}`;
      renderProposedDiff();
      setEditorMode("diff");
      switchScreen("coding");
    }
    setAgentStatus("Awaiting Approval", "warn");
  } else {
    state.pendingInterrupt = null;
    state.pendingPatches = [];
    $("interrupt-card").classList.add("hidden");
    $("coding-approval-banner").classList.add("hidden");

    if (turn.verification_report) {
      state.lastTurnReport = turn.verification_report;
      state.terminalLogs.push(turn.verification_report.output || "");
      switchBottomTab("tests");
    }
    if (turn.error) {
      setAgentStatus("Error", "error");
    } else {
      setAgentStatus("Ready", "success");
    }
    refreshProjectData();
  }
}

async function refreshProjectData() {
  if (!state.activeProject) return;
  const [tree, papers, executions] = await Promise.all([
    invoke("list_project_files", { projectRoot: state.activeProject.root }),
    invoke("list_papers", { projectId: state.activeProject.project_id }),
    invoke("list_executions", { projectId: state.activeProject.project_id, limit: 30 }),
  ]);

  state.fileTree = tree;
  state.papers = papers;
  state.executions = executions;

  renderSidebarProjects();
  renderHomeView();
  await renderReaderView();
  renderResearchView();
  renderCodingTree();
  renderExperimentsView();
  await renderVisualizationView();
  renderKnowledgeView();
  renderBottomPanel();
  renderStatusBar();
}

async function activateProject(project) {
  state.activeProject = project;
  state.activeFile = null;
  state.activeThreadId = null;
  state.pendingInterrupt = null;
  state.pendingPatches = [];
  state.lastTurnReport = null;
  state.searchResults = [];
  state.activePaperIndex = 0;
  $("chat-messages").innerHTML = "";
  $("interrupt-card").classList.add("hidden");
  $("coding-approval-banner").classList.add("hidden");
  $("code-textarea").value = "";
  $("coding-active-file").textContent = "No file selected";
  $("btn-save-file").disabled = true;
  await refreshProjectData();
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
  const target = projects.find((p) => p.project_id === preferredId) || projects[0];
  await activateProject(target);
}

async function submitPrompt(text) {
  if (!state.activeProject || !text.trim() || state.busy) return;
  state.busy = true;
  $("btn-send").disabled = true;
  setAgentStatus("Running...", "warn");
  addMessage("user", text);

  try {
    const turn = await invoke("start_task", {
      projectId: state.activeProject.project_id,
      userInput: text,
      threadId: state.activeThreadId,
    });
    handleTurnResult(turn);
  } catch (err) {
    setAgentStatus("Error", "error");
    addMessage("assistant", `Engine error: ${err}`);
  } finally {
    state.busy = false;
    $("btn-send").disabled = false;
  }
}

async function resumeInterrupt(resumeValue) {
  if (!state.activeProject || !state.activeThreadId || state.busy) return;
  state.busy = true;
  setAgentStatus("Resuming...", "warn");

  try {
    const turn = await invoke("resume_task", {
      projectId: state.activeProject.project_id,
      threadId: state.activeThreadId,
      resumeValue,
    });
    handleTurnResult(turn);
  } catch (err) {
    setAgentStatus("Error", "error");
    addMessage("assistant", `Resume error: ${err}`);
  } finally {
    state.busy = false;
  }
}

function escapeHtml(text) {
  return String(text ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function bindToggle(btnId, targetId) {
  const btn = $(btnId);
  const target = $(targetId);
  if (!btn || !target) return;
  btn.addEventListener("click", () => {
    const hidden = target.classList.toggle("hidden");
    btn.setAttribute("aria-expanded", String(!hidden));
  });
}

function openModal(id) {
  $(id).classList.remove("hidden");
}

function closeModal(id) {
  $(id).classList.add("hidden");
}

async function bootstrap() {
  await listen("athena://event", (msg) => {
    const ev = msg.payload;
    const line = `[${ev.agent_name}] ${ev.event_type}`;
    state.eventLogs.push(line);
    appendActivity(line);
    if (ev.event_type === "artifact_created" && ev.payload && ev.payload.path) {
      state.selectedVizPath = ev.payload.path;
      refreshProjectData().catch(() => {});
    }
  });

  const status = await invoke("get_engine_status");
  state.engineStatus = status;
  $("status-model").textContent = `Model: ${status.model_name || "default"}`;
  $("settings-details").textContent = JSON.stringify(status, null, 2);
  setAgentStatus("Ready", "success");

  switchScreen("home");
  switchBottomTab("tests");
  await loadProjects();
}

// Event wiring
document.querySelectorAll(".ws-tab, .sidebar-nav-btn").forEach((el) => {
  el.addEventListener("click", () => {
    const target = el.getAttribute("data-screen");
    if (target) switchScreen(target);
  });
});

document.querySelectorAll(".bottom-tab").forEach((el) => {
  el.addEventListener("click", () => {
    const tab = el.getAttribute("data-bottom-tab");
    if (tab) switchBottomTab(tab);
  });
});

document.querySelectorAll("[data-close-modal]").forEach((btn) => {
  btn.addEventListener("click", () => closeModal(btn.getAttribute("data-close-modal")));
});

bindToggle("toggle-sidebar-btn", "left-sidebar");
bindToggle("toggle-bottom-btn", "bottom-panel");
bindToggle("toggle-assistant-btn", "right-assistant");
bindToggle("toggle-outline-btn", "outline-panel");
bindToggle("toggle-info-btn", "paper-info-card");

$("btn-theme-toggle").addEventListener("click", () => {
  const isDark = document.documentElement.classList.toggle("dark");
  $("theme-icon").textContent = isDark ? "light_mode" : "dark_mode";
});

$("btn-quick-open").addEventListener("click", () => $("sidebar-filter").focus());
$("sidebar-filter").addEventListener("input", () => {
  renderSidebarProjects();
  renderCodingTree();
});

$("btn-reader-mode-pdf").addEventListener("click", () => setReaderMode("pdf"));
$("btn-reader-mode-sections").addEventListener("click", () => setReaderMode("sections"));
$("reader-search-input").addEventListener("input", (e) => {
  setReaderMode("sections");
  renderReaderView(e.target.value);
});

$("research-search-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!state.activeProject) return;
  const query = $("research-query-input").value.trim();
  if (!query) return;
  state.searchResults = await invoke("search_papers", {
    projectId: state.activeProject.project_id,
    query,
    topK: 6,
  });
  renderResearchView();
});

$("btn-editor-code").addEventListener("click", () => setEditorMode("code"));
$("btn-editor-diff").addEventListener("click", () => {
  renderProposedDiff();
  setEditorMode("diff");
});
$("btn-save-file").addEventListener("click", async () => {
  if (!state.activeProject || !state.activeFile) return;
  await invoke("write_project_file", {
    projectRoot: state.activeProject.root,
    relPath: state.activeFile,
    content: $("code-textarea").value,
  });
  appendActivity(`Saved ${state.activeFile}`);
});
$("btn-run-tests").addEventListener("click", () => {
  submitPrompt("Run pytest verification on the current workspace and report results.");
});

$("btn-refresh-experiments").addEventListener("click", () => refreshProjectData());

$("prompt-form").addEventListener("submit", (e) => {
  e.preventDefault();
  const text = $("prompt-input").value.trim();
  if (!text) return;
  $("prompt-input").value = "";
  submitPrompt(text);
});

$("prompt-input").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    $("prompt-form").requestSubmit();
  }
});

$("btn-new-thread").addEventListener("click", () => {
  state.activeThreadId = null;
  $("chat-messages").innerHTML = "";
  $("interrupt-card").classList.add("hidden");
  $("coding-approval-banner").classList.add("hidden");
});

$("btn-approve").addEventListener("click", () => resumeInterrupt({ approved: true }));
$("btn-reject").addEventListener("click", () => resumeInterrupt({ approved: false }));
$("btn-banner-approve").addEventListener("click", () => resumeInterrupt({ approved: true }));
$("btn-banner-reject").addEventListener("click", () => resumeInterrupt({ approved: false }));
$("btn-submit-answer").addEventListener("click", () => {
  const answer = $("interrupt-answer-input").value.trim();
  if (!answer) return;
  $("interrupt-answer-input").value = "";
  resumeInterrupt({ answer });
});

$("btn-new-project-sidebar").addEventListener("click", () => openModal("modal-new-project"));
$("btn-new-project-home").addEventListener("click", () => openModal("modal-new-project"));
$("btn-import-paper-home").addEventListener("click", () => openModal("modal-import-paper"));
$("btn-import-paper-research").addEventListener("click", () => openModal("modal-import-paper"));
$("btn-attach-paper").addEventListener("click", () => openModal("modal-import-paper"));
$("btn-open-settings").addEventListener("click", () => openModal("modal-settings"));

$("form-new-project").addEventListener("submit", async (e) => {
  e.preventDefault();
  const id = $("input-new-project-id").value.trim();
  const name = $("input-new-project-name").value.trim();
  if (!id) return;
  const created = await invoke("create_project", {
    projectId: id,
    name: name || id,
    paperTitle: null,
  });
  $("input-new-project-id").value = "";
  $("input-new-project-name").value = "";
  closeModal("modal-new-project");
  await loadProjects(created.project_id);
});

$("form-import-paper").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!state.activeProject) return;
  const fileInput = $("input-pdf-file");
  const pathInput = $("input-pdf-path").value.trim();
  let pdfPath = pathInput;

  if (fileInput.files && fileInput.files.length > 0) {
    const file = fileInput.files[0];
    const buf = await file.arrayBuffer();
    const bytes = new Uint8Array(buf);
    let binary = "";
    for (let i = 0; i < bytes.length; i += 0x8000) {
      binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
    }
    const b64 = btoa(binary);
    pdfPath = await invoke("save_uploaded_paper", {
      projectRoot: state.activeProject.root,
      filename: file.name,
      contentBase64: b64,
    });
  }

  if (!pdfPath) return;
  const paper = await invoke("ingest_paper", {
    projectId: state.activeProject.project_id,
    pdfPath,
  });
  $("input-pdf-file").value = "";
  $("input-pdf-path").value = "";
  closeModal("modal-import-paper");
  appendActivity(`Ingested ${paper.title} (${paper.page_count} pp)`);
  await refreshProjectData();
});

window.addEventListener("keydown", (e) => {
  if (!(e.ctrlKey || e.metaKey)) return;
  const key = e.key.toLowerCase();
  if (key === "k") {
    e.preventDefault();
    $("sidebar-filter").focus();
  } else if (key === "b") {
    e.preventDefault();
    $("toggle-sidebar-btn").click();
  } else if (key === "j") {
    e.preventDefault();
    $("toggle-bottom-btn").click();
  } else if (key === "l") {
    e.preventDefault();
    $("toggle-assistant-btn").click();
  }
});

bootstrap().catch((err) => {
  setAgentStatus("Disconnected", "error");
  appendActivity(`Bootstrap failed: ${err}`);
});
