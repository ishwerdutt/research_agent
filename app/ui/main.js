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
  kgViewMode: "paper",
  kgNodes: [],
  kgEdges: [],
  kgSelectedNode: null,
  kgExplanation: null,
  kgEntityFilters: [],
  kgHighlightedPathIds: [],
  kgHasMore: false,
  kgNextCursor: null,
  kgPendingMerges: [],
  kgShowMentions: false,
  kgLayoutName: "cose",
  kgCy: null,
  kgResizeObserver: null,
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
  if (screen === "knowledge") {
    renderKnowledgeView().catch(() => {});
  }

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
    const container = $("pdf-viewer-container");
    const iframe = document.createElement("iframe");
    iframe.className = "w-full h-full border-0";
    iframe.setAttribute("sandbox", "");
    iframe.src = `data:application/pdf;base64,${b64}`;
    container.replaceChildren(iframe);
  }

  // Render clickable KG concepts & citations for the active paper
  const kgStrip = $("reader-kg-concepts");
  if (kgStrip) {
    kgStrip.innerHTML = "";
    try {
      const hlRes = await invoke("kg_paper_highlights", { documentId: paper.document_id });
      const items = hlRes.highlights || [];
      if (items.length === 0) {
        kgStrip.innerHTML = `<span class="font-body text-body-sm text-light-on-surface-variant dark:text-dark-on-surface-variant">No KG entities extracted yet — open Knowledge tab and click Build KG.</span>`;
      } else {
        for (const hl of items.slice(0, 24)) {
          const btn = document.createElement("button");
          btn.type = "button";
          const isCit = hl.relationship_type === "CITES";
          btn.className = isCit
            ? "px-2 py-0.5 rounded-full text-label-sm border border-amber-500/50 bg-amber-500/10 text-amber-300 shrink-0"
            : "px-2 py-0.5 rounded-full text-label-sm border border-blue-500/40 bg-blue-500/10 text-blue-300 shrink-0";
          btn.title = hl.supporting_evidence || "";
          btn.textContent = `${hl.citation_marker ? hl.citation_marker + " " : ""}${hl.entity_name} (p.${hl.page_number})`;
          btn.addEventListener("click", async () => {
            switchScreen("knowledge");
            await selectKgNode(hl.entity_id);
          });
          kgStrip.appendChild(btn);
        }
      }
    } catch {
      kgStrip.innerHTML = "";
    }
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
      .map((p) => `<td class="p-gutter-md font-mono text-mono-sm">${Number(p.page_count) || 0} pages · ${(p.sections || []).length} sections</td>`)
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
    const img = document.createElement("img");
    img.src = `data:${mime};base64,${b64}`;
    img.alt = state.selectedVizPath;
    img.className = "max-h-[460px] max-w-full rounded";
    const vizCanvas = $("viz-canvas");
    vizCanvas.replaceChildren(img);
  }
}

const KG_ENTITY_TYPES = [
  "Paper",
  "Concept",
  "Method",
  "Algorithm",
  "Researcher",
  "Dataset",
  "Institution",
  "Technology",
  "Benchmark",
];

const KG_NODE_COLORS = {
  Paper: "#d97706",
  Concept: "#2563eb",
  Method: "#059669",
  Algorithm: "#7c3aed",
  Researcher: "#db2777",
  Dataset: "#0891b2",
  Institution: "#64748b",
  Technology: "#4f46e5",
  Benchmark: "#ca8a04",
};

function buildKgCyStyle() {
  const isDark = document.documentElement.classList.contains("dark");
  const labelColor = isDark ? "#E2E2E9" : "#1A1C1B";
  const labelBg = isDark ? "rgba(17, 19, 24, 0.85)" : "rgba(250, 249, 247, 0.88)";
  const edgeColor = isDark ? "#4B5563" : "#9CA3AF";
  const edgeLabelColor = isDark ? "#CBD5E1" : "#374151";

  return [
    {
      selector: "node",
      style: {
        label: "data(label)",
        "background-color": "data(color)",
        color: labelColor,
        "text-background-color": labelBg,
        "text-background-opacity": 0.9,
        "text-background-padding": "2px",
        "text-background-shape": "roundrectangle",
        "font-size": "11px",
        "font-weight": 500,
        "text-wrap": "wrap",
        "text-max-width": "115px",
        "text-valign": "bottom",
        "text-margin-y": 6,
        width: 30,
        height: 30,
        "border-width": 2,
        "border-color": isDark ? "#111318" : "#FFFFFF",
      },
    },
    {
      selector: "node[type = 'Paper']",
      style: {
        shape: "round-rectangle",
        width: 42,
        height: 32,
        "font-weight": 600,
      },
    },
    {
      selector: "edge",
      style: {
        label: "",
        width: 2,
        "line-color": edgeColor,
        "target-arrow-color": edgeColor,
        "target-arrow-shape": "triangle",
        "arrow-scale": 0.9,
        "curve-style": "bezier",
        "font-size": "9px",
        color: edgeLabelColor,
        "text-background-color": labelBg,
        "text-background-opacity": 0.92,
        "text-background-padding": "2px",
        "text-rotation": "autorotate",
      },
    },
    {
      selector: "edge[rel = 'MENTIONS']",
      style: {
        "line-style": "dotted",
        width: 1.2,
        opacity: 0.55,
      },
    },
    {
      selector: "edge[rel = 'CITES']",
      style: {
        "line-style": "dashed",
        "line-color": "#D97707",
        "target-arrow-color": "#D97707",
      },
    },
    {
      selector: "node.dimmed, edge.dimmed",
      style: {
        opacity: 0.18,
      },
    },
    {
      selector: "edge.focused-edge",
      style: {
        label: "data(label)",
        width: 2.5,
        "line-color": "#D97707",
        "target-arrow-color": "#D97707",
        opacity: 1,
      },
    },
    {
      selector: "node.selected",
      style: {
        "border-width": 3.5,
        "border-color": "#D97707",
        width: 38,
        height: 38,
        opacity: 1,
      },
    },
    {
      selector: "node.path-hit, edge.path-hit",
      style: {
        "line-color": "#F59E0B",
        "target-arrow-color": "#F59E0B",
        "border-width": 3.5,
        "border-color": "#F59E0B",
        label: "data(label)",
        opacity: 1,
      },
    },
  ];
}

function getKgLayoutConfig() {
  if (state.kgLayoutName === "breadthfirst") {
    return { name: "breadthfirst", directed: true, padding: 36, spacingFactor: 1.35, animate: false };
  }
  if (state.kgLayoutName === "concentric") {
    return { name: "concentric", padding: 36, minNodeSpacing: 45, animate: false };
  }
  return {
    name: "cose",
    animate: false,
    padding: 40,
    nodeRepulsion: 9500,
    idealEdgeLength: 135,
    nodeOverlap: 24,
    gravity: 0.25,
  };
}

function initKgCytoscape() {
  const container = $("kg-cy-canvas");
  if (!container || !window.cytoscape) return;
  if (container.offsetWidth === 0 || container.offsetHeight === 0) return;

  if (!state.kgCy) {
    state.kgCy = window.cytoscape({
      container,
      elements: [],
      minZoom: 0.2,
      maxZoom: 3.0,
      wheelSensitivity: 0.25,
      style: buildKgCyStyle(),
    });

    state.kgCy.on("tap", "node", (ev) => {
      selectKgNode(ev.target.id()).catch(() => {});
    });
    state.kgCy.on("dbltap", "node", (ev) => {
      expandKgNode(ev.target.id()).catch(() => {});
    });
    state.kgCy.on("tap", (ev) => {
      if (ev.target === state.kgCy) {
        state.kgSelectedNode = null;
        state.kgExplanation = null;
        state.kgHighlightedPathIds = [];
        applyKgFocusClasses();
        renderKgExplorer();
      }
    });
    state.kgCy.on("mouseover", "node", (ev) => {
      if (!state.kgSelectedNode) {
        ev.target.connectedEdges().addClass("focused-edge");
      }
    });
    state.kgCy.on("mouseout", "node", () => {
      if (!state.kgSelectedNode) {
        state.kgCy.edges().removeClass("focused-edge");
      }
    });

    if (typeof ResizeObserver !== "undefined" && !state.kgResizeObserver) {
      state.kgResizeObserver = new ResizeObserver(() => {
        if (state.kgCy && container.offsetWidth > 0 && container.offsetHeight > 0) {
          state.kgCy.resize();
        }
      });
      state.kgResizeObserver.observe(container);
    }
  }
}

function applyKgFocusClasses() {
  const cy = state.kgCy;
  if (!cy) return;
  cy.elements().removeClass("selected path-hit dimmed focused-edge");
  if (state.kgSelectedNode) {
    const sel = cy.getElementById(state.kgSelectedNode.id);
    if (sel.length > 0) {
      const neighborhood = sel.closedNeighborhood();
      cy.elements().difference(neighborhood).addClass("dimmed");
      sel.addClass("selected");
      sel.connectedEdges().addClass("focused-edge");
    }
  }
  for (const pid of state.kgHighlightedPathIds) {
    cy.getElementById(pid).removeClass("dimmed").addClass("path-hit");
  }
  $("btn-kg-expand")?.classList.toggle("hidden", !state.kgSelectedNode);
  $("btn-kg-collapse")?.classList.toggle("hidden", !state.kgSelectedNode);
  $("btn-kg-clear-selection")?.classList.toggle("hidden", !state.kgSelectedNode);
}

function renderKgFilters() {
  const wrap = $("kg-entity-filters");
  if (!wrap) return;
  wrap.innerHTML = "";
  for (const et of KG_ENTITY_TYPES) {
    const active = state.kgEntityFilters.includes(et);
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = active
      ? "inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full text-label-sm border border-accent bg-accent/20 text-light-on-surface dark:text-dark-on-surface"
      : "inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full text-label-sm border border-light-outline-variant dark:border-dark-outline-variant text-light-on-surface-variant dark:text-dark-on-surface-variant";
    btn.innerHTML = `<span class="w-2 h-2 rounded-full" style="background:${escapeHtml(KG_NODE_COLORS[et] || "#64748b")}"></span>${escapeHtml(et)}`;
    btn.addEventListener("click", async () => {
      state.kgEntityFilters = active
        ? state.kgEntityFilters.filter((x) => x !== et)
        : [...state.kgEntityFilters, et];
      await loadKgNeighborhood();
    });
    wrap.appendChild(btn);
  }
}

function renderKgCanvas() {
  const viewEl = $("view-knowledge");
  const isVisible = viewEl && !viewEl.classList.contains("hidden");
  const hasSemanticEdges = state.kgEdges.some((e) => e.relationship_type !== "MENTIONS");
  const visibleEdges = state.kgEdges.filter(
    (e) => state.kgShowMentions || !hasSemanticEdges || e.relationship_type !== "MENTIONS"
  );

  // Keep only nodes participating in visible edges (or all nodes if no edges / selected)
  const connectedIds = new Set();
  for (const e of visibleEdges) {
    connectedIds.add(e.source_id);
    connectedIds.add(e.target_id);
  }
  if (state.kgSelectedNode) connectedIds.add(state.kgSelectedNode.id);
  const visibleNodes =
    visibleEdges.length > 0
      ? state.kgNodes.filter((n) => connectedIds.has(n.id))
      : state.kgNodes;

  const statsEl = $("kg-graph-stats");
  if (statsEl) {
    statsEl.textContent = `${visibleNodes.length} nodes · ${visibleEdges.length} edges`;
  }

  const emptyEl = $("kg-empty-overlay");
  if (emptyEl) emptyEl.classList.toggle("hidden", visibleNodes.length > 0);
  $("btn-kg-load-more")?.classList.toggle("hidden", !state.kgHasMore);

  if (!isVisible) return;

  requestAnimationFrame(() => {
    initKgCytoscape();
    const cy = state.kgCy;
    if (!cy) return;

    const nodeIds = new Set(visibleNodes.map((n) => n.id));
    const elements = [
      ...visibleNodes.map((n) => ({
        group: "nodes",
        data: {
          id: n.id,
          label: n.canonical_name,
          type: n.entity_type,
          color: KG_NODE_COLORS[n.entity_type] || "#64748b",
        },
      })),
      ...visibleEdges
        .filter((e) => nodeIds.has(e.source_id) && nodeIds.has(e.target_id))
        .map((e) => ({
          group: "edges",
          data: {
            id: e.id,
            source: e.source_id,
            target: e.target_id,
            label: e.relationship_type,
            rel: e.relationship_type,
          },
        })),
    ];

    cy.style(buildKgCyStyle());
    cy.elements().remove();
    cy.add(elements);
    cy.resize();
    if (elements.length > 0) {
      cy.layout(getKgLayoutConfig()).run();
      cy.fit(undefined, 36);
    }
    applyKgFocusClasses();
  });
}

function renderKgExplorer() {
  const node = state.kgSelectedNode;
  const expl = state.kgExplanation;
  const dirBox = $("kg-directory-box");
  const factsSec = $("kg-facts-section");
  const passSec = $("kg-passages-section");

  if (!node) {
    $("kg-node-type-badge").textContent = "Explorer";
    $("kg-node-id-badge").textContent = "";
    $("kg-node-title").textContent = "Browse Graph Entities";
    $("kg-node-aliases").classList.add("hidden");
    $("kg-node-desc").textContent =
      state.kgNodes.length === 0
        ? "No entities loaded yet. Click Build KG for Paper above."
        : "Click any node on the canvas or pick an entity below to inspect relationships, evidence, and passages.";
    $("kg-paper-stub-box").classList.add("hidden");
    $("kg-actions-box").classList.add("hidden");
    $("kg-uncertainty-box").classList.add("hidden");
    $("kg-synthesis-box").classList.add("hidden");
    factsSec?.classList.add("hidden");
    passSec?.classList.add("hidden");

    if (dirBox) {
      dirBox.classList.remove("hidden");
      dirBox.innerHTML = "";
      for (const item of state.kgNodes.slice(0, 40)) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className =
          "w-full text-left px-2.5 py-1.5 rounded bg-light-surface-container-lowest dark:bg-dark-surface-container border border-light-outline-variant dark:border-dark-outline-variant hover:border-accent flex items-center justify-between gap-2 text-body-sm";
        btn.innerHTML = `
          <span class="flex items-center gap-2 min-w-0">
            <span class="w-2.5 h-2.5 rounded-full shrink-0" style="background:${KG_NODE_COLORS[item.entity_type] || "#64748b"}"></span>
            <span class="truncate font-medium">${escapeHtml(item.canonical_name)}</span>
          </span>
          <span class="font-mono text-mono-sm text-light-on-surface-variant dark:text-dark-on-surface-variant shrink-0">${escapeHtml(item.entity_type)}</span>
        `;
        btn.addEventListener("click", () => selectKgNode(item.id).catch(() => {}));
        dirBox.appendChild(btn);
      }
    }
    return;
  }

  dirBox?.classList.add("hidden");
  factsSec?.classList.remove("hidden");
  passSec?.classList.remove("hidden");

  $("kg-node-type-badge").textContent = node.entity_type;
  $("kg-node-id-badge").textContent = node.id;
  $("kg-node-title").textContent = node.title || node.canonical_name;
  if (node.aliases && node.aliases.length > 0) {
    $("kg-node-aliases").classList.remove("hidden");
    $("kg-node-aliases").textContent = `Aliases: ${node.aliases.join(", ")}`;
  } else {
    $("kg-node-aliases").classList.add("hidden");
  }
  $("kg-node-desc").textContent = node.abstract || node.description || "";
  $("kg-actions-box").classList.remove("hidden");

  if (node.entity_type === "Paper" && !node.ingested) {
    $("kg-paper-stub-box").classList.remove("hidden");
    $("kg-paper-stub-meta").textContent = `Unindexed cited paper${node.doi ? ` (DOI: ${node.doi})` : ""}. Import its PDF to analyze full text.`;
  } else {
    $("kg-paper-stub-box").classList.add("hidden");
  }

  const uncBox = $("kg-uncertainty-box");
  const notes = (expl && expl.uncertainty_notes) || [];
  if (notes.length > 0) {
    uncBox.classList.remove("hidden");
    uncBox.innerHTML = `<strong>Coverage &amp; Uncertainty:</strong><ul class="list-disc pl-4">${notes.map((n) => `<li>${escapeHtml(n)}</li>`).join("")}</ul>`;
  } else {
    uncBox.classList.add("hidden");
  }

  const synBox = $("kg-synthesis-box");
  if (expl && expl.generated_explanation) {
    synBox.classList.remove("hidden");
    synBox.innerHTML = `<strong class="text-accent">AI Synthesis (Grounded):</strong><p class="whitespace-pre-wrap">${escapeHtml(expl.generated_explanation)}</p>`;
  } else {
    synBox.classList.add("hidden");
  }

  const factsEl = $("kg-facts-list");
  factsEl.innerHTML = "";
  const facts = (expl && expl.extracted_facts) || [];
  if (facts.length === 0) {
    factsEl.innerHTML = `<p class="text-body-sm text-light-on-surface-variant dark:text-dark-on-surface-variant">No verified relationships in current scope.</p>`;
  } else {
    for (const f of facts) {
      const card = document.createElement("div");
      card.className = "p-2.5 rounded bg-light-surface-container-lowest dark:bg-dark-surface-container border border-light-outline-variant dark:border-dark-outline-variant text-body-sm flex flex-col gap-1.5";
      const header = document.createElement("div");
      header.className = "flex items-center flex-wrap gap-1 font-medium";

      const srcBtn = document.createElement("button");
      srcBtn.type = "button";
      srcBtn.className = "text-accent hover:underline text-left";
      srcBtn.textContent = f.source_name;
      srcBtn.addEventListener("click", () => selectKgNode(f.source_id).catch(() => {}));

      const relSpan = document.createElement("span");
      relSpan.className = "px-1.5 py-0.5 rounded bg-light-surface-container dark:bg-dark-surface-container-high font-mono text-mono-sm";
      relSpan.textContent = f.relationship_type;

      const dstBtn = document.createElement("button");
      dstBtn.type = "button";
      dstBtn.className = "text-accent hover:underline text-left";
      dstBtn.textContent = f.target_name;
      dstBtn.addEventListener("click", () => selectKgNode(f.target_id).catch(() => {}));

      header.append(srcBtn, relSpan, dstBtn);

      const quoteEl = document.createElement("div");
      quoteEl.className = "italic text-light-on-surface-variant dark:text-dark-on-surface-variant";
      quoteEl.textContent = `"${f.supporting_evidence}"`;

      const metaRow = document.createElement("div");
      metaRow.className = "flex items-center justify-between font-mono text-mono-sm text-light-on-surface-variant dark:text-dark-on-surface-variant";
      metaRow.innerHTML = `<span>${escapeHtml(f.section || "")} · p.${escapeHtml(f.page_number ?? "?")}</span><span>${Math.round((Number(f.confidence) || 0) * 100)}% ${f.is_inferred ? "(inferred)" : "(explicit)"}</span>`;

      const jumpBtn = document.createElement("button");
      jumpBtn.type = "button";
      jumpBtn.className = "self-start font-mono text-mono-sm text-accent underline";
      jumpBtn.textContent = "Open in Paper Reader";
      jumpBtn.addEventListener("click", () => {
        switchScreen("reader");
        setReaderMode("sections");
      });

      card.append(header, quoteEl, metaRow, jumpBtn);
      factsEl.appendChild(card);
    }
  }

  const passEl = $("kg-passages-list");
  passEl.innerHTML = "";
  const passages = (expl && expl.passages) || [];
  for (const p of passages) {
    const card = document.createElement("div");
    card.className = "p-2.5 rounded bg-light-surface-container-lowest dark:bg-dark-surface-container border border-light-outline-variant dark:border-dark-outline-variant text-body-sm flex flex-col gap-1";
    card.innerHTML = `
      <div class="font-mono text-mono-sm text-light-on-surface-variant dark:text-dark-on-surface-variant">${escapeHtml(p.paper_title || p.document_id)} · p.${escapeHtml(p.page_number)} (${escapeHtml(p.section)})</div>
      <div class="text-light-on-surface dark:text-dark-on-surface">${escapeHtml(p.excerpt)}</div>
    `;
    passEl.appendChild(card);
  }
}

async function loadKgNeighborhood(cursor = null, append = false) {
  const activePaper = state.papers[state.activePaperIndex];
  const paperId = state.kgViewMode === "paper" && activePaper ? activePaper.document_id : null;
  const res = await invoke("kg_neighborhood", {
    params: {
      paper_id: paperId,
      limit: 50,
      cursor,
      entity_types: state.kgEntityFilters,
    },
  });
  if (append) {
    const nm = new Map(state.kgNodes.map((n) => [n.id, n]));
    for (const n of res.nodes || []) nm.set(n.id, n);
    const em = new Map(state.kgEdges.map((e) => [e.id, e]));
    for (const e of res.edges || []) em.set(e.id, e);
    state.kgNodes = [...nm.values()];
    state.kgEdges = [...em.values()];
  } else {
    state.kgNodes = res.nodes || [];
    state.kgEdges = res.edges || [];
  }
  state.kgHasMore = Boolean(res.has_more);
  state.kgNextCursor = res.next_cursor || null;

  const mergesRes = await invoke("kg_list_merges");
  state.kgPendingMerges = mergesRes.merges || [];
  $("kg-merge-count").textContent = String(state.kgPendingMerges.length);
  renderKgCanvas();
  renderKgExplorer();
}

async function selectKgNode(entityId, synthesize = false, question = null) {
  state.kgHighlightedPathIds = [];
  const activePaper = state.papers[state.activePaperIndex];
  const paperId = state.kgViewMode === "paper" && activePaper ? activePaper.document_id : null;
  const res = await invoke("kg_explain_entity", {
    entityId,
    question,
    paperId,
    synthesize,
  });
  state.kgSelectedNode = res.entity;
  state.kgExplanation = res.explanation;
  if (res.entity && !state.kgNodes.some((n) => n.id === res.entity.id)) {
    state.kgNodes = [...state.kgNodes, res.entity];
  }
  renderKgCanvas();
  renderKgExplorer();
}

async function expandKgNode(nodeId) {
  const activePaper = state.papers[state.activePaperIndex];
  const paperId = state.kgViewMode === "paper" && activePaper ? activePaper.document_id : null;
  const res = await invoke("kg_expand_node", {
    params: {
      node_id: nodeId,
      exclude_ids: state.kgNodes.map((n) => n.id),
      paper_id: paperId,
      entity_types: state.kgEntityFilters,
      limit: 30,
    },
  });
  const nm = new Map(state.kgNodes.map((n) => [n.id, n]));
  for (const n of res.nodes || []) nm.set(n.id, n);
  const em = new Map(state.kgEdges.map((e) => [e.id, e]));
  for (const e of res.edges || []) em.set(e.id, e);
  state.kgNodes = [...nm.values()];
  state.kgEdges = [...em.values()];
  renderKgCanvas();
}

function collapseKgNode(nodeId) {
  const deg = new Map();
  for (const e of state.kgEdges) {
    deg.set(e.source_id, (deg.get(e.source_id) || 0) + 1);
    deg.set(e.target_id, (deg.get(e.target_id) || 0) + 1);
  }
  const toRemove = new Set();
  for (const e of state.kgEdges) {
    if (e.source_id === nodeId && (deg.get(e.target_id) || 0) <= 1) toRemove.add(e.target_id);
    else if (e.target_id === nodeId && (deg.get(e.source_id) || 0) <= 1) toRemove.add(e.source_id);
  }
  state.kgNodes = state.kgNodes.filter((n) => !toRemove.has(n.id));
  state.kgEdges = state.kgEdges.filter((e) => !toRemove.has(e.source_id) && !toRemove.has(e.target_id));
  renderKgCanvas();
}

async function ingestActivePaperIntoKg() {
  const paper = state.papers[state.activePaperIndex];
  if (!state.activeProject || !paper) {
    $("kg-status-badge").textContent = "Import a PDF first";
    return;
  }
  $("kg-status-badge").textContent = "Extracting KG...";
  try {
    const res = await invoke("kg_ingest_paper", {
      projectId: state.activeProject.project_id,
      pdfPath: paper.source_path,
      documentId: paper.document_id,
    });
    $("kg-status-badge").textContent = `${res.status} (${res.node_count} nodes, ${res.edge_count} edges)`;
    await loadKgNeighborhood();
    await renderReaderView();
    if ((res.pending_merge_ids || []).length > 0) {
      renderKgMergesModal();
      openModal("modal-kg-merges");
    }
  } catch (err) {
    $("kg-status-badge").textContent = `KG error: ${err}`;
  }
}

function renderKgMergesModal() {
  const list = $("kg-merges-list");
  list.innerHTML = "";
  if (state.kgPendingMerges.length === 0) {
    list.innerHTML = `<p class="text-body-sm text-light-on-surface-variant dark:text-dark-on-surface-variant">No pending entity merges.</p>`;
    return;
  }
  for (const m of state.kgPendingMerges) {
    const card = document.createElement("div");
    card.className = "p-gutter-sm rounded border border-light-outline-variant dark:border-dark-outline-variant bg-light-surface-container-low dark:bg-dark-surface-container flex flex-col gap-2 text-body-sm";
    card.innerHTML = `
      <div><strong>${escapeHtml(m.candidate_name)}</strong> (${escapeHtml(m.candidate_type)}) vs. <strong>${escapeHtml(m.target_canonical_name)}</strong> (${Math.round((m.similarity_score || 0) * 100)}%)</div>
      <div class="text-light-on-surface-variant dark:text-dark-on-surface-variant">"${escapeHtml(m.candidate_context)}"</div>
    `;
    const row = document.createElement("div");
    row.className = "flex gap-2";
    const approveBtn = document.createElement("button");
    approveBtn.type = "button";
    approveBtn.className = "px-gutter-sm h-7 rounded bg-accent text-white text-label-sm";
    approveBtn.textContent = "Approve Merge";
    approveBtn.addEventListener("click", async () => {
      await invoke("kg_decide_merge", { mergeId: m.id, decision: "approved_merge" });
      await loadKgNeighborhood();
      renderKgMergesModal();
    });
    const rejectBtn = document.createElement("button");
    rejectBtn.type = "button";
    rejectBtn.className = "px-gutter-sm h-7 rounded border border-light-outline-variant dark:border-dark-outline-variant text-label-sm";
    rejectBtn.textContent = "Keep Separate";
    rejectBtn.addEventListener("click", async () => {
      await invoke("kg_decide_merge", { mergeId: m.id, decision: "rejected_new_entity" });
      await loadKgNeighborhood();
      renderKgMergesModal();
    });
    row.append(approveBtn, rejectBtn);
    card.appendChild(row);
    list.appendChild(card);
  }
}

async function renderKnowledgeView() {
  renderKgFilters();
  renderKgExplorer();
  await loadKgNeighborhood();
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
    const usedKgTool = (turn.traces || []).some((t) =>
      String(t.tool_name || "").includes("knowledge_graph")
    );
    if (usedKgTool) {
      loadKgNeighborhood().catch(() => {});
    }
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
  await renderKnowledgeView();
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
    if (ev.payload && ev.payload.kind === "kg_progress") {
      const badge = $("kg-status-badge");
      if (badge) {
        badge.textContent = `KG: ${ev.payload.stage || ev.payload.status}`;
      }
      appendActivity(`KG pipeline: ${ev.payload.stage} (${ev.payload.status})`);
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
  if (state.kgCy) state.kgCy.style(buildKgCyStyle());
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
  // Automatically enrich the Knowledge Graph with the newly imported paper
  ingestActivePaperIntoKg().catch(() => {});
});

// Knowledge Graph UI controls
$("btn-kg-view-paper")?.addEventListener("click", async () => {
  state.kgViewMode = "paper";
  $("btn-kg-view-paper").className = "px-gutter-sm h-7 text-label-sm bg-accent text-white";
  $("btn-kg-view-global").className = "px-gutter-sm h-7 text-label-sm bg-light-surface-container-low dark:bg-dark-surface-container-low text-light-on-surface-variant dark:text-dark-on-surface-variant";
  await loadKgNeighborhood();
});

$("btn-kg-view-global")?.addEventListener("click", async () => {
  state.kgViewMode = "global";
  $("btn-kg-view-global").className = "px-gutter-sm h-7 text-label-sm bg-accent text-white";
  $("btn-kg-view-paper").className = "px-gutter-sm h-7 text-label-sm bg-light-surface-container-low dark:bg-dark-surface-container-low text-light-on-surface-variant dark:text-dark-on-surface-variant";
  await loadKgNeighborhood();
});

$("btn-kg-ingest-active")?.addEventListener("click", () => {
  ingestActivePaperIntoKg().catch(() => {});
});

$("btn-kg-search")?.addEventListener("click", async () => {
  const query = $("kg-search-input").value.trim();
  const res = await invoke("kg_search", { query, entityTypes: state.kgEntityFilters, limit: 20 });
  const hits = res.nodes || [];
  if (hits.length > 0) {
    await selectKgNode(hits[0].id);
    await expandKgNode(hits[0].id);
  }
});

$("kg-search-input")?.addEventListener("keydown", (e) => {
  if (e.key === "Enter") {
    e.preventDefault();
    $("btn-kg-search").click();
  }
});

$("btn-kg-fit")?.addEventListener("click", () => state.kgCy?.fit(undefined, 36));
$("btn-kg-zoom-in")?.addEventListener("click", () => {
  if (!state.kgCy) return;
  state.kgCy.zoom({ level: state.kgCy.zoom() * 1.25, renderedPosition: { x: state.kgCy.width() / 2, y: state.kgCy.height() / 2 } });
});
$("btn-kg-zoom-out")?.addEventListener("click", () => {
  if (!state.kgCy) return;
  state.kgCy.zoom({ level: state.kgCy.zoom() * 0.8, renderedPosition: { x: state.kgCy.width() / 2, y: state.kgCy.height() / 2 } });
});
$("btn-kg-clear-selection")?.addEventListener("click", () => {
  state.kgSelectedNode = null;
  state.kgExplanation = null;
  state.kgHighlightedPathIds = [];
  applyKgFocusClasses();
  renderKgExplorer();
});
$("chk-kg-mentions")?.addEventListener("change", (e) => {
  state.kgShowMentions = Boolean(e.currentTarget.checked);
  renderKgCanvas();
});
$("sel-kg-layout")?.addEventListener("change", (e) => {
  state.kgLayoutName = e.currentTarget.value;
  renderKgCanvas();
});
$("btn-kg-toggle-explorer")?.addEventListener("click", () => {
  $("kg-explorer")?.classList.toggle("hidden");
  requestAnimationFrame(() => state.kgCy?.resize());
});
$("btn-kg-expand")?.addEventListener("click", () => {
  if (state.kgSelectedNode) expandKgNode(state.kgSelectedNode.id).catch(() => {});
});
$("btn-kg-collapse")?.addEventListener("click", () => {
  if (state.kgSelectedNode) collapseKgNode(state.kgSelectedNode.id);
});
$("btn-kg-load-more")?.addEventListener("click", () => {
  loadKgNeighborhood(state.kgNextCursor, true).catch(() => {});
});
$("btn-kg-explain")?.addEventListener("click", () => {
  if (!state.kgSelectedNode) return;
  const q = $("kg-explain-input").value.trim() || null;
  selectKgNode(state.kgSelectedNode.id, true, q).catch(() => {});
});
$("btn-kg-path")?.addEventListener("click", async () => {
  if (!state.kgSelectedNode) return;
  const targetId = $("kg-path-target").value.trim();
  if (!targetId) return;
  const res = await invoke("kg_find_path", { sourceId: state.kgSelectedNode.id, targetId, maxHops: 4 });
  state.kgHighlightedPathIds = [
    ...(res.nodes || []).map((n) => n.id),
    ...(res.edges || []).map((e) => e.id),
  ];
  renderKgCanvas();
});
$("btn-kg-merges")?.addEventListener("click", () => {
  renderKgMergesModal();
  openModal("modal-kg-merges");
});
$("btn-kg-ingest-stub")?.addEventListener("click", () => {
  openModal("modal-import-paper");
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
