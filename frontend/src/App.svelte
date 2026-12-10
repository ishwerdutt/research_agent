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
  import ExplorerPanel from './lib/components/ExplorerPanel.svelte';
  import KnowledgeGraph from './lib/components/KnowledgeGraph.svelte';
  import MergeReviewModal from './lib/components/MergeReviewModal.svelte';
  import PdfReader from './lib/components/PdfReader.svelte';
  import UploadModal from './lib/components/UploadModal.svelte';

  let papers = $state<PaperSummary[]>([]);
  let activeDocumentId = $state<string | null>(null);
  let activePage = $state(1);
  let viewMode = $state<'paper' | 'global'>('paper');

  let nodes = $state<KGNodeDTO[]>([]);
  let edges = $state<KGEdgeDTO[]>([]);
  let highlights = $state<PaperHighlight[]>([]);
  let hasMore = $state(false);
  let nextCursor = $state<string | null>(null);

  let selectedNode = $state<KGNodeDTO | null>(null);
  let explanation = $state<ContextualExplanation | null>(null);
  let loadingExplain = $state(false);
  let highlightedPathIds = $state<string[]>([]);

  let entityFilter = $state<string[]>([]);
  let relFilter = $state<string[]>([]);

  let uploadOpen = $state(false);
  let mergeOpen = $state(false);
  let pendingMerges = $state<PendingMerge[]>([]);
  let bannerMessage = $state('');

  onMount(async () => {
    await refreshWorkspace();
  });

  async function refreshWorkspace() {
    papers = await kgApi.listPapers();
    pendingMerges = await kgApi.listPendingMerges();
    if (!activeDocumentId && papers.length > 0) {
      await selectPaper(papers[0].id);
    } else {
      await loadNeighborhood();
    }
  }

  async function selectPaper(docId: string) {
    activeDocumentId = docId;
    activePage = 1;
    const hlRes = await kgApi.getPaperHighlights(docId);
    highlights = hlRes.highlights;
    await loadNeighborhood();
  }

  async function loadNeighborhood(cursor: string | null = null, append = false) {
    const res = await kgApi.getNeighborhood({
      paperId: viewMode === 'paper' ? activeDocumentId : null,
      limit: 50,
      cursor,
      entityTypes: entityFilter,
      relationshipTypes: relFilter
    });
    if (append) {
      const nodeMap = new Map(nodes.map((n) => [n.id, n]));
      for (const n of res.nodes) nodeMap.set(n.id, n);
      const edgeMap = new Map(edges.map((e) => [e.id, e]));
      for (const e of res.edges) edgeMap.set(e.id, e);
      nodes = [...nodeMap.values()];
      edges = [...edgeMap.values()];
    } else {
      nodes = res.nodes;
      edges = res.edges;
    }
    hasMore = res.has_more;
    nextCursor = res.next_cursor;
  }

  async function handleSelectNode(nodeId: string) {
    highlightedPathIds = [];
    const detail = await kgApi.getEntityDetail(
      nodeId,
      viewMode === 'paper' ? activeDocumentId : null
    );
    selectedNode = detail.entity;
    if (!nodes.some((n) => n.id === detail.entity.id)) {
      nodes = [...nodes, detail.entity];
    }
    loadingExplain = true;
    try {
      explanation = await kgApi.explainEntity(nodeId, {
        paper_id: viewMode === 'paper' ? activeDocumentId : null,
        synthesize: false
      });
    } finally {
      loadingExplain = false;
    }
  }

  async function handleExpandNode(nodeId: string) {
    const res = await kgApi.expandNode({
      node_id: nodeId,
      exclude_ids: nodes.map((n) => n.id),
      paper_id: viewMode === 'paper' ? activeDocumentId : null,
      entity_types: entityFilter,
      relationship_types: relFilter
    });
    const nodeMap = new Map(nodes.map((n) => [n.id, n]));
    for (const n of res.nodes) nodeMap.set(n.id, n);
    const edgeMap = new Map(edges.map((e) => [e.id, e]));
    for (const e of res.edges) edgeMap.set(e.id, e);
    nodes = [...nodeMap.values()];
    edges = [...edgeMap.values()];
  }

  function handleCollapseNode(nodeId: string) {
    // Collapse leaf neighbors connected only to nodeId in the current viewport
    const degree = new Map<string, number>();
    for (const e of edges) {
      degree.set(e.source_id, (degree.get(e.source_id) ?? 0) + 1);
      degree.set(e.target_id, (degree.get(e.target_id) ?? 0) + 1);
    }
    const toRemove = new Set<string>();
    for (const e of edges) {
      if (e.source_id === nodeId && (degree.get(e.target_id) ?? 0) <= 1) {
        toRemove.add(e.target_id);
      } else if (e.target_id === nodeId && (degree.get(e.source_id) ?? 0) <= 1) {
        toRemove.add(e.source_id);
      }
    }
    nodes = nodes.filter((n) => !toRemove.has(n.id));
    edges = edges.filter((e) => !toRemove.has(e.source_id) && !toRemove.has(e.target_id));
  }

  async function handleSearch(q: string) {
    const hits = await kgApi.searchEntities(q, entityFilter);
    if (hits.length === 0) return;
    await handleSelectNode(hits[0].id);
    await handleExpandNode(hits[0].id);
  }

  async function handleAskExplain(question: string) {
    if (!selectedNode) return;
    loadingExplain = true;
    try {
      explanation = await kgApi.explainEntity(selectedNode.id, {
        question: question || undefined,
        paper_id: viewMode === 'paper' ? activeDocumentId : null,
        synthesize: true
      });
    } finally {
      loadingExplain = false;
    }
  }

  async function handleJumpToPage(docId: string, page: number) {
    if (docId && docId !== activeDocumentId && papers.some((p) => p.id === docId)) {
      await selectPaper(docId);
    }
    activePage = page;
  }

  async function handleIngestCitedPaper(paperId: string) {
    const res = await kgApi.triggerCitationIngest(paperId);
    bannerMessage = `Cited paper '${res.title ?? paperId}' status: ${res.status}. Upload its PDF to index full text.`;
    uploadOpen = true;
  }

  async function handleFindPath(targetId: string) {
    if (!selectedNode) return;
    const res = await kgApi.findPath(selectedNode.id, targetId);
    highlightedPathIds = [
      ...res.nodes.map((n) => n.id),
      ...res.edges.map((e) => e.id)
    ];
  }
</script>

<div class="app-shell">
  <header class="topbar">
    <div class="brand">
      <strong>Athena</strong>
      <span>Research Knowledge Graph</span>
    </div>

    <div class="controls">
      <select
        value={activeDocumentId ?? ''}
        onchange={(e) => selectPaper((e.currentTarget as HTMLSelectElement).value)}
      >
        <option value="" disabled>Select Paper...</option>
        {#each papers as p (p.id)}
          <option value={p.id}>{p.title} ({p.ingest_status})</option>
        {/each}
      </select>

      <div class="segmented">
        <button
          class:active={viewMode === 'paper'}
          onclick={async () => { viewMode = 'paper'; await loadNeighborhood(); }}
        >
          Paper View
        </button>
        <button
          class:active={viewMode === 'global'}
          onclick={async () => { viewMode = 'global'; await loadNeighborhood(); }}
        >
          Global View
        </button>
      </div>

      <button class="primary" onclick={() => (uploadOpen = true)}>Upload PDF</button>
      <button onclick={async () => { pendingMerges = await kgApi.listPendingMerges(); mergeOpen = true; }}>
        Merges ({pendingMerges.length})
      </button>
    </div>
  </header>

  {#if bannerMessage}
    <div class="banner">
      <span>{bannerMessage}</span>
      <button onclick={() => (bannerMessage = '')}>Dismiss</button>
    </div>
  {/if}

  <main class="workspace-grid">
    <PdfReader
      documentId={activeDocumentId}
      pageNumber={activePage}
      {highlights}
      onSelectEntity={handleSelectNode}
      onPageChange={(p) => (activePage = p)}
    />

    <KnowledgeGraph
      {nodes}
      {edges}
      selectedNodeId={selectedNode?.id ?? null}
      {highlightedPathIds}
      {hasMore}
      onSelectNode={handleSelectNode}
      onExpandNode={handleExpandNode}
      onCollapseNode={handleCollapseNode}
      onLoadMore={() => loadNeighborhood(nextCursor, true)}
      onSearch={handleSearch}
      onFilterChange={async (et, rt) => {
        entityFilter = et;
        relFilter = rt;
        await loadNeighborhood();
      }}
    />

    <ExplorerPanel
      {selectedNode}
      {explanation}
      {loadingExplain}
      onAskExplain={handleAskExplain}
      onSelectNode={handleSelectNode}
      onJumpToPage={handleJumpToPage}
      onIngestCitedPaper={handleIngestCitedPaper}
      onFindPathTo={handleFindPath}
    />
  </main>

  <UploadModal
    open={uploadOpen}
    onClose={() => (uploadOpen = false)}
    onCompleted={async (docId) => {
      uploadOpen = false;
      await refreshWorkspace();
      await selectPaper(docId);
    }}
    onNeedsReview={async () => {
      uploadOpen = false;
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
        setTimeout(() => refreshWorkspace(), 400);
      }
    }}
  />
</div>
