<script lang="ts">
  import { onMount } from 'svelte';
  import {
    kgApi,
    type ContextualExplanation,
    type KGEdgeDTO,
    type KGNodeDTO,
    type PaperHighlight,
    type PaperSummary,
    type PendingMerge
  } from './lib/api/client';
  import {
    workbenchApi,
    type EvidenceRef,
    type ExecutionSummary,
    type ProjectInfo,
    type ProjectPaper,
    type ProposedFilePatch,
    type TurnResult,
    type WorkbenchStatus,
    type WorkspaceFileNode
  } from './lib/api/workbench';
  import AssistantPanel, { type ChatMessage } from './lib/components/AssistantPanel.svelte';
  import BottomPanel from './lib/components/BottomPanel.svelte';
  import CodingView from './lib/components/CodingView.svelte';
  import CommandPalette, { type PaletteAction } from './lib/components/CommandPalette.svelte';
  import ExperimentsView from './lib/components/ExperimentsView.svelte';
  import ExplorerPanel from './lib/components/ExplorerPanel.svelte';
  import HomeView from './lib/components/HomeView.svelte';
  import Icon from './lib/components/Icon.svelte';
  import LandingSanctuary from './lib/components/LandingSanctuary.svelte';
  import MergeReviewModal from './lib/components/MergeReviewModal.svelte';
  import ResearchView from './lib/components/ResearchView.svelte';
  import ToastHost, { type ToastItem } from './lib/components/ToastHost.svelte';
  import UploadModal from './lib/components/UploadModal.svelte';
  import VisualizationsView from './lib/components/VisualizationsView.svelte';

  const loadPdfReader = () => import('./lib/components/PdfReader.svelte');
  const loadKnowledgeGraph = () => import('./lib/components/KnowledgeGraph.svelte');

  type Screen = 'home' | 'reader' | 'research' | 'coding' | 'experiments' | 'viz' | 'knowledge';

  const NAV_ITEMS: Array<{ id: Screen; label: string; icon: string }> = [
    { id: 'home', label: 'Research Home', icon: 'home' },
    { id: 'reader', label: 'Paper Reader', icon: 'book' },
    { id: 'research', label: 'Research', icon: 'compare' },
    { id: 'coding', label: 'Coding', icon: 'code' },
    { id: 'experiments', label: 'Experiments', icon: 'science' },
    { id: 'viz', label: 'Visualizations', icon: 'image' },
    { id: 'knowledge', label: 'Knowledge Graph', icon: 'hub' }
  ];

  // Shell state
  let mode = $state<'sanctuary' | 'workbench'>('sanctuary');
  let screen = $state<Screen>('home');
  let theme = $state<'light' | 'dark'>('light');
  let showSidebar = $state(true);
  let showBottomPanel = $state(true);
  let showAssistant = $state(true);
  let activityLogs = $state<string[]>([]);
  let paletteOpen = $state(false);
  let sidebarFilter = $state('');
  let toasts = $state<ToastItem[]>([]);
  let nextToastId = 1;

  // Workbench state
  let status = $state<WorkbenchStatus | null>(null);
  let projects = $state<ProjectInfo[]>([]);
  let activeProject = $state<ProjectInfo | null>(null);
  let projectPapers = $state<ProjectPaper[]>([]);
  let activeProjectPaper = $state<ProjectPaper | null>(null);
  let readerSource = $state<'project' | 'kg'>('project');
  let files = $state<WorkspaceFileNode[]>([]);
  let activeFile = $state<string | null>(null);
  let fileContent = $state('');
  let savedContent = $state('');
  let executions = $state<ExecutionSummary[]>([]);
  let syncEs: EventSource | null = null;
  let projectReqSeq = 0;
  let nodeReqSeq = 0;

  // Assistant state
  let messages = $state<ChatMessage[]>([]);
  let activeThreadId = $state<string | null>(null);
  let assistantBusy = $state(false);
  let pendingInterrupt = $state<TurnResult | null>(null);

  // KG state
  let kgPapers = $state<PaperSummary[]>([]);
  let activeKgDocId = $state<string | null>(null);
  let activePage = $state(1);
  let kgViewMode = $state<'paper' | 'global'>('paper');
  let kgNodes = $state<KGNodeDTO[]>([]);
  let kgEdges = $state<KGEdgeDTO[]>([]);
  let kgHighlights = $state<PaperHighlight[]>([]);
  let kgHasMore = $state(false);
  let kgNextCursor = $state<string | null>(null);
  let selectedNode = $state<KGNodeDTO | null>(null);
  let explanation = $state<ContextualExplanation | null>(null);
  let loadingExplain = $state(false);
  let highlightedPathIds = $state<string[]>([]);
  let entityFilter = $state<string[]>([]);
  let relFilter = $state<string[]>([]);
  let hideMentions = $state(true);
  let syncingKg = $state(false);
  let pendingMerges = $state<PendingMerge[]>([]);

  let visibleKgEdges = $derived(
    hideMentions ? kgEdges.filter((e) => e.relationship_type !== 'MENTIONS') : kgEdges
  );

  // Modals
  let newProjectOpen = $state(false);
  let newProjId = $state('');
  let newProjName = $state('');
  let importPaperOpen = $state(false);
  let importFile = $state<File | null>(null);
  let importing = $state(false);
  let kgUploadOpen = $state(false);
  let mergeOpen = $state(false);

  let isDirty = $derived(activeFile !== null && fileContent !== savedContent);
  let pendingPatches = $derived.by<ProposedFilePatch[]>(() => {
    const raw = pendingInterrupt?.interrupt_payload?.proposed_files;
    return Array.isArray(raw) ? (raw as ProposedFilePatch[]) : [];
  });

  let readerPdfUrl = $derived.by(() => {
    if (readerSource === 'kg' && activeKgDocId) {
      return kgApi.getPaperPdfUrl(activeKgDocId);
    }
    if (activeProject && activeProjectPaper) {
      return workbenchApi.getPaperPdfUrl(activeProject.project_id, activeProjectPaper.document_id);
    }
    if (activeKgDocId) return kgApi.getPaperPdfUrl(activeKgDocId);
    return null;
  });

  let activeReaderHighlights = $derived.by(() => {
    if (readerSource === 'kg') return kgHighlights;
    if (!activeProjectPaper) return [];
    const matchingKg = kgPapers.find((p) => p.title === activeProjectPaper?.title);
    return matchingKg && matchingKg.id === activeKgDocId ? kgHighlights : [];
  });

  let contextLabel = $derived(
    activeProjectPaper
      ? `Paper: ${activeProjectPaper.title}`
      : activeFile
      ? `File: ${activeFile}`
      : activeProject
      ? `Project: ${activeProject.project_id}`
      : 'No project'
  );

  let filteredProjects = $derived.by(() => {
    const q = sidebarFilter.trim().toLowerCase();
    if (!q) return projects;
    return projects.filter((p) =>
      `${p.project_id} ${p.metadata.name}`.toLowerCase().includes(q)
    );
  });

  function pushToast(message: string, kind: ToastItem['kind'] = 'info') {
    const id = nextToastId++;
    toasts = [...toasts, { id, kind, message }];
    setTimeout(() => {
      toasts = toasts.filter((t) => t.id !== id);
    }, kind === 'error' ? 6000 : 3500);
  }

  function applyTheme(next: 'light' | 'dark') {
    theme = next;
    document.documentElement.setAttribute('data-theme', next);
    try {
      localStorage.setItem('athena-theme', next);
    } catch {
      // ignore storage errors
    }
  }

  function flattenFiles(nodes: WorkspaceFileNode[], out: WorkspaceFileNode[] = []): WorkspaceFileNode[] {
    for (const n of nodes) {
      if (n.is_dir) flattenFiles(n.children, out);
      else out.push(n);
    }
    return out;
  }

  let paletteActions = $derived.by<PaletteAction[]>(() => {
    const items: PaletteAction[] = [];
    items.push({
      id: 'nav-sanctuary',
      group: 'Screen',
      label: 'Sanctuary (New Thread Home)',
      run: () => (mode = 'sanctuary')
    });
    for (const nav of NAV_ITEMS) {
      items.push({
        id: `nav-${nav.id}`,
        group: 'Screen',
        label: nav.label,
        run: () => enterWorkbench(nav.id)
      });
    }
    items.push({
      id: 'act-theme',
      group: 'Action',
      label: `Switch to ${theme === 'dark' ? 'Light' : 'Dark'} Theme`,
      run: () => applyTheme(theme === 'dark' ? 'light' : 'dark')
    });
    items.push({
      id: 'act-new-proj',
      group: 'Action',
      label: 'Create New Research Project',
      run: () => (newProjectOpen = true)
    });
    items.push({
      id: 'act-import-pdf',
      group: 'Action',
      label: 'Import Paper PDF into Project',
      run: () => (importPaperOpen = true)
    });
    for (const proj of projects) {
      items.push({
        id: `proj-${proj.project_id}`,
        group: 'Project',
        label: proj.project_id,
        hint: proj.metadata.name,
        run: () => selectProject(proj)
      });
    }
    for (const p of projectPapers) {
      items.push({
        id: `paper-${p.document_id}`,
        group: 'Paper',
        label: p.title,
        hint: `${p.page_count} pp`,
        run: () => openProjectPaper(p)
      });
    }
    for (const f of flattenFiles(files).slice(0, 60)) {
      items.push({
        id: `file-${f.rel_path}`,
        group: 'File',
        label: f.rel_path,
        run: () => openFile(f.rel_path)
      });
    }
    return items;
  });

  onMount(() => {
    let initial: 'light' | 'dark' = 'light';
    try {
      const saved = localStorage.getItem('athena-theme');
      if (saved === 'light' || saved === 'dark') {
        initial = saved;
      } else if (window.matchMedia?.('(prefers-color-scheme: dark)').matches) {
        initial = 'dark';
      }
    } catch {
      // default light warm paper
    }
    applyTheme(initial);

    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        paletteOpen = !paletteOpen;
      } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'b') {
        e.preventDefault();
        showSidebar = !showSidebar;
      } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'j') {
        e.preventDefault();
        showBottomPanel = !showBottomPanel;
      } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'l') {
        e.preventDefault();
        showAssistant = !showAssistant;
      } else if (e.key === 'Escape') {
        paletteOpen = false;
        newProjectOpen = false;
        importPaperOpen = false;
        kgUploadOpen = false;
        mergeOpen = false;
      }
    };
    window.addEventListener('keydown', onKey);

    void bootstrap();
    return () => window.removeEventListener('keydown', onKey);
  });

  function logActivity(msg: string) {
    const stamp = new Date().toLocaleTimeString();
    activityLogs = [...activityLogs.slice(-80), `[${stamp}] ${msg}`];
  }

  function enterWorkbench(target: Screen = 'home') {
    mode = 'workbench';
    screen = target;
    if (target === 'reader') {
      showBottomPanel = false;
    } else if (target === 'coding' || target === 'home') {
      showBottomPanel = true;
    }
  }

  function handleSanctuaryPrompt(prompt: string, selectedMode: string) {
    const target: Screen =
      selectedMode === 'Coding Mode'
        ? 'coding'
        : selectedMode === 'Knowledge Mode'
        ? 'knowledge'
        : projectPapers.length > 0
        ? 'reader'
        : 'home';
    enterWorkbench(target);
    logActivity(`Started thread (${selectedMode})`);
    void sendAssistant(prompt, selectedMode);
  }

  async function bootstrap() {
    try {
      status = await workbenchApi.getStatus();
    } catch (err) {
      pushToast(`Backend unreachable: ${err instanceof Error ? err.message : String(err)}`, 'error');
      return;
    }
    await Promise.all([loadProjects(), refreshKg()]);
  }

  async function loadProjects(preferredId?: string) {
    let list = await workbenchApi.listProjects();
    if (list.length === 0) {
      const created = await workbenchApi.createProject({
        project_id: 'default-paper',
        name: 'Default Paper'
      });
      list = [created];
    }
    projects = list;
    const target = list.find((p) => p.project_id === preferredId) ?? list[0];
    await selectProject(target);
  }

  async function selectProject(proj: ProjectInfo) {
    activeProject = proj;
    activeFile = null;
    fileContent = '';
    savedContent = '';
    activeProjectPaper = null;
    activeThreadId = null;
    messages = [];
    pendingInterrupt = null;
    await refreshProjectData();
  }

  async function refreshProjectData() {
    if (!activeProject) return;
    const seq = ++projectReqSeq;
    const pid = activeProject.project_id;
    try {
      const [pList, fTree, exList] = await Promise.all([
        workbenchApi.listPapers(pid),
        workbenchApi.listFiles(pid),
        workbenchApi.listExecutions(pid)
      ]);
      if (seq !== projectReqSeq || activeProject?.project_id !== pid) return;
      projectPapers = pList;
      files = fTree;
      executions = exList;
      if (pList.length > 0 && (!activeProjectPaper || !pList.some((p) => p.document_id === activeProjectPaper?.document_id))) {
        activeProjectPaper = pList[0];
        readerSource = 'project';
      }
    } catch (err) {
      if (seq === projectReqSeq) {
        pushToast(err instanceof Error ? err.message : 'Failed to refresh project', 'error');
      }
    }
  }

  async function handleCreateProject(e: Event) {
    e.preventDefault();
    const id = newProjId.trim();
    if (!id) return;
    try {
      const created = await workbenchApi.createProject({
        project_id: id,
        name: newProjName.trim() || id
      });
      newProjId = '';
      newProjName = '';
      newProjectOpen = false;
      pushToast(`Created project '${created.project_id}'`, 'success');
      await loadProjects(created.project_id);
    } catch (err) {
      pushToast(err instanceof Error ? err.message : 'Failed to create project', 'error');
    }
  }

  async function handleImportPaper(e: Event) {
    e.preventDefault();
    if (!activeProject || !importFile) return;
    importing = true;
    try {
      const paper = await workbenchApi.uploadPaper(activeProject.project_id, importFile);
      importPaperOpen = false;
      importFile = null;
      await refreshProjectData();
      activeProjectPaper = paper;
      activePage = 1;
      enterWorkbench('reader');
      logActivity(`Ingested paper: ${paper.title}`);
      pushToast(`Ingested '${paper.title}' (${paper.page_count} pp)`, 'success');
    } catch (err) {
      pushToast(err instanceof Error ? err.message : 'PDF import failed', 'error');
    } finally {
      importing = false;
    }
  }

  function openProjectPaper(paper: ProjectPaper, page = 1) {
    activeProjectPaper = paper;
    readerSource = 'project';
    activePage = page;
    enterWorkbench('reader');
  }

  async function openFile(relPath: string) {
    if (!activeProject) return;
    if (isDirty && !confirm(`Discard unsaved changes to ${activeFile}?`)) return;
    const lower = relPath.toLowerCase();
    if (lower.endsWith('.png') || lower.endsWith('.svg') || lower.endsWith('.jpg')) {
      screen = 'viz';
      return;
    }
    if (lower.endsWith('.pdf')) {
      const match = projectPapers.find((p) => p.source_path.endsWith(relPath));
      if (match) activeProjectPaper = match;
      screen = 'reader';
      return;
    }
    try {
      const res = await workbenchApi.readFile(activeProject.project_id, relPath);
      activeFile = res.path;
      fileContent = res.content;
      savedContent = res.content;
      enterWorkbench('coding');
    } catch (err) {
      pushToast(err instanceof Error ? err.message : 'Failed to open file', 'error');
    }
  }

  async function saveActiveFile() {
    if (!activeProject || !activeFile) return;
    try {
      await workbenchApi.writeFile(activeProject.project_id, activeFile, fileContent);
      savedContent = fileContent;
      pushToast(`Saved ${activeFile}`, 'success');
    } catch (err) {
      pushToast(err instanceof Error ? err.message : 'Save failed', 'error');
    }
  }

  function applyTurn(turn: TurnResult) {
    activeThreadId = turn.thread_id;
    if (turn.answer) {
      messages = [
        ...messages,
        {
          id: `${turn.run_id}-a-${Date.now()}`,
          role: 'assistant',
          text: turn.answer,
          citations: turn.citations,
          route: turn.route
        }
      ];
    }
    if (turn.status === 'awaiting_approval' || turn.status === 'awaiting_answer') {
      pendingInterrupt = turn;
      if (turn.status === 'awaiting_approval') screen = 'coding';
    } else {
      pendingInterrupt = null;
      refreshProjectData();
    }
  }

  async function sendAssistant(text: string, modeHint?: string) {
    if (!activeProject || assistantBusy) return;
    assistantBusy = true;
    messages = [...messages, { id: `u-${Date.now()}`, role: 'user', text }];
    try {
      const turn = await workbenchApi.startTask(activeProject.project_id, {
        user_input: text,
        thread_id: activeThreadId,
        mode_hint: modeHint ?? null,
        active_file: activeFile,
        selected_node_id: selectedNode?.id ?? null
      });
      applyTurn(turn);
    } catch (err) {
      pushToast(err instanceof Error ? err.message : 'Assistant error', 'error');
    } finally {
      assistantBusy = false;
    }
  }

  async function resumeAssistant(resumeValue: unknown) {
    if (!activeProject || !activeThreadId || assistantBusy) return;
    assistantBusy = true;
    try {
      const turn = await workbenchApi.resumeTask(activeProject.project_id, {
        thread_id: activeThreadId,
        resume_value: resumeValue
      });
      applyTurn(turn);
    } catch (err) {
      pushToast(err instanceof Error ? err.message : 'Resume error', 'error');
    } finally {
      assistantBusy = false;
    }
  }

  function jumpToCitation(cite: EvidenceRef) {
    const match = projectPapers.find((p) => p.document_id === cite.document_id);
    if (match) {
      activeProjectPaper = match;
      readerSource = 'project';
    }
    activePage = cite.page_number || 1;
    screen = 'reader';
  }

  async function syncActivePaperToKg() {
    if (!activeProject || !activeProjectPaper || syncingKg) return;
    const pid = activeProject.project_id;
    syncingKg = true;
    try {
      const res = await workbenchApi.ingestPaperIntoKg(
        pid,
        activeProjectPaper.document_id
      );
      if (res.deduplicated) {
        syncingKg = false;
        pushToast(`Paper already in KG (status: ${res.status}).`, 'info');
        await refreshKg();
        await selectKgPaper(res.document_id);
        screen = 'knowledge';
        return;
      }
      pushToast('Started Knowledge Graph ingestion for active paper...', 'info');
      logActivity(`KG sync queued: ${activeProjectPaper.title}`);
      syncEs?.close();
      syncEs = kgApi.streamJob(
        res.job_id,
        async (ev) => {
          const done =
            ev.event === 'completed' || (ev.event === 'snapshot' && ev.status === 'completed');
          const failed =
            ev.event === 'failed' || (ev.event === 'snapshot' && ev.status === 'failed');
          const review =
            ev.event === 'awaiting_review' ||
            (ev.event === 'snapshot' && ev.status === 'interrupted');
          if (done) {
            syncEs?.close();
            syncEs = null;
            syncingKg = false;
            await refreshKg();
            await selectKgPaper(res.document_id);
            if (activeProject?.project_id === pid) screen = 'knowledge';
            const warns = Array.isArray(ev.warnings) ? ev.warnings : [];
            if (warns.length > 0) {
              pushToast(`KG built with warnings: ${warns.map(String).join(' | ')}`, 'info');
            } else {
              pushToast('Knowledge Graph built for active paper!', 'success');
            }
          } else if (review) {
            syncEs?.close();
            syncEs = null;
            syncingKg = false;
            pendingMerges = await kgApi.listPendingMerges();
            mergeOpen = true;
          } else if (failed) {
            syncEs?.close();
            syncEs = null;
            syncingKg = false;
            pushToast(`KG ingestion failed: ${String(ev.error ?? 'Unknown error')}`, 'error');
          }
        },
        () => {
          syncEs = null;
          syncingKg = false;
          pushToast('Lost KG progress stream connection.', 'error');
        }
      );
    } catch (err) {
      syncingKg = false;
      pushToast(err instanceof Error ? err.message : 'Failed to sync paper to KG', 'error');
    }
  }

  // KG actions
  async function refreshKg() {
    try {
      kgPapers = await kgApi.listPapers();
      pendingMerges = await kgApi.listPendingMerges();
      if (!activeKgDocId && kgPapers.length > 0) {
        await selectKgPaper(kgPapers[0].id);
      } else {
        await loadKgNeighborhood();
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Failed to load Knowledge Graph';
      logActivity(`KG error: ${msg}`);
      pushToast(msg, 'error');
    }
  }

  async function selectKgPaper(docId: string) {
    activeKgDocId = docId;
    activePage = 1;
    const hlRes = await kgApi.getPaperHighlights(docId);
    kgHighlights = hlRes.highlights;
    await loadKgNeighborhood();
  }

  async function loadKgNeighborhood(cursor: string | null = null, append = false) {
    const res = await kgApi.getNeighborhood({
      paperId: kgViewMode === 'paper' ? activeKgDocId : null,
      limit: 50,
      cursor,
      entityTypes: entityFilter,
      relationshipTypes: relFilter
    });
    if (append) {
      const nm = new Map(kgNodes.map((n) => [n.id, n]));
      for (const n of res.nodes) nm.set(n.id, n);
      const em = new Map(kgEdges.map((e) => [e.id, e]));
      for (const e of res.edges) em.set(e.id, e);
      kgNodes = [...nm.values()];
      kgEdges = [...em.values()];
    } else {
      kgNodes = res.nodes;
      kgEdges = res.edges;
    }
    kgHasMore = res.has_more;
    kgNextCursor = res.next_cursor;
  }

  async function handleSelectNode(nodeId: string) {
    const seq = ++nodeReqSeq;
    highlightedPathIds = [];
    try {
      const detail = await kgApi.getEntityDetail(
        nodeId,
        kgViewMode === 'paper' ? activeKgDocId : null
      );
      if (seq !== nodeReqSeq) return;
      selectedNode = detail.entity;
      if (!kgNodes.some((n) => n.id === detail.entity.id)) {
        kgNodes = [...kgNodes, detail.entity];
      }
      loadingExplain = true;
      const expl = await kgApi.explainEntity(nodeId, {
        paper_id: kgViewMode === 'paper' ? activeKgDocId : null,
        synthesize: false
      });
      if (seq !== nodeReqSeq) return;
      explanation = expl;
    } catch (err) {
      if (seq === nodeReqSeq) {
        pushToast(err instanceof Error ? err.message : 'Failed to inspect entity', 'error');
      }
    } finally {
      if (seq === nodeReqSeq) loadingExplain = false;
    }
  }

  async function handleExpandNode(nodeId: string) {
    const res = await kgApi.expandNode({
      node_id: nodeId,
      exclude_ids: kgNodes.map((n) => n.id),
      paper_id: kgViewMode === 'paper' ? activeKgDocId : null,
      entity_types: entityFilter,
      relationship_types: relFilter
    });
    const nm = new Map(kgNodes.map((n) => [n.id, n]));
    for (const n of res.nodes) nm.set(n.id, n);
    const em = new Map(kgEdges.map((e) => [e.id, e]));
    for (const e of res.edges) em.set(e.id, e);
    kgNodes = [...nm.values()];
    kgEdges = [...em.values()];
  }

  function handleCollapseNode(nodeId: string) {
    const deg = new Map<string, number>();
    for (const e of kgEdges) {
      deg.set(e.source_id, (deg.get(e.source_id) ?? 0) + 1);
      deg.set(e.target_id, (deg.get(e.target_id) ?? 0) + 1);
    }
    const drop = new Set<string>();
    for (const e of kgEdges) {
      if (e.source_id === nodeId && (deg.get(e.target_id) ?? 0) <= 1) drop.add(e.target_id);
      else if (e.target_id === nodeId && (deg.get(e.source_id) ?? 0) <= 1) drop.add(e.source_id);
    }
    kgNodes = kgNodes.filter((n) => !drop.has(n.id));
    kgEdges = kgEdges.filter((e) => !drop.has(e.source_id) && !drop.has(e.target_id));
  }

  async function handleKgSearch(q: string) {
    const hits = await kgApi.searchEntities(q, entityFilter);
    if (hits.length === 0) {
      pushToast(`No KG entities found for "${q}"`, 'info');
      return;
    }
    await handleSelectNode(hits[0].id);
    await handleExpandNode(hits[0].id);
  }

  async function handleAskExplain(question: string) {
    if (!selectedNode) return;
    loadingExplain = true;
    try {
      explanation = await kgApi.explainEntity(selectedNode.id, {
        question: question || undefined,
        paper_id: kgViewMode === 'paper' ? activeKgDocId : null,
        synthesize: true
      });
    } catch (err) {
      pushToast(err instanceof Error ? err.message : 'Explain failed', 'error');
    } finally {
      loadingExplain = false;
    }
  }

  async function handleFindPath(targetId: string) {
    if (!selectedNode) return;
    try {
      const res = await kgApi.findPath(selectedNode.id, targetId);
      if (res.nodes.length === 0) {
        pushToast('No path found between selected entities.', 'info');
        return;
      }
      // Merge returned path nodes & edges so intermediate hops outside current slice highlight cleanly.
      const nm = new Map(kgNodes.map((n) => [n.id, n]));
      for (const n of res.nodes) nm.set(n.id, n);
      const em = new Map(kgEdges.map((e) => [e.id, e]));
      for (const e of res.edges) em.set(e.id, e);
      kgNodes = [...nm.values()];
      kgEdges = [...em.values()];
      highlightedPathIds = [...res.nodes.map((n) => n.id), ...res.edges.map((e) => e.id)];
    } catch (err) {
      pushToast(err instanceof Error ? err.message : 'Path search failed', 'error');
    }
  }
</script>

{#if mode === 'sanctuary'}
  <LandingSanctuary
    {projects}
    {activeProject}
    papers={projectPapers}
    {theme}
    busy={assistantBusy}
    onStartPrompt={handleSanctuaryPrompt}
    onOpenWorkbench={(target) => enterWorkbench(target ?? 'home')}
    onSelectProject={selectProject}
    onNewProject={() => (newProjectOpen = true)}
    onAttachPaper={() => (importPaperOpen = true)}
    onToggleTheme={() => applyTheme(theme === 'dark' ? 'light' : 'dark')}
  />
{:else}
<div class="shell">
  <!-- Top Bar -->
  <header class="topbar">
    <div class="brand-row">
      <button
        type="button"
        class="ghost brand-btn"
        title="Back to Sanctuary Home"
        onclick={() => (mode = 'sanctuary')}
      >
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" class="logo" aria-hidden="true">
          <path d="M12 3L4 7.5V16.5L12 21L20 16.5V7.5L12 3Z" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" />
          <path d="M12 8V16M8.5 10.5L12 12.5L15.5 10.5" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" />
        </svg>
        <strong>Athena</strong>
      </button>
      <span class="sep">/</span>
      <span class="mono muted">{activeProject?.project_id ?? 'no project'}</span>
    </div>

    <div class="top-actions">
      <button class="cmd-btn mono" onclick={() => (paletteOpen = true)}>
        <Icon name="search" size={13} />
        <span>Quick Open</span>
        <kbd>Ctrl+K</kbd>
      </button>
      <button
        class="ghost icon-btn"
        title="Toggle Theme"
        onclick={() => applyTheme(theme === 'dark' ? 'light' : 'dark')}
      >
        <Icon name={theme === 'dark' ? 'sun' : 'moon'} size={15} />
      </button>
      <button
        class="ghost icon-btn"
        title="Toggle Sidebar (Ctrl+B)"
        onclick={() => (showSidebar = !showSidebar)}
      >
        <Icon name="sidebar" size={15} />
      </button>
      <button
        class="ghost icon-btn"
        title="Toggle Execution Panel (Ctrl+J)"
        onclick={() => (showBottomPanel = !showBottomPanel)}
      >
        <Icon name="compare" size={15} />
      </button>
      <button
        class="ghost icon-btn"
        title="Toggle Assistant (Ctrl+L)"
        onclick={() => (showAssistant = !showAssistant)}
      >
        <Icon name="sparkle" size={15} />
      </button>
    </div>
  </header>

  <!-- Main 3-column workbench -->
  <div class="body-row">
    {#if showSidebar}
      <aside class="sidebar panel">
        <button class="primary full" onclick={() => (newProjectOpen = true)}>
          <Icon name="plus" size={14} /> New Project
        </button>

        <input
          type="search"
          bind:value={sidebarFilter}
          placeholder="Filter projects..."
        />

        <nav class="nav-list">
          {#each NAV_ITEMS as item (item.id)}
            <button
              class="nav-item"
              class:active={screen === item.id}
              onclick={() => enterWorkbench(item.id)}
            >
              <Icon name={item.icon} size={15} />
              <span>{item.label}</span>
              {#if item.id === 'reader'}
                <span class="count mono">{projectPapers.length}</span>
              {:else if item.id === 'experiments'}
                <span class="count mono">{executions.length}</span>
              {:else if item.id === 'knowledge' && pendingMerges.length > 0}
                <span class="badge">{pendingMerges.length}</span>
              {/if}
            </button>
          {/each}
        </nav>

        <div class="projects-section">
          <div class="sec-label">Projects</div>
          {#each filteredProjects as proj (proj.project_id)}
            <button
              class="proj-item mono"
              class:active={activeProject?.project_id === proj.project_id}
              onclick={() => selectProject(proj)}
            >
              <span class="dot"></span>
              <span class="truncate">{proj.project_id}</span>
            </button>
          {/each}
        </div>
      </aside>
    {/if}

    <div class="center-col">
      <!-- Horizontal Workspace Mode Tabs -->
      <div class="ws-tabs" role="tablist" aria-label="Workspace modes">
        {#each NAV_ITEMS as tab (tab.id)}
          <button
            type="button"
            role="tab"
            aria-selected={screen === tab.id}
            class="ws-tab"
            class:active={screen === tab.id}
            onclick={() => enterWorkbench(tab.id)}
          >
            <Icon name={tab.icon} size={14} />
            <span>{tab.label}</span>
          </button>
        {/each}
      </div>

      <main class="center">
      {#if screen === 'home'}
        <HomeView
          {projects}
          {activeProject}
          papers={projectPapers}
          {executions}
          {files}
          onNewProject={() => (newProjectOpen = true)}
          onImportPaper={() => (importPaperOpen = true)}
          onSelectProject={selectProject}
          onOpenPaper={(p) => openProjectPaper(p)}
          onOpenFile={openFile}
          onOpenExperiments={() => (screen = 'experiments')}
        />
      {:else if screen === 'reader'}
        {#await loadPdfReader()}
          <div class="lazy-loading">Loading Paper Reader...</div>
        {:then { default: PdfReader }}
          <PdfReader
            documentId={readerSource === 'kg' ? activeKgDocId : (activeProjectPaper?.document_id ?? activeKgDocId)}
            pdfUrl={readerPdfUrl}
            title={readerSource === 'kg' ? (kgPapers.find((p) => p.id === activeKgDocId)?.title ?? 'KG Paper') : (activeProjectPaper?.title ?? 'Paper Reader')}
            sections={readerSource === 'kg' ? [] : (activeProjectPaper?.sections ?? [])}
            pageNumber={activePage}
            highlights={activeReaderHighlights}
            onSelectEntity={(id) => {
              screen = 'knowledge';
              handleSelectNode(id);
            }}
            onPageChange={(p) => (activePage = p)}
          />
        {:catch}
          <div class="lazy-loading">Failed to load Paper Reader module. Refresh and try again.</div>
        {/await}
      {:else if screen === 'research'}
        <ResearchView
          projectId={activeProject?.project_id ?? null}
          papers={projectPapers}
          onImportPaper={() => (importPaperOpen = true)}
          onJumpToPage={(docId, page) => {
            const found = projectPapers.find((p) => p.document_id === docId);
            if (found) openProjectPaper(found, page);
          }}
          onError={(msg) => pushToast(msg, 'error')}
        />
      {:else if screen === 'coding'}
        <CodingView
          projectId={activeProject?.project_id ?? null}
          {files}
          {activeFile}
          {fileContent}
          dirty={isDirty}
          {pendingPatches}
          awaitingApproval={pendingInterrupt?.status === 'awaiting_approval'}
          busy={assistantBusy}
          onSelectFile={openFile}
          onContentChange={(c) => (fileContent = c)}
          onSave={saveActiveFile}
          onRunTests={() => sendAssistant('Run pytest verification on the current workspace and report results.')}
          onApprove={() => resumeAssistant({ approved: true })}
          onReject={() => resumeAssistant({ approved: false })}
          onError={(msg) => pushToast(msg, 'error')}
        />
      {:else if screen === 'experiments'}
        <ExperimentsView
          projectId={activeProject?.project_id ?? null}
          {executions}
          onRefresh={refreshProjectData}
          onError={(msg) => pushToast(msg, 'error')}
        />
      {:else if screen === 'viz'}
        <VisualizationsView
          projectId={activeProject?.project_id ?? null}
          {files}
        />
      {:else if screen === 'knowledge'}
        <div class="kg-screen">
          <div class="kg-toolbar">
            <select
              value={activeKgDocId ?? ''}
              onchange={(e) => selectKgPaper((e.currentTarget as HTMLSelectElement).value)}
            >
              <option value="" disabled>Select KG Paper...</option>
              {#each kgPapers as kp (kp.id)}
                <option value={kp.id}>{kp.title} ({kp.ingest_status})</option>
              {/each}
            </select>
            <div class="seg">
              <button
                class:active={kgViewMode === 'paper'}
                onclick={async () => { kgViewMode = 'paper'; await loadKgNeighborhood(); }}
              >
                Paper View
              </button>
              <button
                class:active={kgViewMode === 'global'}
                onclick={async () => { kgViewMode = 'global'; await loadKgNeighborhood(); }}
              >
                Global View
              </button>
            </div>
            <button class="accent" onclick={() => (kgUploadOpen = true)}>
              <Icon name="upload" size={13} /> Ingest KG PDF
            </button>
            {#if activeProjectPaper}
              <button disabled={syncingKg} onclick={syncActivePaperToKg} title="Ingest active project paper into KG">
                {syncingKg ? 'Syncing...' : 'Sync Project Paper'}
              </button>
            {/if}
            <button
              class:active={hideMentions}
              onclick={() => (hideMentions = !hideMentions)}
              title="Hide generic MENTIONS edges to focus on typed relationships"
            >
              {hideMentions ? 'MENTIONS: hidden' : 'MENTIONS: shown'} ({visibleKgEdges.length}/{kgEdges.length})
            </button>
            <button onclick={async () => { pendingMerges = await kgApi.listPendingMerges(); mergeOpen = true; }}>
              Merges ({pendingMerges.length})
            </button>
          </div>
          <div class="kg-grid">
            {#await loadKnowledgeGraph()}
              <div class="lazy-loading">Loading Knowledge Graph...</div>
            {:then { default: KnowledgeGraph }}
              <KnowledgeGraph
                nodes={kgNodes}
                edges={visibleKgEdges}
                selectedNodeId={selectedNode?.id ?? null}
                {highlightedPathIds}
                hasMore={kgHasMore}
                {theme}
                onSelectNode={handleSelectNode}
                onExpandNode={handleExpandNode}
                onCollapseNode={handleCollapseNode}
                onLoadMore={() => loadKgNeighborhood(kgNextCursor, true)}
                onSearch={handleKgSearch}
                onFilterChange={async (et, rt) => {
                  entityFilter = et;
                  relFilter = rt;
                  await loadKgNeighborhood();
                }}
              />
            {/await}
            <ExplorerPanel
              {selectedNode}
              allNodes={kgNodes}
              {explanation}
              {loadingExplain}
              onAskExplain={handleAskExplain}
              onSelectNode={handleSelectNode}
              onJumpToPage={async (docId, page) => {
                if (docId) {
                  readerSource = 'kg';
                  await selectKgPaper(docId);
                }
                activePage = page;
                screen = 'reader';
              }}
              onIngestCitedPaper={() => (kgUploadOpen = true)}
              onFindPathTo={handleFindPath}
            />
          </div>
        </div>
      {/if}
      </main>

      {#if showBottomPanel}
        <BottomPanel
          projectId={activeProject?.project_id ?? null}
          {executions}
          {files}
          logs={activityLogs}
          onOpenExecution={() => (screen = 'experiments')}
          onRunTests={() => sendAssistant('Run pytest verification on the current workspace and report results.', 'Coding Mode')}
        />
      {/if}
    </div>

    {#if showAssistant}
      <div class="assistant-col">
        <AssistantPanel
          {contextLabel}
          {messages}
          busy={assistantBusy}
          {pendingInterrupt}
          onSend={sendAssistant}
          onNewThread={() => {
            activeThreadId = null;
            messages = [];
            pendingInterrupt = null;
          }}
          onApprove={() => resumeAssistant({ approved: true })}
          onReject={() => resumeAssistant({ approved: false })}
          onSubmitAnswer={(ans) => resumeAssistant(ans)}
          onJumpToCitation={jumpToCitation}
          onCopyCode={async (code) => {
            try {
              await navigator.clipboard.writeText(code);
              pushToast('Copied code to clipboard', 'success');
            } catch {
              pushToast('Clipboard permission denied', 'error');
            }
          }}
        />
      </div>
    {/if}
  </div>

  <!-- Status bar -->
  <footer class="statusbar mono">
    <div class="sb-group">
      <span>Project: {activeProject?.project_id ?? '-'}</span>
      <span>·</span>
      <span>Paper: {activeProjectPaper?.title ?? 'none'}</span>
      <span>·</span>
      <span>File: {activeFile ?? 'none'}{isDirty ? '*' : ''}</span>
    </div>
    <div class="sb-group">
      <span>KG: {status?.storage?.kg_storage === 'in_memory_json' ? 'JSON' : (status?.storage?.kg_storage ?? '-')}</span>
      <span>·</span>
      <span>GROBID: {status?.services?.grobid_reachable ? 'up' : 'fallback'}</span>
      <span>·</span>
      <span>Model: {status?.model_name ?? '-'} ({status?.api_mode ?? '-'})</span>
      <span>·</span>
      <span class="status-dot {assistantBusy ? 'warn' : status ? 'ok' : 'err'}">
        {assistantBusy ? 'Running' : status ? 'Ready' : 'Offline'}
      </span>
    </div>
  </footer>
</div>
{/if}

<!-- Modals (shared between Sanctuary & Workbench) -->
{#if newProjectOpen}
    <div
      class="modal-backdrop"
      role="presentation"
      onclick={(e) => e.target === e.currentTarget && (newProjectOpen = false)}
    >
      <form class="modal-box" onsubmit={handleCreateProject}>
        <h3 style="margin:0">New Research Project</h3>
        <input type="text" required bind:value={newProjId} placeholder="Project ID slug (e.g. flash-attn)" />
        <input type="text" bind:value={newProjName} placeholder="Display name (optional)" />
        <div style="display:flex;justify-content:flex-end;gap:0.45rem">
          <button type="button" onclick={() => (newProjectOpen = false)}>Cancel</button>
          <button type="submit" class="primary">Create</button>
        </div>
      </form>
    </div>
  {/if}

  {#if importPaperOpen}
    <div
      class="modal-backdrop"
      role="presentation"
      onclick={(e) => e.target === e.currentTarget && (importPaperOpen = false)}
    >
      <form class="modal-box" onsubmit={handleImportPaper}>
        <h3 style="margin:0">Import Paper PDF into Project</h3>
        <input
          type="file"
          accept="application/pdf"
          onchange={(e) => (importFile = (e.currentTarget as HTMLInputElement).files?.[0] ?? null)}
        />
        <div style="display:flex;justify-content:flex-end;gap:0.45rem">
          <button type="button" onclick={() => (importPaperOpen = false)}>Cancel</button>
          <button type="submit" class="primary" disabled={!importFile || importing}>
            {importing ? 'Ingesting...' : 'Import PDF'}
          </button>
        </div>
      </form>
    </div>
  {/if}

  <UploadModal
    open={kgUploadOpen}
    onClose={() => (kgUploadOpen = false)}
    onCompleted={async (docId) => {
      kgUploadOpen = false;
      await refreshKg();
      await selectKgPaper(docId);
      pushToast('Paper indexed into Knowledge Graph', 'success');
    }}
    onNeedsReview={async () => {
      kgUploadOpen = false;
      pendingMerges = await kgApi.listPendingMerges();
      mergeOpen = true;
    }}
  />

  <MergeReviewModal
    open={mergeOpen}
    merges={pendingMerges}
    onClose={() => (mergeOpen = false)}
    onResolved={async () => {
      pendingMerges = await kgApi.listPendingMerges();
      if (pendingMerges.length === 0) {
        mergeOpen = false;
        setTimeout(() => refreshKg(), 400);
      }
    }}
  />

  <CommandPalette open={paletteOpen} actions={paletteActions} onClose={() => (paletteOpen = false)} />
  <ToastHost {toasts} onDismiss={(id) => (toasts = toasts.filter((t) => t.id !== id))} />

<style>
  .brand-btn {
    padding: 0.2rem 0.4rem;
    gap: 0.42rem;
    color: var(--text);
  }
  .center-col {
    flex: 1;
    min-width: 0;
    min-height: 0;
    display: flex;
    flex-direction: column;
  }
  .ws-tabs {
    height: 36px;
    padding: 0 0.5rem;
    background: var(--surface);
    border-bottom: 1px solid var(--border);
    display: flex;
    align-items: center;
    gap: 0.15rem;
    overflow-x: auto;
    flex-shrink: 0;
  }
  .ws-tab {
    height: 100%;
    padding: 0 0.72rem;
    border: none;
    border-bottom: 2px solid transparent;
    border-radius: 0;
    background: transparent;
    color: var(--muted);
    font-size: 0.78rem;
    font-weight: 500;
    white-space: nowrap;
  }
  .ws-tab:hover {
    background: transparent;
    color: var(--text);
  }
  .ws-tab.active {
    border-bottom-color: var(--accent);
    background: var(--bg);
    color: var(--text);
  }
  .shell {
    height: 100vh;
    display: flex;
    flex-direction: column;
    overflow: hidden;
  }
  .topbar {
    height: 42px;
    padding: 0 0.75rem;
    border-bottom: 1px solid var(--border);
    background: var(--surface-lowest);
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 0.75rem;
    flex-shrink: 0;
  }
  .brand-row {
    display: flex;
    align-items: center;
    gap: 0.45rem;
  }
  .logo {
    color: var(--accent);
  }
  .sep {
    color: var(--border-strong);
  }
  .top-actions {
    display: flex;
    align-items: center;
    gap: 0.3rem;
  }
  .cmd-btn {
    padding: 0.24rem 0.55rem;
    font-size: 0.76rem;
    color: var(--muted);
    background: var(--surface);
  }
  .cmd-btn kbd {
    font-size: 0.68rem;
    padding: 0.05rem 0.28rem;
    border-radius: 4px;
    border: 1px solid var(--border);
    background: var(--surface-lowest);
  }
  .body-row {
    flex: 1;
    min-height: 0;
    display: flex;
  }
  .sidebar {
    width: 224px;
    flex-shrink: 0;
    padding: 0.7rem;
    display: flex;
    flex-direction: column;
    gap: 0.6rem;
    overflow-y: auto;
  }
  .full {
    width: 100%;
  }
  .nav-list {
    display: flex;
    flex-direction: column;
    gap: 0.16rem;
  }
  .nav-item {
    width: 100%;
    justify-content: flex-start;
    border: none;
    background: transparent;
    color: var(--muted);
    padding: 0.42rem 0.55rem;
    border-radius: 6px;
    font-weight: 500;
  }
  .nav-item:hover {
    background: var(--surface-alt);
    color: var(--text);
  }
  .nav-item.active {
    background: var(--surface-high);
    color: var(--text);
  }
  .count {
    margin-left: auto;
    font-size: 0.72rem;
    color: var(--muted);
  }
  .projects-section {
    border-top: 1px solid var(--border);
    padding-top: 0.6rem;
    display: flex;
    flex-direction: column;
    gap: 0.2rem;
  }
  .sec-label {
    font-size: 0.68rem;
    text-transform: uppercase;
    letter-spacing: 0.05em;
    color: var(--muted);
    padding: 0 0.35rem 0.2rem;
  }
  .proj-item {
    width: 100%;
    justify-content: flex-start;
    border: none;
    background: transparent;
    color: var(--muted);
    padding: 0.32rem 0.45rem;
    font-size: 0.76rem;
  }
  .proj-item.active {
    color: var(--text);
    background: var(--surface-alt);
  }
  .proj-item .dot {
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: var(--border-strong);
    flex-shrink: 0;
  }
  .proj-item.active .dot {
    background: var(--accent);
  }
  .truncate {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .center {
    flex: 1;
    min-width: 0;
    min-height: 0;
    overflow: hidden;
    background: var(--bg);
  }
  .assistant-col {
    width: 310px;
    flex-shrink: 0;
    min-height: 0;
  }
  .kg-screen {
    height: 100%;
    display: flex;
    flex-direction: column;
    min-height: 0;
  }
  .kg-toolbar {
    padding: 0.45rem 0.7rem;
    border-bottom: 1px solid var(--border);
    background: var(--surface-lowest);
    display: flex;
    align-items: center;
    gap: 0.45rem;
    flex-wrap: wrap;
  }
  .seg {
    display: inline-flex;
  }
  .seg button.active {
    border-color: var(--accent);
    color: var(--accent);
    background: var(--accent-soft);
  }
  .kg-grid {
    flex: 1;
    min-height: 0;
    display: grid;
    grid-template-columns: 1.45fr 1fr;
  }
  .statusbar {
    height: 26px;
    padding: 0 0.75rem;
    border-top: 1px solid var(--border);
    background: var(--surface-lowest);
    display: flex;
    align-items: center;
    justify-content: space-between;
    font-size: 0.72rem;
    color: var(--muted);
    flex-shrink: 0;
  }
  .sb-group {
    display: flex;
    align-items: center;
    gap: 0.45rem;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .status-dot::before {
    content: '● ';
  }
  .status-dot.ok {
    color: var(--success);
  }
  .status-dot.warn {
    color: var(--warning);
  }
  .status-dot.err {
    color: var(--danger);
  }
  .lazy-loading {
    display: flex;
    align-items: center;
    justify-content: center;
    height: 100%;
    min-height: 220px;
    color: var(--muted, #64748b);
    font-size: 0.9rem;
  }
  @media (max-width: 1120px) {
    .assistant-col {
      width: 270px;
    }
    .kg-grid {
      grid-template-columns: 1fr;
      grid-template-rows: 1.2fr 1fr;
    }
  }
</style>
